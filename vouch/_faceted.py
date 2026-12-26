"""Recover verified perpendicular extrusions from oriented planar boundaries."""
from itertools import product
from math import cos, dist, floor, fsum, hypot, pi, sin

from ._exchange_geometry import CIRCLE_SEGMENTS, cross, dot, solid, transform

TOL = 1e-7


def delta(a,b):
    return tuple(x-y for x,y in zip(a,b))


def unit(v):
    length = hypot(*v)
    if length <= 1e-12:
        raise ValueError("Zero facet direction")
    return tuple(x/length for x in v)


def edges(loop):
    return zip(loop,loop[1:]+loop[:1])


def cycles(boundary):
    """Split a set of oriented edges into separate simple rings."""
    next_point = {}
    for a,b in boundary:
        if a in next_point:
            raise ValueError("Branched face boundary")
        next_point[a] = b
    while next_point:
        start = next(iter(next_point))
        ring = [start]
        while ring[-1] in next_point:
            candidate = next_point.pop(ring[-1])
            if candidate==start:
                break
            ring.append(candidate)
        else:
            raise ValueError("Open face boundary")
        if len(ring)<3:
            raise ValueError("Missing face boundary")
        yield tuple(ring)


def simplify(ring,points):
    """Omit subdivisions on straight edges before matching opposite faces."""
    keep = []
    for i,key in enumerate(ring):
        a,b,c = [points[ring[j]] for j in (i-1,i,(i+1)%len(ring))]
        ab,bc = delta(b,a),delta(c,b)
        if dot(ab,bc)<=0 or hypot(*cross(ab,bc)) > 1e-8*hypot(*ab)*hypot(*bc):
            keep.append(key)
    if len(keep)<3:
        raise ValueError("Degenerate facet loop")
    return tuple(keep)


def orientation(ring,points,axis):
    reference = points[ring[0]]
    return fsum(dot(cross(delta(points[a],reference),delta(points[b],reference)),axis)
                for a,b in edges(ring))


def contours(body):
    """Walk cap edges so door notches and interior holes share mesh geometry."""
    if not body.cuts:
        return [body.profile]
    boundary = {}
    for triangle in body._cap():
        for a,b in edges(triangle):
            if (b,a) in boundary:
                del boundary[b,a]
            else:
                boundary[a,b] = None
    outer,holes = [],[]
    for ring in cycles(boundary):
        simple = []
        for i,p in enumerate(ring):
            a,b = ring[i-1],ring[(i+1)%len(ring)]
            if not any(a[k]==p[k]==b[k] for k in (0,1)):
                simple.append(p)
        if len(simple)<3:
            raise ValueError("Degenerate cap boundary")
        shifted = [delta(p,simple[0]) for p in simple]
        area = fsum(a[0]*b[1]-a[1]*b[0] for a,b in edges(shifted))
        if area>0:
            # Use a bottom, positive-X edge as the first extrusion edge.
            j = min(range(len(simple)),key=lambda i:simple[i][::-1])
            outer.append(tuple(simple[j:]+simple[:j]))
        else:
            holes.append(tuple(simple))
    if len(outer)!=1:
        raise ValueError("Expected one connected prism boundary")
    return outer+holes


def same_ring(a,b):
    if len(a)!=len(b) or not a:
        return False
    i = min(range(len(b)),key=lambda j:dist(a[0],b[j]))
    return any(all(dist(p,b[(i+step*j)%len(b)])<=TOL for j,p in enumerate(a)) for step in (1,-1))


