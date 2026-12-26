"""AP214 faceted geometry exchange for perpendicular extrusions. No design-code data."""
from collections import Counter
from hashlib import sha256

from ._exchange_geometry import (
    IDENTITY, dot, normal, solid, solids, transform, vector,
)
from ._faceted import (
    TOL, contours, delta, edges, name_openings, orientation, reconstruct, unit,
)
from ._step_reader import parse_step
from ._step_write import Records, _list, _real, _text


class _File(Records):
    def point(self, p):
        return self.add("CARTESIAN_POINT","''",_list(_real(x*1000) for x in p))

    def direction(self, v):
        return self.distinct("DIRECTION","''",_list(map(_real,v)))

    def axis(self, point, z, x):
        return self.add("AXIS2_PLACEMENT_3D","''",point,self.direction(z),self.direction(x))

    def shape(self,body,rings,*,local_name=None):
        points = [xy for ring in rings for xy in ring]
        n = len(points)
        origin,axes = (body.origin,body.axes) if local_name is None else ((0.,0.,0.),IDENTITY)
        p = [transform(origin,axes,(x,y,z)) for z in (0.,body.size[2]) for x,y in points]
        refs = [self.point(v) for v in p]
        loops,start = [],0
        for ring in rings:
            loops.append(list(range(start,start+len(ring))))
            start += len(ring)

        def face(bounds,z):
            i,j = bounds[0][:2]
            x = unit(delta(p[j],p[i]))
            borders = []
            for k,indices in enumerate(bounds):
                loop = self.add("POLY_LOOP","''",_list(refs[r] for r in indices))
                borders.append(self.add("FACE_BOUND" if k else "FACE_OUTER_BOUND","''",loop,".T."))
            plane = self.add("PLANE","''",self.axis(refs[i],z,x))
            return self.add("FACE_SURFACE","''",_list(borders),plane,".T.")

        z = axes[2]
        faces = [face([loop[::-1] for loop in loops],tuple(-v for v in z)),
                 face([[i+n for i in loop] for loop in loops],z)]
        for loop in loops:
            for i,j in edges(loop):
                faces.append(face([[i,j,n+j,n+i]],normal(p[i],p[j],p[n+j])))
        shell = self.add("CLOSED_SHELL","''",_list(faces))
        return self.add("FACETED_BREP",_text(local_name or body.id),shell)

    def product(self,app,context,key,name):
        product = self.add("PRODUCT",_text(key),_text(name),"'Review geometry'",_list([context]))
        formation = self.add("PRODUCT_DEFINITION_FORMATION","''","''",product)
        pd_context = self.distinct("PRODUCT_DEFINITION_CONTEXT","'part definition'",app,"'design'")
        definition = self.add("PRODUCT_DEFINITION","'design'","''",formation,pd_context)
        shape_definition = self.add("PRODUCT_DEFINITION_SHAPE","''","''",definition)
        self.add("PRODUCT_RELATED_PRODUCT_CATEGORY","'part'","$",_list([product]))
        return definition,shape_definition

    def units(self):
        length = self.complex("LENGTH_UNIT()","NAMED_UNIT(*)","SI_UNIT(.MILLI.,.METRE.)")
        angle = self.complex("NAMED_UNIT(*)","PLANE_ANGLE_UNIT()","SI_UNIT($,.RADIAN.)")
        solid_angle = self.complex("NAMED_UNIT(*)","SI_UNIT($,.STERADIAN.)","SOLID_ANGLE_UNIT()")
        precision = self.add("UNCERTAINTY_MEASURE_WITH_UNIT","LENGTH_MEASURE(0.0001)",length,
                             "'distance_accuracy_value'","'Numerical representation tolerance in mm'")
        return (precision,length,angle,solid_angle)

    def context(self,units):
        precision,length,angle,solid_angle = units
        return self.complex("GEOMETRIC_REPRESENTATION_CONTEXT(3)",
                            f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({precision}))",
                            f"GLOBAL_UNIT_ASSIGNED_CONTEXT(({length},{angle},{solid_angle}))",
                            "REPRESENTATION_CONTEXT('','3D')")


