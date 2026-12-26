"""Editable, outward IFC4 face sets. Coordinates stay in product metres here."""
from collections import Counter
from math import fsum, hypot, isclose

from ._exchange_geometry import cross, dot, number, solid, vector
from ._faceted import TOL, delta, edges, orientation, reconstruct, unit
from ._mesh_import import _Surface, _face

FACET_TYPES = ("IFCTRIANGULATEDFACESET","IFCPOLYGONALFACESET","IFCFACETEDBREP")
_MAX_FACES = 32768
_MAX_INDICES = 98304


def _list(value,minimum,maximum):
    if not isinstance(value,tuple) or not minimum<=len(value)<=maximum:
        raise ValueError("Unsupported IFC face set size")
    return value


def _index(key,count):
    if type(key)!=int or not 1<=key<=count:
        raise ValueError("Invalid IFC facet vertex index")
    return key-1


def _indexed(reader,item):
    coords = reader.record(item[0],"IFCCARTESIANPOINTLIST3D")
    if len(coords.args)!=1:
        raise ValueError("Expected an IFC4 coordinate list")
    points = [tuple(number(c*reader.factor) for c in vector(row)) for row in _list(coords[0],4,_MAX_INDICES)]
    triangular = item.name=="IFCTRIANGULATEDFACESET"
    if len(item.args)!=(5 if triangular else 4):
        raise ValueError("Invalid IFC face set attributes")
    closed,faces,map_indices = item.args[-3:]
    if closed not in (None,".T."):
        raise ValueError("Expected a closed IFC face set")
    order = (range(len(points)) if map_indices is None else
             [_index(key,len(points)) for key in _list(map_indices,4,_MAX_INDICES)])
    if triangular and item[1] is not None:
        for v in _list(item[1],len(order),len(order)):
            if hypot(*vector(v))<=1e-12:
                raise ValueError("Zero IFC vertex normal")

    total = 0
    def ring(indices):
        nonlocal total
        _list(indices,3,3 if triangular else 256)
        total += len(indices)
        if total>_MAX_INDICES:
            raise ValueError("Excessive IFC facet indices")
        return tuple(order[_index(k,len(order))] for k in indices)

    loops = []
    for ref in _list(faces,4,_MAX_FACES):
        if triangular:
            loops.append((ring(ref),[]))
        else:
            face = reader.record(ref,"IFCINDEXEDPOLYGONALFACE","IFCINDEXEDPOLYGONALFACEWITHVOIDS")
            pierced = face.name.endswith("WITHVOIDS")
            if len(face.args)!=(2 if pierced else 1):
                raise ValueError("Invalid IFC polygon face fields")
            holes = [ring(loop) for loop in _list(face[1],1,24)] if pierced else []
            loops.append((ring(face[0]),holes))
    return points,loops,dict(declared_closed=True if closed else None,
                             normal_count=len(item[1]) if triangular and item[1] else 0,
                             indirect_indices=map_indices is not None)


def _brep(reader,item):
    shell = reader.record(item[0],"IFCCLOSEDSHELL")
    if len(item.args)!=1 or len(shell.args)!=1:
        raise ValueError("Invalid IFC faceted shell")
    points,loops = {},[]
    total = 0
    for ref in _list(shell[0],4,_MAX_FACES):
        face = reader.record(ref,"IFCFACE")
        outer,inner = None,[]
        bounds = _list(face[0],1,25)
        for link in bounds:
            boundary = reader.record(link,"IFCFACEOUTERBOUND","IFCFACEBOUND")
            loop = reader.record(boundary[0],"IFCPOLYLOOP")
            if (len(face.args)!=1 or len(boundary.args)!=2 or len(loop.args)!=1
                    or boundary[1] not in (".T.",".F.")):
                raise ValueError("Invalid IFC face boundary")
            ring = _list(loop[0],3,256)
            total += len(ring)
            if total>_MAX_INDICES:
                raise ValueError("Excessive IFC facet indices")
            for point in ring:
                if point not in points:
                    points[point] = reader.point(point)
            if boundary[1]==".F.":
                ring = ring[::-1]
            if boundary.name=="IFCFACEOUTERBOUND" or len(bounds)==1:
                if outer:
                    raise ValueError("Several outer IFC face boundaries")
                outer = ring
            else:
                inner.append(ring)
        if not outer:
            raise ValueError("Missing outer IFC face boundary")
        loops.append((outer,inner))
    return points,loops,dict(declared_closed=True)


def _oriented_faces(points,loops):
    """Use the directed area vector, including on a concave, notched wall."""
    directed = Counter()
    faces = []
    for outer,inner in loops:
        vertices = [p for ring in (outer,*inner) for p in ring]
        if len(set(vertices))!=len(vertices):
            raise ValueError("Repeated IFC face point")
        p0 = points[outer[0]]
        normals = [cross(delta(points[a],p0),delta(points[b],p0)) for a,b in edges(outer)]
        axis = unit(tuple(fsum(c) for c in zip(*normals)))
        if any(abs(dot(delta(points[p],p0),axis))>TOL for p in vertices):
            raise ValueError("Nonplanar IFC face")
        if any(orientation(ring,points,axis)>=0 for ring in inner):
            raise ValueError("Reversed IFC inner boundary")
        for ring in (outer,*inner):
            directed.update(edges(ring))
        faces.append((outer,axis,inner))
    if any(directed[a,b]!=1 or directed[b,a]!=1 for a,b in directed):
        raise ValueError("IFC shell is open, inconsistently oriented or non-manifold")
    return faces


def _prism(points,loops):
    coords = points.values() if isinstance(points,dict) else points
    if any(max(map(abs,p))>1e8 for p in coords):
        raise ValueError("IFC facet vertex exceeds local model limits")
    faces = _oriented_faces(points,loops)
    if all(not inner and len(outer)<=4 for outer,inner in loops):
        # Join coplanar subdivisions. Require exactly one connected prism.
        triangles = (tri for loop,_ in loops for tri in _face([points[p] for p in loop]))
        parts = _Surface(triangles,_MAX_FACES).prisms()
        geometry,_ = next(parts)
        if next(parts,None) is not None:
            raise ValueError("Expected one connected IFC faceted solid")
        return geometry
    geometry = reconstruct(faces,points)
    body = solid(dict(id="IFC",type="solid",**geometry))
    reference = points[loops[0][0][0]]
    volume = fsum(dot(delta(points[outer[0]],reference),axis)*
                  fsum(orientation(ring,points,axis) for ring in (outer,*inner))/6
                  for outer,axis,inner in faces)
    if volume<=0 or not isclose(volume,body.volume,rel_tol=2e-6,abs_tol=1e-12):
        raise ValueError("IFC facet orientation or volume differs from the recovered solid")
    return geometry


def decode(reader,ref,item):
    points,loops,source = (_brep(reader,item) if item.name=="IFCFACETEDBREP" else _indexed(reader,item))
    geometry = _prism(points,loops)
    source.update(record=ref.id,kind=item.name,face_count=len(loops),point_count=len(points))
    geometry["ifc_facets"] = source
    return geometry
