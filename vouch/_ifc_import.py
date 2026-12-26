"""IFC4 import. Geometry comes from the physical file, never the trace fields."""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from math import dist, hypot, isclose, isfinite
import re

from ._bim import classifications, connections, storeys
from ._exchange_geometry import IDENTITY, basis, cross, dot, number, solid, solids, transform, vector
from ._ifc_curves import arbitrary_profile
from ._ifc_facets import FACET_TYPES, decode as decode_facets
from ._ifc_grid import read_map
from ._ifc_materials import read_layers
from ._ifc_properties import read_groups
from ._ifc_sections import SECTIONS, check_axis, confirm_section, read_section, read_usage, scale_section
from ._ifc_types import read_types, type_bindings
from ._ifc43 import SCHEMA as IFC43, adapt as adapt43
from ._ifc_facilities import CLASSES as CIVIL_CLASSES, read_civil_product, read_facilities
from ._ifc_stays import read_stay
from ._ifc_bars import read_bar,read_path
from ._ifc_alignment import read_alignments
from ._ifc_terrain import read_terrain
from ._ifc_assembly import hierarchy,read_assemblies
from ._step_reader import Entity, Ref, parse_step

_ZERO = (0., 0., 0.)
_PREFIXES = {None:1., ".MILLI.":.001, ".CENTI.":.01, ".DECI.":.1, ".KILO.":1000., ".MICRO.":1e-6}
_CLASSES = {
    "IFCSLAB":"slab", "IFCWALL":"wall", "IFCWALLSTANDARDCASE":"wall", "IFCCOLUMN":"column",
    "IFCBEAM":"beam", "IFCMEMBER":"member", "IFCPLATE":"plate", "IFCFOOTING":"footing",
    "IFCROOF":"roof", "IFCCOVERING":"covering", "IFCMECHANICALFASTENER":"fastener",
    "IFCFASTENER":"bond",
    "IFCPIPESEGMENT":"pipe", "IFCREINFORCINGBAR":"rebar", "IFCWINDOW":"window", "IFCDOOR":"door",
    "IFCRAMP":"ramp", "IFCSTAIR":"stair", "IFCRAILING":"railing", "IFCSPACE":"space",
    "IFCBUILDINGELEMENTPROXY":"proxy",
}
_GUID = re.compile(r"[0-3][0-9A-Za-z_$]{21}")


def _unit(v):
    length = hypot(*v)
    if not length or not isfinite(length):
        raise ValueError("Zero or invalid IFC direction")
    return tuple(x / length for x in v)


def _compose(a, b):
    """Compose two affine maps with column-vector local bases."""
    origin, axes = a
    point, directions = b
    return transform(origin, axes, point), tuple(transform(_ZERO, axes, v) for v in directions)


def _one(items, message):
    if len(items) != 1:
        raise ValueError(message)
    return items[0]


def _from_json(raw):
    value = json.loads(raw)
    json.dumps(value, allow_nan=False)
    return value


def _label(item):
    if not isinstance(item,str):
        raise ValueError("Expected an IFC label")
    return item


def _scalar(item):
    if isinstance(item,Entity) and len(item.args) == 1:
        item = item[0]
    if isinstance(item,(float,int,str)) or item is None:
        return item
    raise ValueError("Expected a simple IFC property")