def step_bytes(model, bodies=None):
    if isinstance(model,dict) and model.get("terrains"):
        raise ValueError("Open terrain surfaces require IFC or a review mesh")
    if bodies is None:
        bodies = solids(model)
    shapes,total = [],0
    for body in bodies:
        if body.shape=="swept_disk" or body.extrusion_axis!=(0.,0.,1.):
            raise ValueError("This STEP writer requires a right prism. Use IFC or a review mesh for other bodies.")
        rings = contours(body)
        total += sum(map(len,rings))+2
        if total>25000:
            raise ValueError("Too many STEP faces. Select a smaller assembly.")
        shapes.append((body,rings))
    f = _File()
    app = f.add("APPLICATION_CONTEXT","'core data for automotive mechanical design processes'")
    f.add("APPLICATION_PROTOCOL_DEFINITION","'international standard'","'automotive_design'","2000",app)
    context = f.add("PRODUCT_CONTEXT","''",app,"'mechanical'")
    label = model.get("project_id","Local review model")
    if model.get("assemblies",[])!=[]:
        from ._step_assemblies import write_tree
        write_tree(f,app,context,model,label,shapes)
    else:
        _,shape_definition = f.product(app,context,label,label)
        rep_context = f.context(f.units())
        root = f.axis(f.point((0.,0.,0.)),IDENTITY[2],IDENTITY[0])
        items = [root]+[f.shape(b,rings) for b,rings in shapes]
        rep = f.add("FACETED_BREP_SHAPE_REPRESENTATION","''",_list(items),rep_context)
        f.add("SHAPE_DEFINITION_REPRESENTATION",shape_definition,rep)
    return "\n".join([
        "ISO-10303-21;","HEADER;",
        "FILE_DESCRIPTION(('Faceted display solids only'),'2;1');",
        "FILE_NAME('model.step','1970-01-01T00:00:00',('Vouch'),('Vouch'),"
        "'Vouch','Vouch','UNISSUED');",
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));",
        "ENDSEC;","DATA;",*f.records,"ENDSEC;","END-ISO-10303-21;","",
    ]).encode("ascii")


def _component(complex_entity, name):
    if complex_entity.name != "COMPLEX":
        raise ValueError(f"Missing complex STEP component {name}")
    matches = [e for e in complex_entity.args if e.name == name]
    if len(matches) != 1:
        raise ValueError(f"Expected one STEP component {name}")
    return matches[0]


def _unit_factor(step, context):
    ctx = step.entity(context)
    if _component(ctx,"GEOMETRIC_REPRESENTATION_CONTEXT")[0] != 3:
        raise ValueError("Expected a 3D STEP model")
    assigned = _component(ctx,"GLOBAL_UNIT_ASSIGNED_CONTEXT")[0]
    lengths = []
    for ref in assigned:
        item = step.entity(ref,"COMPLEX")
        if any(e.name == "LENGTH_UNIT" for e in item.args):
            unit = _component(item,"SI_UNIT")
            prefixes = {None:1.,".MILLI.":.001,".CENTI.":.01}
            if unit[1] != ".METRE." or unit[0] not in prefixes:
                raise ValueError("Unsupported STEP length unit")
            lengths.append(prefixes[unit[0]])
    if len(lengths) != 1:
        raise ValueError("Expected one SI length unit in STEP")
    return lengths[0]