def inner_cut(points):
    """Preserve an aligned rectangle or a regular 48-sided hole without fitting curves."""
    xs,ys = zip(*points)
    x,y = min(xs),min(ys)
    u,v = max(xs),max(ys)
    dx,dy = u-x,v-y
    if same_ring(points,[(x,y),(u,y),(u,v),(x,v)]):
        return dict(origin=[x,y],size=[dx,dy])
    if len(points)==CIRCLE_SEGMENTS and abs(dx-dy)<=TOL:
        r = (dx+dy)/4
        cx,cy = (x+u)/2,(y+v)/2
        angles = (2*pi*i/CIRCLE_SEGMENTS for i in range(CIRCLE_SEGMENTS))
        if same_ring(points,[(cx+r*cos(a),cy+r*sin(a)) for a in angles]):
            return dict(origin=[cx-r,cy-r],size=[2*r,2*r],facets=CIRCLE_SEGMENTS)
    raise ValueError("Unsupported inner facet loop")


def faceted_tube(outer,inner):
    """Both loops must match regular polygons on the same rays. Never fit an arc."""
    if len(outer)!=CIRCLE_SEGMENTS or len(inner)!=CIRCLE_SEGMENTS:
        raise ValueError("Expected a pair of 48-sided tube outlines")
    vertices = inner_cut(outer)
    core = inner_cut(inner)
    d,bore = vertices["size"][0],core["size"][0]
    centre = [v+d/2 for v in vertices["origin"]]
    if (not vertices.get("facets") or not core.get("facets") or bore>=d
            or dist(centre,[v+bore/2 for v in core["origin"]])>TOL):
        raise ValueError("Expected a concentric faceted tube")
    spec = dict(shape="faceted_tube",facets=CIRCLE_SEGMENTS,wall_thickness_m=(d-bore)/2)
    # Require the final body, including its common centre, to match both
    # boundaries. Float32 shifts may compound when comparing one ring at a time.
    body = solid(dict(id="tube",type="solid",origin=[0,0,0],size=[d,d,1.],section_profile=spec))
    for ring,check in zip((outer,inner),(body.profile,body.recesses[0].polygon()),strict=True):
        if not same_ring([delta(p,vertices["origin"]) for p in ring],check):
            raise ValueError("Faceted tube geometry disagrees with original contours")
    return (*vertices["origin"],0.),d,spec


def _notches(outer,dx,dy):
    def border(a,b):
        return any(abs(a[k]-v)<=TOL and abs(b[k]-v)<=TOL
                   for k,span in enumerate((dx,dy)) for v in (0.,span))
    outline = list(edges(outer))
    start = next((i+1 for i,(a,b) in enumerate(outline) if border(a,b)),None)
    if start is None:
        raise ValueError("No rectangular host edge")
    cut = []
    for a,b in outline[start:]+outline[:start]:
        if not border(a,b):
            if not cut:
                cut.append(a)
            cut.append(b)
        elif cut:
            if len(cut) not in (3,4):
                raise ValueError("Expected a rectangular edge opening")
            xs,ys = zip(*cut)
            x,y = min(xs),min(ys)
            yield dict(origin=[x,y],size=[max(xs)-x,max(ys)-y])
            cut = []


