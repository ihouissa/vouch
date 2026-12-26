"""Local model federation, revision differences and convex solid coordination."""
from copy import deepcopy
from hashlib import sha256
from math import cos, dist, hypot, pi
import re

from ._bim import classifications, connections, storeys
from ._ifc_assembly import archive_assembly_quantities,compare_assemblies,hierarchy,merge_assemblies
from ._alignment import alignments,compare_alignments,merge_alignments
from ._terrain_exchange import compare_surfaces,merge_surfaces,surfaces
from ._ifc_facilities import compare_facilities,merge_facilities
from ._ifc43 import SCHEMA as IFC43
from ._ifc_stays import axis_members,compare_stays,merge_stays
from ._ifc_properties import archive_quantities, validate_sets
from ._ifc_materials import layer_axis
from ._ifc_types import material_state, type_bindings
from ._exchange_geometry import (
    CIRCLE_SEGMENTS, basis, cross, dot, number, solid, solids, transform, vector,
)

_EPS = 1e-9


def _vec(a,b):
    return tuple(x-y for x,y in zip(a,b))


def _scale(a,k):
    return tuple(x*k for x in a)


def _lengths(tolerance,clearance=0):
    tol,gap = number(tolerance),number(clearance)
    if tol < 0 or gap < 0:
        raise ValueError("Expected nonnegative tolerance and clearance")
    return tol,gap


def _shared_levels(rules,models):
    """Require named files, an exact common IFC storey and an explicit review record."""
    shared = {}
    if rules is None:
        return shared
    if not isinstance(rules,list) or not 1<=len(rules)<=4096:
        raise ValueError("Provide one or more reviewed storeys")
    for rule in rules:
        if not isinstance(rule,dict) or rule.keys()!={"ifc_guid","source_sha256","evidence"}:
            raise ValueError("Each shared storey needs an IFC identity, source digests and evidence")
        guid,digests,source = rule["ifc_guid"],rule["source_sha256"],rule["evidence"]
        if (not isinstance(guid,str) or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",guid) or guid in shared
                or not isinstance(source,str) or not source.strip()):
            raise ValueError("Expected a unique shared storey identity and review evidence")
        if not isinstance(digests,dict) or len(digests)<2 or not digests.keys()<=models.keys():
            raise ValueError("A shared storey needs at least two named sources")
        for name,digest in digests.items():
            model = models[name]
            if (not isinstance(name,str) or not isinstance(model,dict) or not isinstance(digest,str)
                    or not re.fullmatch("[0-9a-f]{64}",digest) or digest!=model.get("source_sha256")):
                raise ValueError("Shared storey source digest mismatch")
        shared[guid] = (digests,{})
    return shared