class _Reader:
    def __init__(self, data, *, legacy=False):
        self.step = parse_step(data)
        # Translate only our old metadata groups. Keep the original file digest,
        # object names, customer fields and permanent GUIDs unchanged.
        legacy_groups = {"Proven_"+key:"Vouch_"+key for key in (
            "Activity","Axis","Body","Cost","Estimate","FrameBasis","Installation",
            "LoadFactors","Measurements","Section","Surface","Terrain","Trace")}
        self.legacy_group_names = {}
        self.source_group_names = {}
        for ref,item in self.step.entities("IFCPROPERTYSET","IFCELEMENTQUANTITY"):
            if isinstance(item[2],str) and item[2] in legacy_groups:
                self.legacy_group_names[ref] = item[2]
                args = (*item.args[:2],legacy_groups[item[2]],*item.args[3:])
                self.step.records[ref.id] = type(item)(item.name,args)
        self.origins = {}
        if legacy:
            from ._ifc_legacy import adapt
            self.origins,history = adapt(self.step)
        elif self.step.schema not in ("IFC4",IFC43):
            raise ValueError(f"Expected IFC4 or {IFC43}, got {self.step.schema}")
        self.digest = sha256(data).hexdigest()
        self.record = self.step.entity
        self.project_ref, self.project = _one(list(self.step.entities("IFCPROJECT")), "Expected one IFC project")
        unit_refs = self.record(self.project[8],"IFCUNITASSIGNMENT")[0]
        self.project_units = defaultdict(list)
        for ref in unit_refs:
            item = self.record(ref)
            if item.name != "IFCMONETARYUNIT":
                self.project_units[item[1]].append(ref)
        lengths = self.project_units[".LENGTHUNIT."]
        self.factor = self.length_unit(_one(lengths,"Expected one explicit IFC length unit"))
        self.materials = defaultdict(list)
        self.sections = {}
        self.curve_tables = {}
        self.unsupported_materials = set()
        self.classes = defaultdict(list)
        self.contained = {}
        self.containers = {}
        self.parents = {}
        self.levels = {}
        self.spatial = {}
        self.guids = set()
        self.voided = defaultdict(list)
        self.fillings = {}
        self.warnings = []
        if legacy:
            self.spatial.update(ifc_source_schema=self.step.schema,ifc_owner_history=history)
            self.warnings.append("IFC2X3 physical import. Check legacy attributes and ownership against the source. "
                                 "Output uses IFC4 without original owner records.")
        self.issues = []
        self._facet_cache = {}
        if self.step.schema==IFC43:
            adapt43(self)
        self.associations()
        self.spatial_tree()
        self.facilities = read_facilities(self)
        read_assemblies(self)
        try:
            if routes:=read_alignments(self):
                self.spatial["alignments"] = routes
                self.warnings.append("Alignment parameters are separate from physical volume and clash results.")
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError) as error:
            self.issues.append(f"Alignment layout: {error}")
        if any(a[5]==".LOADING_3D." for _,a in self.step.entities("IFCSTRUCTURALANALYSISMODEL")):
            self.warnings.append("Physical objects only. Inspect spatial-ifc separately for the analytical model.")
        elif any(self.step.entities("IFCSTRUCTURALANALYSISMODEL")):
            self.warnings.append("Physical objects only. Inspect structural-ifc separately for the analytical model.")
        if any(self.step.entities("IFCCOSTSCHEDULE")):
            self.warnings.append("Physical export omits work and cost schedules. Inspect work-cost to recover the local study.")
        elif any(self.step.entities("IFCWORKSCHEDULE")):
            self.warnings.append("Physical export omits the work schedule. Inspect installation for a local assembly study.")

    def length_unit(self, ref, depth=0):
        if depth > 3:
            raise ValueError("Nested or cyclic IFC length unit")
        e = self.record(ref,"IFCSIUNIT","IFCCONVERSIONBASEDUNIT")
        if e[1] != ".LENGTHUNIT.":
            raise ValueError("Expected a length unit")
        if e.name == "IFCSIUNIT":
            if e[3] != ".METRE." or e[2] not in _PREFIXES:
                raise ValueError("Unsupported IFC length prefix")
            return _PREFIXES[e[2]]
        measure = self.record(e[3],"IFCMEASUREWITHUNIT")
        factor = number(_scalar(measure[0])) * self.length_unit(measure[1],depth+1)
        if factor <= 0 or not isfinite(factor):
            raise ValueError("Invalid IFC unit conversion")
        return factor

    def associations(self):
        for r,e in self.step.entities("IFCRELASSOCIATESCLASSIFICATION"):
            entry = self.record(e[5])
            if (entry.name != "IFCCLASSIFICATIONREFERENCE" or not entry[1] or not entry[3]
                    or self.record(entry[3]).name != "IFCCLASSIFICATION"):
                self.warnings.append(f"#{r.id} nested or incomplete classification remains unresolved")
                continue
            scheme = self.record(entry[3])
            item = dict(system=scheme[3],code=entry[1],source=scheme[0],edition=scheme[1],title=entry[2])
            for ref in e[4]:
                self.classes[ref].append({k:v for k,v in item.items() if v is not None})
        for r,e in self.step.entities("IFCRELASSOCIATESMATERIAL"):
            material = self.record(e[5])
            if material.name=="IFCMATERIALPROFILESETUSAGE" and (usage:=read_usage(self,material)):
                material,section = usage
                for ref in e[4]:
                    if ref in self.sections or self.materials[ref]:
                        raise ValueError("Ambiguous IFC section assignment")
                    self.sections[ref] = section
                    if material is not None:
                        self.materials[ref].append(material)
                continue
            if material.name not in ("IFCMATERIAL","IFCMATERIALLAYERSETUSAGE"):
                self.unsupported_materials.update(e[4])
                self.warnings.append(f"#{r.id} composite material remains unresolved")
                continue
            for ref in e[4]:
                if ref in self.sections:
                    raise ValueError("Ambiguous IFC section assignment")
                self.materials[ref].append(material)
        self.type_assignments,type_refs = read_types(self)
        self.properties,self.named_sets = read_groups(self,type_refs)
        if type_refs:
            self.spatial["ifc_types"] = {self.record(ref)[0]:dict(item,**self.named_sets.get(ref,{}))
                                         for ref,item in type_refs.items()}
        for r,e in self.step.entities("IFCRELCONTAINEDINSPATIALSTRUCTURE"):
            container = self.record(e[5])
            for child in e[4]:
                if child in self.contained:
                    raise ValueError(f"#{child.id} belongs to two spatial containers")
                self.contained[child] = {"guid":container[0], "name":container[2], "class":container.name}
                self.containers[child] = e[5]
        linked = set()
        for _,e in self.step.entities("IFCRELVOIDSELEMENT"):
            host = self.record(e[4])
            if (self.record(e[5]).name not in ("IFCOPENINGELEMENT","IFCOPENINGSTANDARDCASE")
                    or e[5] in linked or host.name in ("IFCOPENINGELEMENT","IFCOPENINGSTANDARDCASE")
                    or len(host.args) < 7 or not isinstance(host[6],Ref)
                    or self.record(host[6]).name != "IFCPRODUCTDEFINITIONSHAPE"):
                raise ValueError("Invalid or repeated opening subtraction")
            linked.add(e[5])
            self.voided[e[4]].append(e[5])
        for r,_ in self.step.entities("IFCOPENINGELEMENT","IFCOPENINGSTANDARDCASE"):
            if r not in linked:
                self.issues.append(f"#{r.id} opening has no host")
        for _,e in self.step.entities("IFCRELFILLSELEMENT"):
            if e[4] not in linked or e[4] in self.fillings:
                raise ValueError("Missing or repeated opening fill relationship")
            self.fillings[e[4]] = e[5]
        try:
            if mapping := read_map(self):
                self.spatial["map_conversion"] = mapping
                self.warnings.append("Retained map conversion separately. Verify survey control points before use.")
        except ValueError as error:
            self.issues.append(f"Unresolved map conversion: {error}")

    def _reserve_guid(self,value):
        if not _GUID.fullmatch(_label(value)) or value in self.guids:
            raise ValueError("Invalid or duplicate IFC GlobalId")
        self.guids.add(value)
        return value

    def spatial_tree(self):
        self._reserve_guid(self.project[0])
        parents = {"IFCSITE":"IFCPROJECT","IFCBUILDING":"IFCSITE",
                   "IFCBUILDINGSTOREY":"IFCBUILDING","IFCSPACE":"IFCBUILDINGSTOREY"}
        for _,e in self.step.entities("IFCRELAGGREGATES"):
            parent = self.record(e[4])
            for ref in e[5]:
                child = self.record(ref)
                if child.name not in parents:
                    continue
                if ref in self.parents or parent.name != parents[child.name]:
                    self.issues.append(f"#{ref.id} repeated or unsupported spatial aggregation")
                self.parents[ref] = e[4]
        for name in ("site","building"):
            for ref,e in self.step.entities("IFC"+name.upper()):
                if name in self.spatial:
                    self.issues.append(f"Multiple {name} records require separate models")
                self.spatial[name] = {"name":e[2] or e[0],"ifc_guid":self._reserve_guid(e[0])}
        for ref,e in self.step.entities("IFCBUILDINGSTOREY"):
            # The elevation is relative to the building. Placement determines
            # the project elevation, including a translated building origin.
            if e[5] is not None:
                placement = self.placement(e[5])
                contexts = [r for r in self.project[7] if self.record(r).name == "IFCGEOMETRICREPRESENTATIONCONTEXT"
                            and self.record(r)[2] == 3]
                if len(contexts) == 1:
                    placement = _compose(self.context(contexts[0]),placement)
                if dist(placement[1][2],IDENTITY[2]) > 1e-8:
                    raise ValueError("Storey plane is not horizontal")
                height = placement[0][2]
            elif e[9] is not None:
                height = number(e[9])*self.factor
                self.warnings.append(f"#{ref.id} storey has only a declared elevation")
            else:
                raise ValueError("Storey has no elevation or placement")
            entry = dict(id=e[2] or e[0],elevation_m=height,ifc_guid=self._reserve_guid(e[0]))
            if e[7]:
                entry["name"] = e[7]
            self.levels[ref] = entry
        if self.levels:
            self.spatial["storeys"] = list(self.levels.values())

    def object_space(self,ref,e):
        container = self.containers.get(ref)
        placement = {}
        if container in self.facilities:
            return {"facility":self.facilities[container]}
        if e.name == "IFCSPACE":
            container = self.parents.get(ref)
        elif container is not None and self.record(container).name == "IFCSPACE":
            placement["space"] = self._identity(container)
            container = self.parents.get(container)
        if container in self.levels:
            placement["storey"] = self.levels[container]["id"]
        elif self.levels or self.facilities:
            raise ValueError("No supported storey association for product")
        return placement

    def links(self):
        result = []
        for ref,e in self.step.entities("IFCRELCONNECTSELEMENTS"):
            if e[4] is not None:
                self.warnings.append(f"#{ref.id} connection geometry remains unresolved")
            result.append({"id":e[2] or e[0],"ifc_guid":self._reserve_guid(e[0]),
                           "source":e[3] or f"IFC #{ref.id} ({self.digest})",
                           "from":self._identity(e[5]),"to":self._identity(e[6])})
        return result

    def point(self, ref, n=3):
        coords = vector(self.record(ref,"IFCCARTESIANPOINT")[0],n)
        return tuple(v*self.factor for v in coords)

    def direction(self, ref, n=3):
        return _unit(vector(self.record(ref,"IFCDIRECTION")[0],n))

    def axis(self, ref):
        if ref is None:
            return _ZERO, IDENTITY
        axis = self.record(ref,"IFCAXIS2PLACEMENT3D")
        origin = self.point(axis[0])
        if axis[1] is None and axis[2] is None:
            return origin, IDENTITY
        z = self.direction(axis[1])
        x_hint = self.direction(axis[2])
        # IFC derives Y and orthogonalizes the supplied X direction.
        y = _unit(cross(z,x_hint))
        return origin,basis((cross(y,z),y,z))

    def placement(self, ref, seen=()):
        if ref in seen or len(seen) >= 64:
            raise ValueError("Cyclic or excessive IFC placement chain")
        place = self.record(ref,"IFCLOCALPLACEMENT")
        local = self.axis(place[1])
        if place[0] is None:
            return local
        return _compose(self.placement(place[0],seen+(ref,)),local)

    def context(self, ref):
        e = self.record(ref)
        if e.name == "IFCGEOMETRICREPRESENTATIONSUBCONTEXT":
            e = self.record(e[6],"IFCGEOMETRICREPRESENTATIONCONTEXT")
        if e.name != "IFCGEOMETRICREPRESENTATIONCONTEXT" or e[2] != 3:
            raise ValueError("Expected a 3D IFC representation context")
        return self.axis(e[4])

    def profile(self, ref):
        profile = self.record(ref,"IFCRECTANGLEPROFILEDEF","IFCCIRCLEPROFILEDEF",*SECTIONS,
                              "IFCARBITRARYCLOSEDPROFILEDEF","IFCARBITRARYPROFILEDEFWITHVOIDS")
        if profile[0] != ".AREA.":
            raise ValueError("An extruded solid requires an area profile")
        origin,axes = _ZERO,IDENTITY
        extra = {}
        if profile.name in ("IFCARBITRARYCLOSEDPROFILEDEF","IFCARBITRARYPROFILEDEFWITHVOIDS"):
            origin,dx,dy,extra = arbitrary_profile(self,profile)
        else:
            if profile[2] is not None:
                frame = self.record(profile[2],"IFCAXIS2PLACEMENT2D")
                origin = (*self.point(frame[0],2),0.)
                if frame[1] is not None:
                    x,y = self.direction(frame[1],2)
                    axes = ((x,y,0.),(-y,x,0.),(0.,0.,1.))
            if profile.name in SECTIONS:
                dx,dy,extra["section_profile"] = read_section(self,ref,profile)
            elif profile.name == "IFCCIRCLEPROFILEDEF":
                dx = dy = number(profile[3])*2*self.factor
                extra["cylinder"] = True
            else:
                dx,dy = number(profile[3])*self.factor,number(profile[4])*self.factor
            origin = transform(origin,axes,(-dx/2,-dy/2,0.))
        return (origin,axes),dx,dy,extra

    def _operator(self,ref):
        op = self.record(ref,"IFCCARTESIANTRANSFORMATIONOPERATOR3D",
                         "IFCCARTESIANTRANSFORMATIONOPERATOR3DNONUNIFORM")
        z = self.direction(op[4]) if op[4] else IDENTITY[2]
        if op[0]:
            x_hint = self.direction(op[0])
        else:
            x_hint = IDENTITY[0] if abs(z[0])<1.-1e-12 else IDENTITY[1]
        y = _unit(cross(z,x_hint))
        x = cross(y,z)
        if op[1] is not None:
            sense = dot(self.direction(op[1]),y)
            if abs(sense)<1e-10:
                raise ValueError("Degenerate IFC mapping axes")
            if sense<0:
                y = tuple(-v for v in y)
        scale = 1. if op[3] is None else number(op[3])
        scales = [scale]*3
        if op.name.endswith("NONUNIFORM"):
            for i in (1,2):
                if op[i+4] is not None:
                    scales[i] = number(op[i+4])
        if min(scales)<=0:
            raise ValueError("Expected positive mapping scales")
        return self.point(op[2]),tuple(tuple(c*s for c in v) for s,v in zip(scales,(x,y,z)))

    def _mapped(self,body_ref,context,placement,representation):
        maps = []
        while (item:=self.record(body_ref)).name=="IFCMAPPEDITEM":
            source = self.record(item[0],"IFCREPRESENTATIONMAP")
            if item[0].id in maps or len(maps)>=16:
                raise ValueError("Cyclic or excessive IFC representation map")
            maps.append(item[0].id)
            self.record(source[0],"IFCAXIS2PLACEMENT3D")
            rep = self.record(source[1],"IFCSHAPEREPRESENTATION")
            if self.context(rep[0])!=context or rep[1] not in ("Body",None):
                raise ValueError("Incompatible IFC mapped representation context")
            placement = _compose(placement,_compose(self._operator(item[1]),self.axis(source[0])))
            body_ref = _one(rep[3],"Expected one item in a mapped body")
            representation = rep[2]
        if item.name in FACET_TYPES:
            expected = "Brep" if item.name=="IFCFACETEDBREP" else "Tessellation"
            if representation!=expected:
                raise ValueError(f"Expected the {expected} representation for {item.name}")
        if item.name=="IFCSWEPTDISKSOLID" and representation!="AdvancedSweptSolid":
            raise ValueError("Expected an AdvancedSweptSolid representation for a swept bar")
        return body_ref,self.record(body_ref,"IFCEXTRUDEDAREASOLID","IFCSWEPTDISKSOLID",*FACET_TYPES),placement,maps

    def _facet_geometry(self,ref,body,placement,maps):
        if ref not in self._facet_cache:
            try:
                self._facet_cache[ref] = decode_facets(self,ref,body)
            except ValueError as error:
                self._facet_cache[ref] = str(error)
                raise
            self.warnings.append(f"#{ref.id} {body.name} converted to an editable prism. "
                                 "Review local axes and inferred cuts. Rendering normals are omitted.")
        cached = self._facet_cache[ref]
        if isinstance(cached,str):
            raise ValueError(cached)
        geometry = deepcopy(cached)
        origin,axes = _compose(placement,(geometry.pop("origin"),geometry.pop("axes")))
        dx,dy,height = geometry.pop("size")
        if "openings" in geometry:
            cuts = geometry.pop("openings")
            for cut in cuts:
                cut.pop("id")
                cut["sources"] = [{"sha256":self.digest,"record":ref.id,"kind":body.name}]
            geometry["_bores"] = cuts
        if maps:
            origin,axes,dx,dy,height = self._flatten(origin,axes,dx,dy,height,geometry,maps)
        return dict(origin=list(origin),axes=list(map(list,axes)),size=[dx,dy,height],**geometry)

    @staticmethod
    def _flatten(origin,axes,dx,dy,depth,extra,maps):
        # Nonuniform transforms remain editable only if their transformed
        # profile and extrusion axes are still perpendicular.
        sx,sy,sz = [hypot(*a) for a in axes]
        x,y,z = map(_unit,axes)
        if dot(cross(x,y),z)<0:
            origin = transform(origin,axes,(0.,0.,depth))
            z = tuple(-v for v in z)
        axes = basis((x,y,z))
        round_cut = any(c.get("cylinder") or c.get("facets") for c in extra.get("_bores",[]))
        if (extra.get("cylinder") or round_cut) and not isclose(sx,sy,rel_tol=1e-10):
            raise ValueError("Nonuniform IFC mapping would turn a circle into an ellipse")
        for cut in extra.get("_bores",[]):
            for key in ("origin","size"):
                u,v = cut[key]
                cut[key] = [u*sx,v*sy]
        if "profile" in extra:
            extra["profile"] = [[u*sx,v*sy] for u,v in extra["profile"]]
        if "section_profile" in extra:
            scale_section(extra["section_profile"],sx,sy)
            if extra["section_profile"]["shape"] in ("chs","faceted_tube"):
                # Equal validated scales may differ only by decomposition roundoff.
                sy = sx
        extra["ifc_representation_maps"] = maps
        return origin,axes,dx*sx,dy*sy,depth*sz

    def geometry(self, e):
        definition = self.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
        reps = [self.record(r,"IFCSHAPEREPRESENTATION") for r in definition[2]]
        bodies = [item for rep in reps if rep[1] == "Body" for item in rep[3]]
        body_ref = _one(bodies,"Expected one Body representation item")
        rep = next(r for r in reps if r[1] == "Body")
        context = self.context(rep[0])
        placement = _compose(context,self.placement(e[5]))
        body_ref,body,placement,maps = self._mapped(body_ref,context,placement,rep[2])
        if body.name=="IFCSWEPTDISKSOLID":
            return read_path(self,e,body,placement,maps)
        if body.name in FACET_TYPES:
            return self._facet_geometry(body_ref,body,placement,maps)
        placement = _compose(placement,self.axis(body[1]))
        profile,dx,dy,extra = self.profile(body[0])
        origin, axes = _compose(placement,profile)
        depth = number(body[3])*self.factor
        direction = self.direction(body[2])
        if hypot(*direction[:2]) > 1e-9:
            if (self.step.schema!=IFC43 or e.name not in ("IFCCOURSE","IFCPAVEMENT","IFCEARTHWORKSFILL","IFCSLAB")
                    or maps or abs(direction[2])<1e-6):
                raise ValueError("Skew extrusion requires a direct IFC4.3 civil layer and positive thickness")
            # ExtrudedDirection is relative to the sweep, before any rotation
            # intrinsic to the profile's IfcAxis2Placement2D.
            axis = [dot(direction,v) for v in profile[1]]
            if axis[2]<0:
                origin = transform(origin,axes,tuple(depth*t for t in axis))
                axis = [-t for t in axis]
            extra["extrusion_axis"] = axis
        elif direction[2] < 0:
            origin = transform(origin,axes,(0,0,-depth))
        if maps:
            origin,axes,dx,dy,depth = self._flatten(origin,axes,dx,dy,depth,extra,maps)
        return {"origin":list(origin),"axes":list(map(list,axes)),"size":[dx,dy,depth],**extra}

    def layer_reference(self,e,use):
        """Find the source layer reference before axis changes for openings."""
        definition = self.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
        reps = [self.record(r,"IFCSHAPEREPRESENTATION") for r in definition[2]]
        rep = _one([r for r in reps if r[1]=="Body"],"Expected one layered body")
        placement = _compose(self.context(rep[0]),self.placement(e[5]))
        body = self.record(rep[3][0],"IFCEXTRUDEDAREASOLID")
        axes = [r for r in reps if r[1]=="Axis"]
        if not axes or use[1]==".AXIS3.":
            return _compose(placement,self.axis(body[1]))
        axis = _one(axes,"Expected one wall axis")
        if self.context(axis[0])!=self.context(rep[0]):
            raise ValueError("Inconsistent material axis context")
        curve = self.record(_one(axis[3],"Expected one wall reference curve"),"IFCPOLYLINE")
        if len(curve[0])!=2 or axis[2] not in ("Curve2D","Curve3D"):
            raise ValueError("Unsupported material axis reference")
        dim = 2 if axis[2]=="Curve2D" else 3
        a,b = [self.point(r,dim)+(0.,)*(3-dim) for r in curve[0]]
        x = _unit(tuple(j-i for i,j in zip(a,b)))
        z = IDENTITY[2]
        return _compose(placement,(a,basis((x,cross(z,x),z))))

    def _identity(self,ref):
        e = self.record(ref)
        trace = self.properties[ref].get("Vouch_Trace")
        if trace and (trace.get("ElementId") != e[2] or trace.get("SemanticType") != e[4]):
            raise ValueError("Vouch trace identity conflicts with IFC product")
        return _label(trace.get("ElementId") if trace else e[0])

    def _source(self,ref):
        return dict(sha256=self.digest,record=ref.id,guid=self.record(ref)[0],**self.origins.get(ref.id,{}))

    def _bore(self,host,e,rep,bores):
        if e[8]==".RECESS." or rep[2]!="Curve3D":
            raise ValueError("Expected a profile opening reference axis")
        local = _compose(self.context(rep[0]),self.placement(e[5]))
        centreline = self.record(_one(rep[3],"Expected one opening reference"),"IFCPOLYLINE")[0]
        if len(centreline)!=2:
            raise ValueError("Expected two bore endpoints")
        points = []
        for point in centreline:
            world = transform(*local,self.point(point))
            delta = tuple(x-y for x,y in zip(world,host.origin))
            points.append([dot(delta,v) for v in host.axes])
        ends = sorted(p[2] for p in points)
        if abs(ends[0])>1e-7 or abs(ends[1]-host.size[2])>1e-7:
            raise ValueError("Bore reference differs from the plate depth")
        found = []
        for i,cut in enumerate(bores):
            centre = [p+s/2 for p,s in zip(cut["origin"],cut["size"])]
            if all(dist(centre,point[:2])<1e-7 for point in points):
                found.append(i)
        return bores.pop(_one(found,"Opening reference does not match one profile bore"))

    def _opening(self,host,ref,bores):
        e = self.record(ref)
        if not _GUID.fullmatch(_label(e[0])):
            raise ValueError("Invalid IFC opening GlobalId")
        definition = self.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
        reps = [self.record(r,"IFCSHAPEREPRESENTATION") for r in definition[2]]
        if len(reps)==1 and reps[0][1]=="Reference":
            axis,item = 2,self._bore(host,e,reps[0],bores)
        else:
            axis,item = self._through(host,ref,e)
        item.update(id=self._identity(ref),ifc_guid=e[0])
        trace = self.properties[ref].get("Vouch_Trace",{})
        item["sources"] = (_from_json(trace["sources"]) if "sources" in trace
                           else [self._source(ref)])
        if ref in self.fillings:
            item["filling"] = self._identity(self.fillings[ref])
        return axis,item

    def _through(self,host,ref,e):
        geometry = self.geometry(e)
        if "_bores" in geometry:
            raise ValueError("Nested opening geometry is unsupported")
        cut = solid(dict(id=self._identity(ref),type="opening",**geometry))
        directions = cut.axes[2:] if cut.shape=="circle" else cut.axes
        if (cut.shape not in ("rectangle","circle") or host.shape != "rectangle" or e[8] == ".RECESS."
                or any(sum(abs(dot(u,v)) > 1e-9 for v in host.axes) != 1 for u in directions)):
            raise ValueError("Only aligned rectangular or circular through-openings are supported")
        projected = []
        for p in cut.vertices():
            delta = tuple(x-y for x,y in zip(p,host.origin))
            projected.append(tuple(dot(delta,v) for v in host.axes))
        # A wall in another authoring tool can be extruded vertically.
        # Permute its local axes so the through-direction becomes local Z.
        spans = [(min(points),max(points)) for points in zip(*projected)]
        through = [k for k,(lo,hi) in enumerate(spans) if lo <= 1e-7 and hi >= host.size[k]-1e-7]
        axis = _one(through,"An opening must pass through exactly one host dimension")
        x,u = spans[(axis+1)%3]
        y,v = spans[(axis+2)%3]
        item = dict(origin=[x,y],size=[u-x,v-y])
        if cut.shape == "circle":
            if abs(dot(host.axes[axis],cut.axes[2]))<1.-1e-10:
                raise ValueError("Circular opening direction must pass through the host")
            r = cut.size[0]/2
            centre = transform(cut.origin,cut.axes,(r,r,0.))
            delta = tuple(a-b for a,b in zip(centre,host.origin))
            item.update(cylinder=True,size=[2*r,2*r],
                        origin=[dot(delta,host.axes[(axis+k)%3])-r for k in (1,2)])
        return axis,item

    def product(self, ref, e):
        guid = _label(e[0])
        if not _GUID.fullmatch(guid):
            raise ValueError("Invalid IFC GlobalId")
        properties = self.properties[ref]
        trace = properties.get("Vouch_Trace")
        category = _CLASSES.get(e.name, e.name.removeprefix("IFC").lower())
        type_ref = self.type_assignments.get(ref)
        template = self.record(type_ref) if type_ref else None
        kind = template[9] if template else e[8] if e.name in ("IFCSLAB","IFCMEMBER","IFCFASTENER") else None
        if e.name=="IFCFASTENER":
            if kind in (".WELD.",".GLUE.",".MORTAR."):
                category = kind[1:-1].lower()
            elif kind not in (None,".NOTDEFINED.",".USERDEFINED."):
                raise ValueError("Unsupported IFC fastener type")
        if e.name == "IFCSLAB" and kind == ".ROOF.":
            category = "roof"
        if e.name == "IFCMEMBER" and kind in (".RAFTER.",".BRACE.",".PURLIN."):
            category = kind.strip(".").lower()
        if e.name == "IFCMECHANICALFASTENER" and e[10] == ".BOLT.":
            category = "bolt"
        attributes = {}
        if civil:=read_civil_product(self,e,trace):
            category,attributes = civil
        uid = guid
        if trace is not None:
            uid = _label(trace.get("ElementId"))
            if e.name=="IFCFASTENER" and category!="bond" and trace.get("SemanticType")!=category:
                raise ValueError("IFC fastener type conflicts with the product trace")
            category = _label(trace.get("SemanticType"))
            if uid != e[2] or category != e[4]:
                raise ValueError("Vouch trace identity conflicts with IFC product")
            for name in ("basis","representation","sources","parent","quantities","confidence",
                         "properties","activities","remeasure_required"):
                if name in trace:
                    attributes[name] = _from_json(trace[name])
            if not isinstance(attributes.get("quantities",{}),dict):
                raise ValueError("Expected named model quantities")
            if not isinstance(attributes.get("sources",[]),list):
                raise ValueError("Expected a source reference list")
        source = self._source(ref)
        attributes.setdefault("sources",[source])
        attributes.update(self.named_sets.get(ref,{}))
        if ref in self.classes:
            attributes["classifications"] = self.classes[ref]
        materials = self.materials[ref]
        if len(materials) > 1:
            raise ValueError("Ambiguous material assignments")
        direct = _label(materials[0][0]) if materials and materials[0].name=="IFCMATERIAL" else None
        if template:
            attributes["ifc_type_guid"] = template[0]
            attributes["ifc_type_source"] = dict(sha256=self.digest,record=type_ref.id)
            definition = self.spatial["ifc_types"][template[0]]
            if not materials and "material" in definition:
                if ref in self.unsupported_materials:
                    raise ValueError("An unreadable occurrence material masks an inherited material")
                direct = definition["material"]
                attributes["material_from_type"] = True
            for category_name in ("property_sets","quantity_sets"):
                for name,fields in definition.get(category_name,{}).items():
                    direct_fields = attributes.get(category_name,{}).get(name,{})
                    if fields.keys() & (properties.get(name,{}).keys()-direct_fields.keys()):
                        raise ValueError(f"An unreadable occurrence field would mask a type field in {name}")
        shape = self.geometry(e)
        for key in ("ifc_boundary","ifc_core_boundary"):
            if key in shape:
                attributes["sources"].append(shape[key])
        if ref in self.sections:
            declared,cardinal = self.sections[ref]
            confirm_section(shape,declared)
            if cardinal==10:
                shape["section_axis"] = "centroid"
        element = {"id":uid,"type":category,"ifc_guid":guid,"ifc_class":e.name,"ifc_name":e[2],
                   "ifc_source":source,"material":direct,
                   "ifc_properties":{self.source_group_names.get((ref,k),k):v for k,v in properties.items()},
                   "ifc_container":self.contained.get(ref),
                   **shape,**self.object_space(ref,e),**attributes}
        bores = element.pop("_bores",[])
        geometry = solid(element)
        if e.name=="IFCREINFORCINGBAR":
            read_bar(self,e,geometry)
        swept = geometry.shape=="swept_disk"
        if swept and ref in self.voided:
            raise ValueError("Openings in swept bars are unsupported")
        if ref in self.sections:
            check_axis(self,e,geometry,cardinal)
        elif geometry.annular and not geometry.recesses[0].faceted:
            check_axis(self,e,geometry,None)
        if ref in self.voided or bores:
            openings = [self._opening(geometry,r,bores) for r in self.voided[ref]]
            for i,cut in enumerate(bores,1):
                openings.append((2,dict(cut,id=f"{guid}-bore-{i}")))
            axes = {axis for axis,_ in openings}
            if len(axes) != 1:
                raise ValueError("Through-openings in one host must be parallel")
            axis = axes.pop()
            if axis != 2:
                for key in ("size","axes"):
                    values = element[key]
                    element[key] = values[axis+1:] + values[:axis+1]
                self.warnings.append(f"#{ref.id} axes permuted for the through-opening direction")
            element["openings"] = [item for _,item in openings]
            geometry = solid(element)
        if materials and materials[0].name=="IFCMATERIALLAYERSETUSAGE":
            read_layers(self,materials[0],geometry,self.layer_reference(e,materials[0]))
        declared = properties.get("Vouch_Body",{})
        expected = dict(zip(("ExtentX","ExtentY","ExtentZ" if swept else "ExtrusionDepth","ProfileArea","BodyVolume"),
                            (*geometry.size,geometry.area,geometry.volume)))
        if swept:
            expected["CentrelineLength"] = geometry.length
        for key,value in expected.items():
            if key in declared and not isclose(number(declared[key]),value,abs_tol=1e-12,rel_tol=1e-8):
                raise ValueError(f"Declared {key} disagrees with reconstructed geometry")
        element["body_volume_m3"] = geometry.volume
        return element

    def read(self, strict):
        elements,ids = [],set()
        for n,e in self.step.records.items():
            if e.name.startswith("IFCALIGNMENT") or e.name in ("IFCOPENINGELEMENT","IFCOPENINGSTANDARDCASE","IFCELEMENTASSEMBLY",
                          "IFCSTRUCTURALCURVEMEMBER","IFCSTRUCTURALPOINTCONNECTION","IFCSTRUCTURALCURVEACTION",
                          "IFCSTRUCTURALPOINTACTION"):
                continue
            if (e.name not in _CLASSES and e.name not in CIVIL_CLASSES and Ref(n) not in self.contained
                    and not (len(e.args)>6 and isinstance(e[6],Ref)
                             and self.record(e[6]).name == "IFCPRODUCTDEFINITIONSHAPE")):
                continue
            try:
                if e.name=="IFCGEOGRAPHICELEMENT":
                    item = read_terrain(self,Ref(n),e)
                    self.spatial.setdefault("terrains",[]).append(item)
                    continue
                if stay:=read_stay(self,Ref(n),e):
                    self.spatial.setdefault("axis_members",[]).append(stay)
                    continue
                element = self.product(Ref(n),e)
                identities = [element["ifc_guid"]]+[o["ifc_guid"] for o in element.get("openings",[])
                                                     if "ifc_guid" in o]
                if element["id"] in ids or len(set(identities)) != len(identities) or self.guids.intersection(identities):
                    raise ValueError("Duplicate product identity")
                ids.add(element["id"])
                self.guids.update(identities)
                elements.append(element)
            except (ValueError,TypeError,AttributeError,RecursionError,OverflowError,IndexError,KeyError) as error:
                self.issues.append(f"#{n} {e.name}: {error}")
        model = {"project_id":self.project[2] or self.project[0],"source_sha256":self.digest,
                 "ifc_project_guid":self.project[0],"source_length_to_m":self.factor,
                 "params":{},"elements":elements,"warnings":self.warnings,
                 "issues":self.issues,"review_required":True,**self.spatial}
        if not elements and not model.get("alignments") and not model.get("terrains"):
            self.issues.append(f"No supported {self.step.schema} products")
        else:
            if "axis_members" in model:
                self.warnings.append("Stay axes have no solid volume. Mesh, STEP and clash results omit these axes.")
            if "terrains" in model:
                self.warnings.append("Open terrain surfaces have no solid volume. Check terrain clearances separately.")
            try:
                bodies = solids(dict(model,issues=[]),allow_reference=True)
                if "terrains" in model and (elements or model.get("alignments")):
                    from ._terrain_exchange import surfaces
                    surfaces(model)
                if links := self.links():
                    model["connections"] = links
                levels,places = storeys(model,bodies)
                groups,_ = hierarchy(model,bodies,levels,places)
                type_bindings(model,bodies)
                classifications([*bodies,*groups.values()],model.get("ifc_types"))
                connections(model,bodies)
            except ValueError as error:
                self.issues.append(str(error))
        if strict and self.issues:
            raise ValueError("; ".join(self.issues[:8]))
        return model


def import_ifc(data: bytes, *, strict=True) -> dict:
    """Read IFC4 or IFC4X3_ADD2. strict=False retains partial results for review."""
    try:
        return _Reader(data).read(strict)
    except (TypeError,AttributeError,RecursionError,OverflowError,IndexError,KeyError) as error:
        raise ValueError(f"Invalid IFC structure: {error}") from error


def import_ifc2x3(data: bytes, *, strict=True) -> dict:
    """Read the supported IFC2X3 subset in local metres. Export is always IFC4."""
    try:
        return _Reader(data,legacy=True).read(strict)
    except (TypeError,AttributeError,RecursionError,OverflowError,IndexError,KeyError) as error:
        raise ValueError(f"Invalid IFC2X3 structure: {error}") from error
