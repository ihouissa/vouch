"""Planar IFC boundaries. Preserve straight edges and exact full circular arc chains."""
from math import atan2,dist,fsum,hypot,isclose,tau

from ._exchange_geometry import number,vector
from ._faceted import faceted_tube,inner_cut,same_ring
from ._step_reader import Entity

_TOL = 1e-8


def _table(reader,ref,dimensions):
    if ref not in reader.curve_tables:
        entity = reader.record(ref,"IFCCARTESIANPOINTLIST"+str(dimensions)+"D")
        raw = entity[0]
        if len(entity.args)!=1 or not isinstance(raw,tuple) or not 2<=len(raw)<=8192:
            raise ValueError("Expected 2 to 8192 indexed IFC coordinates")
        coords = tuple(tuple(number(x*reader.factor) for x in vector(p,dimensions)) for p in raw)
        reader.curve_tables[ref] = coords
    points = reader.curve_tables[ref]
    if len(points[0])!=dimensions:
        raise ValueError("Unexpected IFC point list dimension")
    return points


def _arc(a,b,c):
    """Solve the circumcentre after translation. The middle point sets the sweep sign."""
    u,v = b[0]-a[0],b[1]-a[1]
    x,y = c[0]-a[0],c[1]-a[1]
    determinant = 2*(u*y-v*x)
    if (min(dist(a,b),dist(a,c),dist(b,c))<=_TOL
            or abs(determinant)<=1e-10*hypot(u,v)*hypot(x,y)):
        raise ValueError("Repeated or collinear IFC arc points")
    ab,ac = u*u+v*v,x*x+y*y
    centre = (a[0]+(y*ab-v*ac)/determinant,a[1]+(u*ac-x*ab)/determinant)
    radius = dist(a,centre)
    if not _TOL<radius<=5e5:
        raise ValueError("IFC arc radius outside the supported range")
    first,mid,last = (atan2(q-centre[1],p-centre[0]) for p,q in (a,b,c))
    sign = 1 if determinant>0 else -1
    sweep = (sign*(last-first))%tau
    if not 0<(sign*(mid-first))%tau<sweep:
        raise ValueError("Invalid IFC arc sequence")
    return centre,radius,sign*sweep


def _indexed(reader,ref,curve,dimensions):
    if len(curve.args)!=3 or curve[2] not in (None,".F."):
        raise ValueError("Self-intersecting or malformed indexed IFC curve")
    coords = _table(reader,curve[0],dimensions)
    source = dict(sha256=reader.digest,record=ref.id,points_record=curve[0].id)
    parts = curve[1]
    if parts is None:
        if len(coords)>257:
            raise ValueError("Too many IFC outline points")
        return coords,None,dict(source,implicit_lines=True)
    if not isinstance(parts,tuple) or not 1<=len(parts)<=256:
        raise ValueError("Expected one to 256 IFC curve segments")
    line,arc = "IFCLINEINDEX","IFCARCINDEX"
    path,arcs = [],[]
    for segment in parts:
        if not isinstance(segment,Entity) or segment.name not in (line,arc) or len(segment.args)!=1:
            raise ValueError("Unsupported IFC curve segment")
        indices = segment[0]
        if (not isinstance(indices,tuple) or not 2<=len(indices)<=257
                or any(type(i) is not int or not 1<=i<=len(coords) for i in indices)):
            raise ValueError("Invalid IFC curve index")
        if not path:
            path.append(indices[0])
        if path[-1]!=indices[0]:
            raise ValueError("IFC curve segments require a common endpoint index")
        if segment.name==arc:
            if dimensions!=2 or len(indices)!=3 or len(path)!=len(arcs)+1:
                raise ValueError("Expected only planar IFC arcs with three indices")
            arcs.append(_arc(*(coords[i-1] for i in indices)))
            path.append(indices[-1])
        else:
            if arcs:
                raise ValueError("Mixed line and arc boundaries require a curved profile")
            path.extend(indices[1:])
        if len(path)>257:
            raise ValueError("Too many IFC outline points")
    points = tuple(coords[i-1] for i in path)
    if not arcs:
        return points,None,dict(source,line_indices=len(parts))
    (centre,radius,sweep) = arcs[0]
    if (len(arcs)<2 or dist(points[0],points[-1])>_TOL or
            any(dist(centre,p)>_TOL or abs(radius-r)>_TOL or t*sweep<=0 for p,r,t in arcs)
            or not isclose(abs(fsum(t for p,r,t in arcs)),tau,rel_tol=1e-10)):
        raise ValueError("IFC arcs must describe exactly one full circle")
    return None,(*centre,radius),dict(source,arc_indices=len(parts))