def _shape(step,body,factor):
    shell = step.entity(body[1],"CLOSED_SHELL")
    if not 5<=len(shell[1])<=1254 or len(set(shell[1]))!=len(shell[1]):
        raise ValueError("Unsupported STEP shell face count")
    points,faces,directed = {},[],Counter()
    total = 0

    def point(ref):
        if ref not in points:
            p = vector(step.entity(ref,"CARTESIAN_POINT")[1])
            points[ref] = tuple(x*factor for x in p)
        return points[ref]

    def direction(ref):
        return unit(vector(step.entity(ref,"DIRECTION")[1]))

    for face_ref in shell[1]:
        face = step.entity(face_ref,"FACE_SURFACE")
        if not 1<=len(face[1])<=25 or face[3] not in (".T.",".F."):
            raise ValueError("Invalid STEP face bounds or orientation")
        plane = step.entity(face[2],"PLANE")
        loc = step.entity(plane[1],"AXIS2_PLACEMENT_3D")
        ref,axis = point(loc[1]),direction(loc[2])
        if abs(dot(axis,direction(loc[3]))) > TOL:
            raise ValueError("Invalid STEP plane axes")
        if face[3]==".F.":
            axis = tuple(-x for x in axis)
        outer,inner,used = None,[],set()
        for border in face[1]:
            bound = step.entity(border,"FACE_OUTER_BOUND","FACE_BOUND")
            loop = step.entity(bound[1],"POLY_LOOP")[1]
            total += len(loop)
            if total>8192:
                raise ValueError("STEP shell exceeds supported boundary complexity")
            if (not 3<=len(loop)<=256 or len(set(loop))!=len(loop) or used.intersection(loop)
                    or bound[2] not in (".T.",".F.")):
                raise ValueError("Bad STEP face loop")
            used.update(loop)
            if bound[2]==".F.":
                loop = loop[::-1]
            directed.update(edges(loop))
            if any(abs(dot(delta(point(r),ref),axis))>TOL for r in loop):
                raise ValueError("STEP loop disagrees with face plane")
            if bound.name=="FACE_OUTER_BOUND":
                if outer is not None:
                    raise ValueError("Repeated FACE_OUTER_BOUND")
                outer = loop
            else:
                inner.append(loop)
        if outer is None:
            raise ValueError("Expected one FACE_OUTER_BOUND")
        if orientation(outer,points,axis)<=0 or any(orientation(h,points,axis)>=0 for h in inner):
            raise ValueError("STEP loop orientation disagrees with face plane")
        faces.append((outer,axis,inner))
    if any(directed[a,b]!=1 or directed[b,a]!=1 for a,b in directed):
        raise ValueError("STEP shell is open or non-manifold")
    return reconstruct(faces,points)


def import_step(data: bytes):
    """Read a faceted AP214 product or supported assembly with explicit SI length units."""
    try:
        step = parse_step(data)
        if step.schema.split(" ")[0] != "AUTOMOTIVE_DESIGN":
            raise ValueError("Expected AP214 automotive_design")
        shapes = list(step.entities("SHAPE_DEFINITION_REPRESENTATION"))
        if len(shapes)>1 or any(step.entities("NEXT_ASSEMBLY_USAGE_OCCURRENCE","CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")):
            from ._step_assemblies import read_tree
            return read_tree(step,shapes,sha256(data).hexdigest())
        if len(shapes) != 1:
            raise ValueError("Expected one STEP shape definition")
        definition = shapes[0][1]
        rep = step.entity(definition[1],"FACETED_BREP_SHAPE_REPRESENTATION")
        product_shape = step.entity(definition[0],"PRODUCT_DEFINITION_SHAPE")
        product_def = step.entity(product_shape[2],"PRODUCT_DEFINITION")
        formation = step.entity(product_def[2],"PRODUCT_DEFINITION_FORMATION",
                                "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE")
        product = step.entity(formation[2],"PRODUCT")
        factor = _unit_factor(step,rep[2])
        digest = sha256(data).hexdigest()
        elements = []
        for ref in rep[1]:
            part = step.entity(ref,"FACETED_BREP","AXIS2_PLACEMENT_3D")
            if part.name == "AXIS2_PLACEMENT_3D":
                continue
            evidence = {"format":"STEP","record":ref.id,"sha256":digest}
            item = {"id":part[0] or f"step-{ref.id}","type":"solid","material":None,
                    "sources":[evidence],**_shape(step,part,factor)}
            name_openings(item,f"step-{ref.id}",evidence)
            item["body_volume_m3"] = solid(item).volume
            elements.append(item)
        model = {"project_id":product[0] or digest,"elements":elements,"source_sha256":digest,
                 "source_length_to_m":factor,"review_required":True,"params":{},
                 "warnings":["Faceted geometry only. No materials, exact curves or physical types inferred."]}
        solids(model)
        return model
    except (IndexError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as error:
        raise ValueError(f"Invalid STEP geometry: {error}") from error