def _geometry(outer,inner,points,z,height):
    origin = points[outer[-1]]
    x = unit(delta(points[outer[-2]],origin))
    tube = len(inner)==1 and len(outer)==len(inner[0])==CIRCLE_SEGMENTS
    if tube:
        # A cap edge defines a chord. For two regular polygons choose a
        # radial direction instead, then validate every recovered vertex.
        centre = [fsum(coords)/len(outer) for coords in zip(*(points[k] for k in outer))]
        x = unit(delta(origin,centre))
    y = unit(cross(z,x))
    if tube:
        x = unit(cross(y,z))
    axes = (x,y,z)
    def xy(k):
        v = delta(points[k],origin)
        return dot(v,x),dot(v,y)
    face = [xy(k) for k in reversed(outer)]
    if tube:
        corner,diameter,spec = faceted_tube(face,[xy(k) for k in inner[0]])
        return dict(origin=list(transform(origin,axes,corner)),size=[diameter,diameter,height],
                    axes=list(map(list,axes)),section_profile=spec)
    xs,ys = zip(*face)
    u,v = min(xs),min(ys)
    dx,dy = max(xs)-u,max(ys)-v
    profile = [[a-u,b-v] for a,b in face]
    result = {"origin":list(transform(origin,axes,(u,v,0.))),
              "size":[dx,dy,height],"axes":list(map(list,axes))}
    if not inner and same_ring(profile,[(0.,0.),(dx,0.),(dx,dy),(0.,dy)]):
        return result
    aligned = all(min(abs(a[0]-b[0]),abs(a[1]-b[1]))<=TOL for a,b in edges(profile))
    if not inner and not aligned:
        result["profile"] = profile
        return result
    if not aligned:
        raise ValueError("Expected rectangular host around inner facet loop")
    holes = [[delta(xy(k),(u,v)) for k in ring] for ring in inner]
    cuts = list(_notches(profile,dx,dy))+[inner_cut(hole) for hole in holes]
    # Float32 positions can give equal, aligned holes slightly different
    # recovered diameters. Use the same tolerance as the host grid. Every
    # reconstructed boundary still has to match its input ring below.
    diameters = []
    for cut in cuts:
        if cut.get("facets"):
            width = cut["size"][0]
            width = next((d for d in diameters if abs(d-width)<=TOL),width)
            diameters.append(width)
            cut["size"] = [width,width]
    result["openings"] = [dict(item,id=f"opening-{i}") for i,item in enumerate(cuts,1)]
    body = solid(dict(id="faceted",type="solid",**result))
    found,*rings = contours(body)
    if (not same_ring(profile,found) or len(holes)!=len(rings)
            or any(not any(same_ring(h,r) for r in rings) for h in holes)):
        raise ValueError("Reconstructed openings disagree with original facet boundaries")
    return result


def _match(lower,upper,points,offset):
    """Match translated vertices by tolerance cells, including adjacent cells."""
    def cell(point):
        return tuple(floor(v/TOL) for v in point)
    cells = {}
    for ref in upper:
        cells.setdefault(cell(points[ref]),[]).append(ref)
    result = {}
    for ref in lower:
        p = tuple(v+w for v,w in zip(points[ref],offset))
        neighbours = (range(n-1,n+2) for n in cell(p))
        matches = [k for box in product(*neighbours) for k in cells.get(box,()) if dist(p,points[k])<=TOL]
        if len(matches)!=1:
            return None
        result[ref] = matches[0]
    return result if len(set(result.values()))==len(lower) else None


def reconstruct(faces,points):
    """Accept a pair of translated caps only when all side faces correspond."""
    if not 5<=len(faces)<=1254:
        raise ValueError("Unsupported prism face count")
    for i,(outer,axis,holes) in enumerate(faces):
        contours = [outer,*holes]
        rim = [ref for ring in contours for ref in ring]
        if len(faces)!=len(rim)+2:
            continue
        z = tuple(-x for x in axis)
        for j,(top,other,upper_holes) in enumerate(faces):
            if (len(top)!=len(outer) or len(upper_holes)!=len(holes) or dot(other,z)<1-1e-10):
                continue
            height = dot(delta(points[top[0]],points[outer[0]]),z)
            if height<1e-6:
                continue
            above = [top,*upper_holes]
            upper = [ref for ring in above for ref in ring]
            if len(upper)!=len(rim):
                continue
            match = _match(rim,upper,points,tuple(height*w for w in z))
            if not match:
                continue
            expected = {(match[b],match[a]) for ring in contours for a,b in edges(ring)}
            if expected!={edge for ring in above for edge in edges(ring)}:
                continue
            sides = {frozenset(loop) for n,(loop,_,inner) in enumerate(faces)
                     if n not in (i,j) and not inner and len(loop)==4}
            need = {frozenset((a,b,match[a],match[b])) for ring in contours for a,b in edges(ring)}
            if sides==need:
                return _geometry(outer,holes,points,z,height)
    raise ValueError("Unsupported faceted body. Expected a right prism with matched caps.")


def name_openings(geometry,prefix,source):
    for cut in geometry.get("openings",[]):
        cut["id"] = prefix+"-"+cut["id"]
        cut["sources"] = [source]