def _level_name(shared,model,name,level,origin,axes):
    key,guid = level["id"],level.get("ifc_guid")
    if guid not in shared:
        return f"{name}::{key}",True
    digests,seen = shared[guid]
    if name not in digests or name in seen:
        raise ValueError(f"{name}: unexpected duplicate shared storey")
    parents = (model.get("ifc_project_guid"),model.get("site",{}).get("ifc_guid"),
               model.get("building",{}).get("ifc_guid"))
    if (not all(isinstance(p,str) and re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",p) for p in parents)
            or len(set((*parents,guid)))!=4):
        raise ValueError("A shared storey needs distinct IFC project, site and building identities")
    identity = (parents,model.get("project_id"),model["site"],model["building"],level,
                model.get("map_conversion"),origin,axes)
    if seen and next(iter(seen.values()))!=identity:
        raise ValueError(f"{name}: shared storey, spatial parents or placement disagree")
    seen[name] = identity
    return f"{min(digests)}::{key}",len(seen)==1


def federate(models: dict, transforms: dict, *, project_id="federation",shared_storeys=None) -> dict:
    """Place each source in a reviewed shared frame. Never infer georeferencing."""
    if not isinstance(models,dict) or len(models) < 2:
        raise ValueError("Federation requires at least two named models")
    if not isinstance(transforms,dict) or set(models) != set(transforms):
        raise ValueError("Provide an explicit alignment for every model")
    result = dict(project_id=project_id,params={},elements=[],federation={},review_required=True,
                  warnings=["Independent source models. Quantities are not consolidated."])
    documents,guids = set(),set()
    shared = _shared_levels(shared_storeys,models)
    explicit_levels = any(isinstance(m,dict) and "storeys" in m for m in models.values())

    def unique(item):
        guid = item.get("ifc_guid")
        if guid and guid in guids:
            raise ValueError(f"Federation has duplicate IFC identity {guid}")
        if guid:
            guids.add(guid)

    for name,model in models.items():
        if not isinstance(name,str) or not re.fullmatch("[A-Za-z0-9_-]{1,48}",name):
            raise ValueError("Use short alphanumeric source names")
        frame = transforms[name]
        if not isinstance(frame,dict) or not isinstance(frame.get("evidence"),str) or not frame["evidence"].strip():
            raise ValueError(f"{name}: alignment requires source evidence")
        origin,axes = vector(frame.get("origin")),basis(frame.get("axes"))
        if set(frame).difference(("origin","axes","evidence")):
            raise ValueError("Only rigid transforms in metres are supported")
        bodies = solids(model,allow_reference=True)
        type_bindings(model,bodies)
        for guid,definition in model.get("ifc_types",{}).items():
            shared_types = result.setdefault("ifc_types",{})
            if guid in shared_types:
                if shared_types[guid]!=definition:
                    raise ValueError(f"{name}: shared IFC type conflict {guid}")
                continue
            unique({"ifc_guid":guid})
            shared_types[guid] = deepcopy(definition)
        source_hash = model.get("source_sha256")
        if source_hash and source_hash in documents:
            raise ValueError(f"{name}: duplicate source file")
        documents.add(source_hash)
        result["federation"][name] = dict(project_id=model.get("project_id"),sha256=source_hash,
                                           transform=deepcopy(frame),count=len(bodies))
        if "map_conversion" in model:
            result["federation"][name]["map_conversion"] = deepcopy(model["map_conversion"])
        levels,assignment = storeys(model,bodies)
        merge_assemblies(result,model,bodies,levels,assignment,name,origin,axes,unique)
        if model.get("ifc_source_schema")==IFC43:
            result["ifc_source_schema"] = IFC43
        merge_facilities(result,model,name,origin,axes,unique)
        merge_stays(result,model,name,origin,axes,unique)
        merge_alignments(result,model,name,origin,axes,unique)
        merge_surfaces(result,model,name,origin,axes,unique)
        level_names = {}
        if explicit_levels and levels:
            if dist(axes[2],(0,0,1))>1e-9:
                raise ValueError(f"{name}: preserve the vertical axis for storeys")
            for key,level in levels.items():
                level_names[key],first = _level_name(shared,model,name,level,origin,axes)
                if first:
                    unique(level)
                    result.setdefault("storeys",[]).append(dict(level,id=level_names[key],
                        elevation_m=origin[2]+level["elevation_m"]))
        for key,item in connections(model,bodies).items():
            unique(item)
            link = dict(item,id=f"{name}::{key}")
            for endpoint in ("from","to"):
                link[endpoint] = name+"::"+item[endpoint]
            result.setdefault("connections",[]).append(link)
        for body in bodies:
            e = deepcopy(body.element)
            for item in [e,*e.get("openings",[])]:
                unique(item)
            e.update(id=f"{name}::{body.id}",source_model=name,source_id=body.id,
                     origin=list(transform(origin,axes,body.origin)),
                     axes=[list(transform((0.,0.,0.),axes,v)) for v in body.axes])
            if body.shape=="swept_disk":
                del e["origin"],e["axes"]
                for segment in e["path"]:
                    for field in ("start","mid","end"):
                        if field in segment:
                            segment[field] = list(transform(origin,axes,segment[field]))
            if e.get("parent"):
                e["parent"] = name+"::"+e["parent"]
            if "facility" in e:
                e["facility"] = name+"::"+e["facility"]
            elif explicit_levels:
                e["storey"] = level_names[assignment[body.id]]
            if e.get("space"):
                e["space"] = name+"::"+e["space"]
            for opening in e.get("openings",[]):
                opening["id"] = name+"::"+opening["id"]
                if opening.get("filling"):
                    opening["filling"] = name+"::"+opening["filling"]
            solid(e)
            result["elements"].append(e)
    if shared:
        if any(expected.keys()!=seen.keys() for expected,seen in shared.values()):
            raise ValueError("A reviewed storey is missing from a declared IFC source")
        result["shared_storeys"] = deepcopy(shared_storeys)
    combined = solids(result,allow_reference=True)
    merged_levels,merged_places = storeys(result,combined)
    groups,_ = hierarchy(result,combined,merged_levels,merged_places)
    type_bindings(result,combined)
    classifications([*combined,*groups.values()],result.get("ifc_types"))
    connections(result,combined)
    return result


def _opening_state(body):
    return sorted((o.id,o.item.get("filling"),o.item.get("ifc_guid"),o.rect,
                   o.item.get("facets",o.centre is not None)) for o in body.voids)


def _class_state(body):
    return sorted(body.element.get("classifications",[]),key=lambda c:sorted(c.items()))


def _relation_delta(old,new):
    result = {}
    for key in sorted(old.keys() | new.keys()):
        a,b = old.get(key),new.get(key)
        if a and b and (not a.get("ifc_guid") or not b.get("ifc_guid")):
            a,b = dict(a),dict(b)
            a.pop("ifc_guid",None)
            b.pop("ifc_guid",None)
        if a != b:
            result[key] = [a,b]
    return result


def compare_models(before, after, *, tolerance_m=1e-6):
    """Distinguish edits to object location, shape, material and source facts."""
    tolerance,_ = _lengths(tolerance_m)
    if before.get("project_id") != after.get("project_id") and not (
        before.get("ifc_project_guid") and before["ifc_project_guid"] == after.get("ifc_project_guid")
    ):
        raise ValueError("Different project identities require explicit reconciliation")
    a = {body.id:body for body in solids(before,allow_reference=True)}
    b = {body.id:body for body in solids(after,allow_reference=True)}
    type_bindings(before,a.values())
    type_bindings(after,b.values())
    type_changes = _relation_delta(before.get("ifc_types",{}),after.get("ifc_types",{}))
    prior_levels,prior_places = storeys(before,a.values())
    next_levels,next_places = storeys(after,b.values())
    prior_groups,_ = hierarchy(before,a.values(),prior_levels,prior_places)
    next_groups,_ = hierarchy(after,b.values(),next_levels,next_places)
    prior_links,next_links = connections(before,a.values()),connections(after,b.values())
    added = sorted(b.keys()-a.keys())
    removed = sorted(a.keys()-b.keys())
    changed = {}
    for key in sorted(a.keys() & b.keys()):
        old,new = a[key],b[key]
        changes = {}
        if dist(old.origin,new.origin) > tolerance:
            changes["translation_m"] = list(_vec(new.origin,old.origin))
        if any(dist(u,v)>1e-9 for u,v in zip(old.axes,new.axes)):
            changes["axes"] = [old.axes,new.axes]
        if old.shape!="swept_disk" and new.shape!="swept_disk" and dist(old.extrusion_axis,new.extrusion_axis)>1e-9:
            changes["extrusion_axis"] = [old.extrusion_axis,new.extrusion_axis]
        size_changed = any(abs(u-v)>tolerance for u,v in zip(old.size,new.size))
        profile_changed = (len(old.profile) != len(new.profile) or
                           any(dist(u,v)>tolerance for u,v in zip(sorted(old.profile),sorted(new.profile))))
        prev,curr = _opening_state(old),_opening_state(new)
        if len(prev) != len(curr) or any(
            p[:2] != q[:2] or p[4] != q[4] or (p[2] and q[2] and p[2] != q[2])
            or any(abs(u-v)>tolerance for u,v in zip(p[3],q[3])) for p,q in zip(prev,curr)
        ):
            changes["openings"] = [prev,curr]
        section_a,section_b = (body.element.get("section_profile") for body in (old,new))
        if section_a!=section_b:
            changes["section_profile"] = [section_a,section_b]
        axes = [b.element.get("section_axis","box") for b in (old,new)]
        if axes[0]!=axes[1]:
            changes["section_axis"] = axes
        if old.shape==new.shape=="swept_disk":
            paths = [b.element["path"] for b in (old,new)]
            if len(paths[0])!=len(paths[1]) or any(
                p["kind"]!=q["kind"] or any(dist(p[k],q[k])>tolerance for k in p if k!="kind")
                for p,q in zip(*paths)
            ):
                changes["path"] = paths
            if abs(old.radius-new.radius)*2>tolerance:
                changes["diameter_m"] = [2*old.radius,2*new.radius]
        if (size_changed or profile_changed or old.shape != new.shape or section_a!=section_b
                or changes.keys() & {"openings","path","diameter_m","extrusion_axis"}):
            changes.update(shape=[old.shape,new.shape],size_m=[old.size,new.size],
                           body_volume_delta_m3=new.volume-old.volume)
        if prior_places.get(key) != next_places.get(key):
            changes["storey"] = [prior_places.get(key),next_places.get(key)]
        if _class_state(old) != _class_state(new):
            changes["classifications"] = [_class_state(old),_class_state(new)]
        old_material,old_source = material_state(before,old.element)
        next_material,next_source = material_state(after,new.element)
        if old_material!=next_material:
            changes["material"] = [old_material,next_material]
        if old_source!=next_source and "type" in (old_source,next_source):
            changes["material_source"] = [old_source,next_source]
        if new.element.get("ifc_type_guid") in type_changes:
            changes["ifc_type_change"] = new.element["ifc_type_guid"]
        for prop in ("type","ifc_type_guid","material_layers","parent","quantities","properties","property_sets",
                     "quantity_sets","representation","space","facility","ifc_predefined_type","ifc_construction_type",
                     "ifc_rebar"):
            left,right = old.element.get(prop),new.element.get(prop)
            if prop=="ifc_rebar":
                left,right = ({**{"role":"NOTDEFINED"},**(v or {})} for v in (left,right))
            if left != right:
                changes[prop] = [left,right]
        if old.element.get("ifc_guid") and new.element.get("ifc_guid"):
            if old.element["ifc_guid"] != new.element["ifc_guid"]:
                changes["identity"] = [old.element["ifc_guid"],new.element["ifc_guid"]]
        if changes:
            changed[key] = changes
    return dict(added=added,removed=removed,changed=changed,tolerance_m=tolerance,ifc_types=type_changes,
                **({"assemblies":compare_assemblies(prior_groups,next_groups,tolerance)} if prior_groups or next_groups else {}),
                unchanged=len(a.keys() & b.keys())-len(changed),
                storeys=_relation_delta(prior_levels,next_levels),connections=_relation_delta(prior_links,next_links),
                facilities=_relation_delta(*compare_facilities(before,after,tolerance)),
                axis_members=_relation_delta(*compare_stays(before,after,tolerance)),
                alignments=_relation_delta(*compare_alignments(before,after,tolerance)),
                terrains=_relation_delta(*compare_surfaces(before,after,tolerance)),
                map_conversion=_relation_delta({"grid":before.get("map_conversion")},{"grid":after.get("map_conversion")}))


def _unit(v):
    length = hypot(*v)
    if length < 1e-12:
        return None
    return _scale(v,1/length)


def _axes(vectors):
    unique = set()
    for v in vectors:
        direction = _unit(v)
        if direction is None:
            continue
        rounded = tuple(round(x,12) for x in direction)
        if rounded not in unique:
            unique.add(rounded)
            unique.add(tuple(-x for x in rounded))
            yield direction


class _Hull:
    def __init__(self, body):
        self.body = body
        self.points = body.vertices()
        n = len(body.profile)
        self.edges = [(i,(i+1)%n) for i in range(n)]
        self.edges += [(i+n,j+n) for i,j in self.edges]
        self.edges += [(i,i+n) for i in range(n)]
        z = body.axes[2]
        perimeter = [_vec(self.points[j],self.points[i]) for i,j in self.edges[:n]]
        direction = transform((0.,0.,0.),body.axes,body.extrusion_axis)
        self.directions = list(_axes([direction,*perimeter]))
        self.normals = list(_axes([z,*(cross(direction,v) for v in perimeter)]))
        # The inscribed polygon underestimates the cylinder by at most this
        # radial distance. Keep near-threshold pairs for explicit review.
        self.margin = body.outer_margin
        if body.shape=="circle":
            self.margin += body.size[0]/2*(1-cos(pi/CIRCLE_SEGMENTS))
        bounds = list(zip(*self.points))
        self.low = tuple(min(c)-self.margin for c in bounds)
        self.high = tuple(max(c)+self.margin for c in bounds)

    def project(self,axis):
        p = [x*axis[0]+y*axis[1]+z*axis[2] for x,y,z in self.points]
        return min(p),max(p)


def _sat(a, b, cutoff):
    # A face normal or edge cross-product separates disjoint convex polyhedra.
    # The two directed overlaps also preserve the containment case.
    pairs = (cross(u,v) for u in a.directions for v in b.directions)
    least = float("inf")
    axis = None
    for n in _axes([*a.normals,*b.normals,*pairs]):
        alo,ahi = a.project(n)
        blo,bhi = b.project(n)
        left,right = ahi-blo,bhi-alo
        if min(left,right) < -cutoff:
            return None
        if min(left,right) < least:
            least,axis = (left,n) if left <= right else (right,_scale(n,-1))
    return least,axis


def _point_segment_sq(p,q,v,length_sq):
    w = _vec(p,q)
    t = min(1.,max(0.,dot(w,v)/length_sq))
    d = _vec(w,_scale(v,t))
    return dot(d,d)


def _edge_distance_sq(p,q,r,s):
    u,v,w = _vec(q,p),_vec(s,r),_vec(p,r)
    a,b,c,d,e = dot(u,u),dot(u,v),dot(v,v),dot(u,w),dot(v,w)
    det = a*c-b*b
    if det > 1e-14*a*c:
        i,j = (b*e-c*d)/det,(a*e-b*d)/det
        if 0 <= i <= 1 and 0 <= j <= 1:
            delta = _vec(_vec(w,_scale(v,j)),_scale(u,-i))
            return dot(delta,delta)
    return min(_point_segment_sq(p,r,v,c),_point_segment_sq(q,r,v,c),
               _point_segment_sq(r,p,u,a),_point_segment_sq(s,p,u,a))


def _gap(a,b):
    # The minimum between two disjoint polyhedra lies at vertex/face or
    # edge/edge features. Do not use a projected gap as a Euclidean clearance.
    best = float("inf")
    for u,v in [(a,b),(b,a)]:
        for i,j,k in u.body.faces():
            p,q,r = u.points[i],u.points[j],u.points[k]
            n = _unit(cross(_vec(q,p),_vec(r,p)))
            if not n:
                continue
            edge_planes = [(t,cross(n,_vec(s,t))) for t,s in ((p,q),(q,r),(r,p))]
            for w in v.points:
                d = dot(n,_vec(w,p))**2
                if d < best and all(dot(edge,_vec(w,t)) >= -1e-15 for t,edge in edge_planes):
                    best = d
    for i,j in a.edges:
        for k,l in b.edges:
            best = min(best,_edge_distance_sq(a.points[i],a.points[j],b.points[k],b.points[l]))
    return best**.5


def _inside(host,hole,xy,radius):
    if hole.centre:
        return hole.clearance(xy,radius)
    x,y = xy
    left,bottom,right,top = hole.rect
    width,height = host.size[:2]
    # A door at the edge has no sill. Only boundaries with material on the
    # far side can reduce the available clearance.
    distances = [(x-left,(-1.,0.),left>0.),(right-x,(1.,0.),right<width),
                 (y-bottom,(0.,-1.),bottom>0.),(top-y,(0.,1.),top<height)]
    if any(gap<radius-_EPS for gap,_,_ in distances):
        return -1.,(0.,0.)
    return min((gap-radius,n) for gap,n,material in distances if material)


def _bore_clearance(host,shaft):
    """Exact separation for a convex insert or aligned tube contained in a through-hole."""
    if (not host.cuts or shaft.shape=="swept_disk" or shaft.extrusion_axis!=(0.,0.,1.)
            or (shaft.cuts and not shaft.annular) or
            dist(cross(shaft.axes[2],host.axes[2]),(0,0,0))>1e-10):
        return None
    def local(x,y,z):
        point = transform(shaft.origin,shaft.axes,(x,y,z))
        return tuple(dot(_vec(point,host.origin),v) for v in host.axes)
    r = shaft.size[0]/2 if shaft.round_outer else 0.
    profile = [(r,r)] if r else shaft.profile
    points = [local(x,y,0.) for x,y in profile]
    end = local(*profile[0],shaft.size[2])
    if (dist(points[0][:2],end[:2])>_EPS or any(abs(p[2]-points[0][2])>_EPS for p in points)):
        return None
    lo,hi = sorted((points[0][2],end[2]))
    if lo>host.size[2]:
        dz,z = host.size[2]-lo,(host.size[2]+lo)/2
    elif hi<0:
        dz,z = -hi,hi/2
    else:
        dz,z = 0.,(max(lo,0.)+min(hi,host.size[2]))/2
    for hole in host.cuts:
        gap,(u,v),xy = min((*_inside(host,hole,p[:2],r),p[:2]) for p in points)
        if gap>=-_EPS:
            gap = max(0.,gap)
            point = (xy[0]+u*(r+gap/2),xy[1]+v*(r+gap/2),z)
            direction = _unit((gap*u,gap*v,dz)) or (u,v,0.)
            return (hypot(gap,dz),transform((0,0,0),host.axes,direction),
                    transform(host.origin,host.axes,point))
    return None


def _parallel_clearance(a,b):
    """Closest external surfaces for parallel, side-by-side circular extrusions."""
    if not a.round_outer or not b.round_outer or hypot(*cross(a.axes[2],b.axes[2]))>1e-10:
        return None
    ra,rb = a.size[0]/2,b.size[0]/2
    centre = transform(a.origin,a.axes,(ra,ra,0.))
    def local(z):
        p = transform(b.origin,b.axes,(rb,rb,z))
        return tuple(dot(_vec(p,centre),v) for v in a.axes)
    start,end = local(0.),local(b.size[2])
    d = hypot(*start[:2])
    if d<ra+rb or dist(start[:2],end[:2])>_EPS:
        return None
    u,v = start[0]/d,start[1]/d
    lo,hi = sorted((start[2],end[2]))
    za = min(a.size[2],max(0.,(max(0.,lo)+min(a.size[2],hi))/2))
    zb = min(hi,max(lo,za))
    gap = d-ra-rb
    point = (u*(ra+gap/2),v*(ra+gap/2),(za+zb)/2)
    axis = _unit((gap*u,gap*v,zb-za)) or (u,v,0.)
    return hypot(gap,zb-za),transform((0,0,0),a.axes,axis),transform(centre,a.axes,point)


def _plate_clearance(a,b,first,second,limit):
    """Verify a face gap by matching an envelope bound with two real surface points.

    A point in either opening is not on a face. Failing to find a matching
    point says nothing about the actual clearance, so keep the full fallback.
    """
    if not all(body.shape=="rectangle" and body.voids for body in (first,second)):
        return None
    normal = _unit(cross(*first.axes[:2]))
    # Subtract the common origin before projecting. The lower bound uses
    # all eight corners of each convex envelope, including any small tilt.
    left,right = ([dot(_vec(p,first.origin),normal) for p in shell.points] for shell in (a,b))
    ahead,behind = min(right)-max(left),min(left)-max(right)
    lower = max(ahead,behind)
    if lower < -_EPS/10:
        return None
    if behind>ahead:
        normal = _scale(normal,-1.)
    face_a = first.size[2] if dot(normal,first.axes[2])>0 else 0.
    face_b = 0. if dot(normal,second.axes[2])>0 else second.size[2]

    def on_face(body,x,y,z):
        if not (_EPS<x<body.size[0]-_EPS and _EPS<y<body.size[1]-_EPS):
            return None
        for hole in body.voids:
            # Exclude the entire bounding rectangle even for a circular
            # hole. A missed witness only costs another sample or fallback.
            u,v,w,h = hole.rect
            if u-_EPS<=x<=w+_EPS and v-_EPS<=y<=h+_EPS:
                return None
        return transform(body.origin,body.axes,(x,y,z))

    trials = []
    for axis,length in zip(first.axes[:2],first.size):
        extent = [dot(_vec(p,first.origin),axis) for p in b.points]
        lo,hi = max(0.,min(extent)),min(length,max(extent))
        if hi<=lo:
            return None
        trials.append([lo+(hi-lo)*t for t in (.5,.25,.75,.0625,.9375)])
    for x in trials[0]:
        for y in trials[1]:
            p = on_face(first,x,y,face_a)
            if p is None:
                continue
            u,v = (dot(_vec(p,second.origin),axis) for axis in second.axes[:2])
            q = on_face(second,u,v,face_b)
            if q is None:
                continue
            upper = dist(p,q)
            if (abs(upper-lower)<=_EPS/10 and
                    (upper+_EPS<limit)==(max(0.,lower)+_EPS<limit)):
                return upper,normal,tuple((x+y)/2 for x,y in zip(p,q))
    return None


def _bars_separated(first,second,clearance):
    """Only cull proven-distant paths. End caps and intersections need solid tests."""
    if (first.shape!="swept_disk" and second.shape!="swept_disk") or any(
        body.shape!="swept_disk" and not body.round_outer for body in (first,second)
    ):
        return False
    from ._analysis_bar_clearance import Distances,Piece
    def axis(body):
        if body.shape=="swept_disk":
            return body.path_bounds,body.radius
        r = body.size[0]/2
        a,b = (transform(body.origin,body.axes,(r,r,z)) for z in (0.,body.size[2]))
        p = Piece(a,b,body.axes[2])
        box = p.box()
        return dict(pieces=[(p,box)],box=box),r
    a,r = axis(first)
    b,s = axis(second)
    return Distances(1e-7).bars(a,b,r+s,clearance,clearance) is None


def _issue_key(ids):
    return sha256(repr(sorted(ids)).encode()).hexdigest()[:20]


def _check(a,b,tolerance,clearance):
    margin = a.margin+b.margin
    cut_error = a.body.cavity_margin+b.body.cavity_margin
    result = _sat(a,b,clearance+margin+_EPS)
    if result is None:
        return None
    depth,axis = result
    gap = None
    if depth > tolerance+cut_error+_EPS:
        kind = "overlap"
    elif depth+margin > tolerance+_EPS:
        kind = "review"
    elif clearance > 0:
        gap = _gap(a,b) if depth < -_EPS else 0.
        if gap-margin+_EPS >= clearance:
            return None
        kind = "clearance" if gap+cut_error+_EPS < clearance else "review"
    else:
        return None
    ids = [a.body.id,b.body.id]
    key = _issue_key(ids)
    focus = [(max(al,bl)+min(ah,bh))/2 for al,ah,bl,bh in zip(a.low,a.high,b.low,b.high)]
    return dict(id=key,elements=ids,kind=kind,depth_m=max(0.,depth),gap_m=gap,
                axis=list(axis),focus_m=focus,mesh_uncertainty_m=margin+cut_error)


def _near(a,b,distance):
    return all(min(ah-bl,bh-al)>=-distance for al,ah,bl,bh in zip(a.low,a.high,b.low,b.high))


def _sweep(hulls,distance):
    if len(hulls)<2:
        return
    axis = max(range(3),key=lambda i:max(h.high[i] for h in hulls)-min(h.low[i] for h in hulls))
    active = []
    for b in sorted(hulls,key=lambda h:(h.low[axis],h.body.id)):
        active = [a for a in active if a.high[axis]+distance >= b.low[axis]]
        for a in active:
            if a.body.id!=b.body.id and _near(a,b,distance):
                yield a,b
        active.append(b)


def _part_pairs(left,right,distance):
    if min(len(left),len(right))==1:
        for a in left:
            for b in right:
                if _near(a,b,distance):
                    yield a,b
    else:
        for a,b in _sweep([*left,*right],distance):
            yield (a,b) if a.body.id==left[0].body.id else (b,a)


def _touch_or_separate(a,b,first,second):
    """Exact outer solids bound every drilled piece. A contact alone has zero depth."""
    if not (first.cuts or second.cuts) or any(
        body.shape=="swept_disk" or body.round_outer or shell.margin
        for body,shell in ((first,a),(second,b))
    ):
        return False
    if any(u-x<=_EPS or v-y<=_EPS for u,x,v,y in zip(a.high,b.low,b.high,a.low)):
        return True
    overlap = _sat(a,b,_EPS)
    return overlap is None or overlap[0]<=_EPS


def _priority(item):
    # A pierced body can touch several parts of one other object.
    rank = {"overlap":3,"clearance":2,"review":1}
    return rank[item["kind"]],item["depth_m"],-(item["gap_m"] or 0)


def clashes(model, *, tolerance_m=0., clearance_m=0., cross_source_only=False,
            exclude=(), max_candidates=100_000, include_spaces=False,focus=None):
    """Screen pairs. Contact alone is not a hard clash. No automatic exemptions."""
    tolerance,clearance = _lengths(tolerance_m,clearance_m)
    if type(max_candidates) is not int or max_candidates < 1:
        raise ValueError("Expected a positive integer candidate limit")
    bodies = solids(model)
    whole = {b.id:b for b in bodies}
    all_ids = set(whole)
    groups = {}
    if "assemblies" in model:
        groups,_ = hierarchy(model,bodies,*storeys(model,bodies))
    selected = None
    if focus is not None:
        valid = all_ids|groups.keys()
        if (not isinstance(focus,(list,tuple)) or not focus or len(focus)>len(valid)
                or not all(isinstance(k,str) and k in valid for k in focus) or len(set(focus))!=len(focus)):
            raise ValueError("The focus must list distinct product or assembly IDs in the model")
        # Save the resolved product set. A later BCF recheck must follow those
        # product GUIDs even if a recipient replaces or dissolves the assembly.
        selected = set(focus)&all_ids
        for key in groups.keys()&set(focus):
            selected.update(groups[key].leaves)
    if cross_source_only and any(not b.element.get("source_model") for b in bodies):
        raise ValueError("Cross-source screening requires a federated model")
    omit = set()
    for pair in exclude:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or not set(pair)<=all_ids or pair[0]==pair[1]:
            raise ValueError("Each exclusion must name two distinct elements")
        omit.add(frozenset(pair))
    ignored = {b.id for b in bodies if b.element["type"] == "space" and not include_spaces}
    # Broad phase on whole envelopes first. A plate with 24 bores may
    # yield over a thousand prisms. Only materialise them for a pair which
    # cannot use exact radial clearance.
    def envelope(b):
        if b.shape=="swept_disk":
            return solid(dict(id=b.id,type="rebar",origin=b.origin,size=b.size))
        if not b.cuts:
            return b
        item = dict(b.element,openings=[])
        item.pop("section_profile",None)
        item.pop("section_axis",None)
        return solid(item)
    envelopes = [_Hull(envelope(b)) for b in bodies if b.id not in ignored]
    cache,issues = {},{}
    def parts(hull):
        key = hull.body.id
        if key not in cache:
            body = whole[key]
            if body.cuts or body.shape=="swept_disk":
                cache[key] = [_Hull(part) for part in body.parts()]
            else:
                cache[key] = [hull]
        return cache[key]

    checked,part_checks,analytic = 0,0,0
    for a,b in _sweep(envelopes,clearance+_EPS):
        first,second = whole[a.body.id],whole[b.body.id]
        if selected is not None and first.id not in selected and second.id not in selected:
            continue
        if cross_source_only and first.element["source_model"]==second.element["source_model"]:
            continue
        pair = frozenset((first.id,second.id))
        if pair in omit:
            continue
        checked += 1
        if checked>max_candidates:
            raise ValueError("Too many candidate pairs. Select fewer elements or a smaller zone.")
        if _bars_separated(first,second,clearance):
            analytic += 1
            continue
        measured = (_parallel_clearance(first,second) or _bore_clearance(first,second)
                    or _bore_clearance(second,first) or
                    (clearance and _plate_clearance(a,b,first,second,clearance)))
        if measured:
            analytic += 1
            gap,direction,point = measured
            if gap+_EPS<clearance:
                key = _issue_key(pair)
                issues[key] = dict(id=key,elements=[first.id,second.id],kind="clearance",
                                   depth_m=0.,gap_m=gap,axis=list(direction),
                                   focus_m=list(point),mesh_uncertainty_m=0.)
            continue
        if not clearance and _touch_or_separate(a,b,first,second):
            continue
        for u,v in _part_pairs(parts(a),parts(b),clearance+_EPS):
            part_checks += 1
            if part_checks>max_candidates:
                raise ValueError("Too many candidate part pairs. Select a smaller zone.")
            issue = _check(u,v,tolerance,clearance)
            if issue:
                old = issues.get(issue["id"])
                if old is None or _priority(issue)>_priority(old):
                    issues[issue["id"]] = issue
    return dict(candidates=checked,part_checks=part_checks,analytic_clearances=analytic,
                issues=list(issues.values()),tolerance_m=tolerance,clearance_m=clearance,
                cross_source_only=cross_source_only,excluded_pairs=sorted(sorted(pair) for pair in omit),
                omitted_spaces=sorted(ignored),review_required=True,
                **({"focus":sorted(selected)} if selected else {}),
                **({"omitted_axis_members":sorted(axis_members(model))} if model.get("axis_members") else {}),
                **({"omitted_terrains":sorted(surfaces(model))} if model.get("terrains") else {}),
                **({"omitted_alignments":sorted(alignments(model))} if model.get("alignments") else {}))


def _move_fills(model,bodies,old,new,correction):
    positions = {b.id:(i,b) for i,b in enumerate(bodies)}
    prior = {opening.id:opening for opening in old.voids}
    moved = {}
    for opening in new.voids:
        fill = opening.item.get("filling")
        previous = prior.get(opening.id)
        if not fill or not previous or previous.item.get("filling") != fill:
            continue
        i,child = positions[fill]
        delta = _vec(child.origin,old.origin)
        x,y,z = (dot(delta,v) for v in old.axes)
        dx,dy = _vec(opening.rect[:2],previous.rect[:2])
        origin = transform(new.origin,new.axes,(x+dx,y+dy,z))
        local_axes = [[dot(v,w) for w in old.axes] for v in child.axes]
        axes = [transform((0,0,0),new.axes,v) for v in local_axes]
        if dist(origin,child.origin) <= 1e-10 and all(dist(v,w)<=1e-10 for v,w in zip(axes,child.axes)):
            continue
        e = model["elements"][i]
        moved[fill] = {k:e[k] for k in ("origin","axes")}
        e.update(origin=list(origin),axes=list(map(list,axes)),review_required=True)
        e.setdefault("sources",[]).append(dict(correction,host=new.id))
    return moved


def edit_imported(model, element_id, changes, source):
    """Revise a reviewed import. Keep a trace and separate obsolete source facts."""
    if not model.get("source_sha256") or "analysis" in model:
        raise ValueError("Use the project journal to edit generated models")
    allowed = {"size","origin","axes","profile","material","openings","storey","space","facility",
               "classifications","property_sets","quantity_sets","material_layers","section_profile","section_axis",
               "path","diameter_m","ifc_rebar","extrusion_axis"}
    if not isinstance(changes,dict) or not changes or set(changes).difference(allowed):
        raise ValueError("Expected a geometry, placement, classification, set or material change")
    if not isinstance(source,str) or not source.strip():
        raise ValueError("Provide a source for the correction")
    if changes.get("material") is not None and (not isinstance(changes["material"],str)
                                  or not changes["material"].strip() or len(changes["material"])>255):
        raise ValueError("Invalid material label")
    if "profile" in changes and not changes["profile"]:
        raise ValueError("Supply a complete replacement profile")
    bodies = solids(model)
    index = next((i for i,b in enumerate(bodies) if b.id==element_id),None)
    if index is None:
        raise ValueError("Unknown element ID")
    prior = bodies[index]
    if {"path","diameter_m"} & changes.keys() and prior.shape!="swept_disk":
        raise ValueError("Only a swept bar has an editable centreline and diameter")
    if "ifc_rebar" in changes:
        if prior.element["type"]!="rebar":
            raise ValueError("Expected a reinforcing bar")
        from ._ifc_bars import _bar_fields
        _bar_fields(changes["ifc_rebar"],model.get("ifc_source_schema","IFC4"))
    type_bindings(model,bodies)
    old_material,old_source = material_state(model,prior.element)
    edits = deepcopy(changes)
    if "size" in edits and prior.shape == "polygon" and "profile" not in edits:
        dx,dy,_ = vector(edits["size"])
        edits["profile"] = [[x*dx/prior.size[0],y*dy/prior.size[1]] for x,y in prior.profile]
    result = deepcopy(model)
    e = result["elements"][index]
    default_material = result.get("ifc_types",{}).get(e.get("ifc_type_guid"),{}).get("material")
    inherit = "material" in edits and edits["material"] is None
    if inherit and (not default_material or edits.get("material_layers",e.get("material_layers")) is not None):
        raise ValueError("Restoring a shared material requires a type material and no layer specification")
    old = {k:e.get(k) for k in edits}
    source_change = "material" in edits and (old_source=="type")!=inherit
    if (old==edits or (inherit and set(edits)=={"material"})) and not source_change:
        raise ValueError("The element is unchanged")
    e.update(edits)
    if inherit:
        e.update(material=default_material,material_from_type=True)
    elif set(edits).intersection(("material","material_layers")):
        e.pop("material_from_type",None)
    validate_sets(e)
    if "material_layers" in edits and edits["material_layers"] is None:
        if "material" not in edits:
            raise ValueError("Supply the replacement material when clearing material layers")
        if "material_layers" not in prior.element:
            raise ValueError("No material layers to clear")
        e.pop("material_layers")
    if e.get("space") is None:
        e.pop("space",None)
    if "path" in edits:
        e.pop("centreline_length_m",None)
    shape = solid(e)
    if shape.shape=="swept_disk":
        e["centreline_length_m"] = shape.length
    layer_axis(shape)
    history = result.setdefault("corrections",[])
    correction = {"correction":len(history)+1,"source":source}
    if "openings" in edits:
        prior_cuts = {o.id:o.item for o in prior.voids}
        for cut in shape.voids:
            original = prior_cuts.get(cut.id,{})
            if "ifc_guid" in original and cut.item.setdefault("ifc_guid",original["ifc_guid"]) != original["ifc_guid"]:
                raise ValueError("Cannot change an opening identity")
            if original != cut.item:
                cut.item.setdefault("sources",deepcopy(original.get("sources",[]))).append(correction)
    related = _move_fills(result,bodies,prior,shape,correction)
    updated = solids(result)
    levels,assignment = storeys(result,updated)
    groups,_ = hierarchy(result,updated,levels,assignment)
    type_bindings(result,updated)
    classifications([*updated,*groups.values()],result.get("ifc_types"))
    affected = {element_id,*related}
    for key,node in groups.items():
        if affected.intersection(node.leaves):
            result.setdefault("warnings",[]).append(f"Check assembly {key} after the edit")
    for key,link in connections(result,updated).items():
        if element_id in (link["from"],link["to"]) or any(uid in (link["from"],link["to"]) for uid in related):
            result.setdefault("warnings",[]).append(f"Check connection {key} after the edit")
    if "ifc_properties" in e:
        e["source_ifc_properties"] = e.pop("ifc_properties")
    e["body_volume_m3"] = shape.volume
    new_material,new_source = material_state(result,e)
    if old_material!=new_material or edits.keys() & {
            "material_layers","size","profile","openings","section_profile","path","diameter_m","ifc_rebar",
            "extrusion_axis"}:
        archive_quantities(e,keep_replacement="quantity_sets" in edits)
        archive_assembly_quantities(result,groups,affected,source)
        result.setdefault("warnings",[]).append(f"{element_id}: remeasure commercial quantities before use")
    e["basis"] = "user correction"
    e["review_required"] = True
    history.append({"element":element_id,"before":old,"after":deepcopy(edits),"source":source,
                    "previous_fill_placements":related})
    if source_change:
        history[-1]["material_sources"] = [old_source,new_source]
    e.setdefault("sources",[]).append(correction)
    result["review_required"] = True
    return result