def _curve(reader,ref,n):
    record = reader.record(ref,"IFCPOLYLINE","IFCINDEXEDPOLYCURVE","IFCCIRCLE")
    if record.name=="IFCINDEXEDPOLYCURVE":
        return _indexed(reader,ref,record,n)
    if record.name=="IFCCIRCLE":
        if n!=2:
            raise ValueError("Expected a straight 3D IFC axis")
        placement = reader.record(record[0],"IFCAXIS2PLACEMENT2D")
        centre = reader.point(placement[0],2)
        if placement[1] is not None:
            reader.direction(placement[1],2)
        return None,(*centre,number(record[1])*reader.factor),None
    if not isinstance(record[0],tuple) or not 2<=len(record[0])<=257:
        raise ValueError("Expected 2 to 257 IFC polyline points")
    return tuple(reader.point(p,n) for p in record[0]),None,None


def axis_endpoints(reader,ref):
    points,_,_ = _curve(reader,ref,3)
    if len(points)!=2 or dist(*points)<=_TOL:
        raise ValueError("Expected two IFC section axis points")
    return points


def _boundary(reader,ref):
    points,circle,source = _curve(reader,ref,2)
    if circle is not None:
        if not _TOL<circle[2]<=5e5:
            raise ValueError("Invalid circular IFC profile radius")
        return None,circle,source
    if len(points)<4 or dist(points[0],points[-1])>_TOL:
        raise ValueError("Unclosed IFC profile")
    if any(dist(a,b)<=_TOL for a,b in zip(points,points[1:])):
        raise ValueError("Coincident IFC boundary vertices")
    return points[:-1],None,source


def arbitrary_profile(reader,profile):
    """Return the corner placement, bounding dimensions and explicit shape."""
    inner = profile.name=="IFCARBITRARYPROFILEDEFWITHVOIDS"
    outer,circle,source = _boundary(reader,profile[2])
    extra = {"ifc_boundary":source} if source else {}
    if circle is not None:
        cx,cy,r = circle
        if inner:
            if not isinstance(profile[3],tuple) or len(profile[3])!=1:
                raise ValueError("Expected one circular hollow section core")
            ref, = profile[3]
            _,bore,details = _boundary(reader,ref)
            if not bore or dist(circle[:2],bore[:2])>_TOL or bore[2]>=r:
                raise ValueError("A circular hollow section requires a smaller concentric bore")
            spec = dict(shape="chs",wall_thickness_m=r-bore[2])
            if profile[1] is not None:
                spec["name"] = profile[1]
            extra["section_profile"] = spec
            extra["ifc_core_boundary"] = details or dict(sha256=reader.digest,record=ref.id)
        else:
            extra["cylinder"] = True
        return (cx-r,cy-r,0.),2*r,2*r,extra
    xs,ys = zip(*outer)
    x,y = min(xs),min(ys)
    dx,dy = max(xs)-x,max(ys)-y
    outline = [[u-x,v-y] for u,v in outer]
    rectangle = same_ring(outline,[(0.,0.),(dx,0.),(dx,dy),(0.,dy)])
    if not inner:
        if not (source and rectangle):
            extra["profile"] = outline
        return (x,y,0.),dx,dy,extra
    if not isinstance(profile[3],tuple) or not 1<=len(profile[3])<=24:
        raise ValueError("Invalid bore count")
    if not rectangle:
        if len(profile[3])!=1:
            raise ValueError("Bores require a rectangular outer profile")
        ref, = profile[3]
        points,bore,details = _boundary(reader,ref)
        if bore:
            raise ValueError("Mixed circular and polygonal tube boundaries")
        corner,diameter,spec = faceted_tube(outer,points)
        if profile[1] is not None:
            spec["name"] = profile[1]
        extra["section_profile"] = spec
        if details:
            extra["ifc_core_boundary"] = details
        return corner,diameter,diameter,extra
    holes = []
    for ring in profile[3]:
        points,circle,details = _boundary(reader,ring)
        if circle:
            cx,cy,r = circle
            cut = dict(origin=[cx-x-r,cy-y-r],size=[2*r,2*r],cylinder=True)
        else:
            cut = inner_cut([(u-x,v-y) for u,v in points])
        cut["sources"] = [details or dict(sha256=reader.digest,record=ring.id)]
        holes.append(cut)
    extra["_bores"] = holes
    return (x,y,0.),dx,dy,extra
