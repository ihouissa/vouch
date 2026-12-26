"""Local mesh inspection and narrow, evidence-preserving prism reconstruction."""
from hashlib import sha256
from io import BytesIO
from math import dist, fsum, hypot, isclose
import re
import struct
from urllib.parse import unquote

from ._dxf import read_dxf
from ._exchange_geometry import cross, dot, normal, number, solid, solids, vector
from ._gltf_import import gltf_objects
from ._faceted import cycles, name_openings, orientation, reconstruct, simplify

MESH_FORMATS = ("obj","stl","glb","gltf","dxf")
MAX_TRIANGLES = 250_000


def _delta(a,b):
    return a[0]-b[0],a[1]-b[1],a[2]-b[2]


def _face(points):
    n = len(points)
    if n < 3 or n>256:
        raise ValueError("Expected 3 to 256 vertices per face")
    if n>3:
        # A fan is valid for strictly convex, coplanar polygons only.
        axis = normal(*points[:3])
        if any(abs(dot(axis,_delta(p,points[0])))>1e-7 for p in points):
            raise ValueError("Nonplanar polygon")
        for i,p in enumerate(points):
            q = points[(i+1)%n]
            inward = cross(axis,_delta(q,p))
            if any(dot(inward,_delta(v,p))<=0 for j,v in enumerate(points) if j not in (i,(i+1)%n)):
                raise ValueError("Expected a simple convex polygon")
    for i in range(1,n-1):
        yield points[0],points[i],points[i+1]


def _point(values):
    return vector(tuple(float(v) for v in values))


def _lines(data):
    for line in BytesIO(data):
        if len(line)>65536:
            raise ValueError("Mesh text line exceeds 64 KiB")
        yield line.decode("utf-8").strip()


def _index(raw,count):
    if not re.fullmatch(r"[+-]?[0-9]{1,12}",raw):
        raise ValueError("Invalid OBJ index")
    value = int(raw)
    if value==0 or abs(value)>count:
        raise ValueError("OBJ index outside declared vertices")
    return value-1 if value>0 else count+value


def _obj(data):
    encoded = data.startswith(tuple(b"# "+brand+b" unissued review mesh, metres, +Z up, percent-encoded IDs"
                                     for brand in (b"Vouch", b"Proven")))
    vertices,faces = [],[]
    textures,normals,count = 0,0,0
    label = "obj"
    for line in _lines(data):
        tokens = line.partition("#")[0].split()
        if not tokens:
            continue
        kind,*args = tokens
        if kind=="o":
            if faces:
                yield label,faces
                faces = []
            name = " ".join(args)
            label = unquote(name,errors="strict") if encoded else name
        elif kind=="v":
            if len(vertices)>=3*MAX_TRIANGLES or len(args) not in (3,4) or (len(args)==4 and float(args[3])!=1):
                raise ValueError("Invalid or excessive OBJ vertices")
            vertices.append(_point(args[:3]))
        elif kind=="vt":
            if not 1<=len(args)<=3:
                raise ValueError("Invalid OBJ texture coordinates")
            for value in args:
                number(float(value))
            textures += 1
        elif kind=="vn":
            _point(args)
            normals += 1
        elif kind=="f":
            selected = []
            for token in args:
                fields = token.split("/")
                if len(fields)>3:
                    raise ValueError("Invalid OBJ face fields")
                selected.append(vertices[_index(fields[0],len(vertices))])
                if len(fields)>=2 and fields[1]:
                    _index(fields[1],textures)
                if len(fields)==3:
                    _index(fields[2],normals)
            count += len(selected)-2
            if count>MAX_TRIANGLES:
                raise ValueError("Too many OBJ triangles")
            faces.extend(_face(selected))
        elif kind not in ("g","s","mtllib","usemtl"):
            raise ValueError("Unsupported OBJ record")
    if faces:
        yield label,faces


def _ascii_stl(data):
    rows = iter(line.split() for line in _lines(data) if line)
    start = next(rows,[])
    if start[:1]!=["solid"]:
        raise ValueError("Invalid ASCII STL header")
    for tokens in rows:
        if tokens[0]=="endsolid":
            if next(rows,None) is not None:
                raise ValueError("Trailing records after STL solid")
            return
        if tokens[:2]!=["facet","normal"] or next(rows,[])!=["outer","loop"]:
            raise ValueError("Invalid STL facet")
        _point(tokens[2:])
        pts = []
        for _ in range(3):
            row = next(rows,[])
            if row[:1]!=["vertex"]:
                raise ValueError("Missing STL vertex")
            pts.append(_point(row[1:]))
        if next(rows,[])!=["endloop"] or next(rows,[])!=["endfacet"]:
            raise ValueError("Invalid STL facet termination")
        yield tuple(pts)
    raise ValueError("Missing STL endsolid")


def _binary_stl(data):
    for values in struct.iter_unpack("<12fH",memoryview(data)[84:]):
        vector(values[:3])
        yield values[3:6],values[6:9],values[9:12]


def _stl(data):
    if len(data)>=84 and len(data)==84+50*struct.unpack_from("<I",data,80)[0]:
        yield "stl",_binary_stl(data)
    elif data.lstrip().startswith(b"solid"):
        yield "stl",_ascii_stl(data)
    else:
        raise ValueError("Invalid STL length or header")


def _dxf_faces(entities):
    for e in entities:
        if e["type"]!="3DFACE":
            raise ValueError("Only DXF faces are supported in mesh mode")
        yield from _face(e["points"])


def _scale(triangles,factor,axis):
    def convert(p):
        x,y,z = (v*factor for v in p)
        return (x,-z,y) if axis=="y" else (x,y,z)
    for face in triangles:
        yield tuple(convert(p) for p in face)


def _objects(data,fmt,unit_m,up_axis):
    if not isinstance(data,bytes) or not 0<len(data)<=64*1024*1024 or fmt not in MESH_FORMATS:
        raise ValueError("Expected a supported mesh file of up to 64 MiB")
    if fmt in ("glb","gltf"):
        if unit_m is not None or up_axis is not None:
            raise ValueError("glTF defines its own units and up axis")
        return 1.,"y",gltf_objects(data,fmt=="glb",MAX_TRIANGLES)
    if fmt=="dxf":
        if up_axis is not None:
            raise ValueError("DXF uses project Z up")
        result = read_dxf(data,unit_m=unit_m,require_z=True)
        return result["source_length_to_m"],"z",[("dxf",_dxf_faces(result["entities"]))]
    if unit_m is None or number(unit_m)<=0 or up_axis not in ("y","z"):
        raise ValueError("OBJ and STL require confirmed metres per unit and up axis y or z")
    items = _obj(data) if fmt=="obj" else _stl(data)
    return unit_m,up_axis,((label,_scale(tris,unit_m,up_axis)) for label,tris in items)


def _edges(face):
    a,b,c = face
    return (a,b),(b,c),(c,a)


class _Surface:
    def __init__(self,triangles,budget):
        self.points,self.faces = [],[]
        index = {}
        edges = {}
        self.area = 0.
        consistent = True
        for face in triangles:
            if len(self.faces)>=budget:
                raise ValueError("Mesh exceeds the triangle limit")
            ids = []
            for v in face:
                p = vector(v)
                if max(map(abs,p))>1e8:
                    raise ValueError("Mesh vertex exceeds local model limits")
                if p not in index:
                    index[p] = len(self.points)
                    self.points.append(p)
                ids.append(index[p])
            a,b,c = (self.points[i] for i in ids)
            area = hypot(*cross(_delta(b,a),_delta(c,a)))/2
            if area<=0:
                raise ValueError("Degenerate mesh triangle")
            self.area += area
            for edge in _edges(ids):
                if edge in edges:
                    consistent = False
                edges[edge] = len(self.faces)
            self.faces.append(tuple(ids))
        if not self.faces:
            raise ValueError("Empty mesh object")
        self.closed = consistent and all((v,u) in edges for u,v in edges)
        self.edges = edges if self.closed else {}

    def _volume(self,indices):
        reference = self.points[self.faces[indices[0]][0]]
        def tetrahedron(i):
            a,b,c = (_delta(self.points[v],reference) for v in self.faces[i])
            return dot(a,cross(b,c))/6
        return fsum(map(tetrahedron,indices))

    def summary(self):
        return dict(vertices=len(self.points),triangles=len(self.faces),
                    min_m=[min(v[i] for v in self.points) for i in range(3)],
                    max_m=[max(v[i] for v in self.points) for i in range(3)],
                    area_m2=self.area,closed_oriented_edges=self.closed,
                    signed_volume_m3=self._volume(range(len(self.faces))) if self.closed else None)

    def _neighbours(self,index):
        for u,v in _edges(self.faces[index]):
            yield self.edges[v,u]

    def _components(self):
        if not self.closed:
            raise ValueError("Mesh is open, inconsistently oriented or non-manifold")
        seen = set()
        for index in range(len(self.faces)):
            if index in seen:
                continue
            component = [index]
            seen.add(index)
            for face in component:
                for neighbour in self._neighbours(face):
                    if neighbour not in seen:
                        component.append(neighbour)
                        seen.add(neighbour)
            yield component

    def _planes(self,part):
        # Merge adjacent coplanar triangles and walk the remaining oriented
        # boundary edges. Inner loops wind opposite to the outer boundary.
        pending = set(part)
        norms = {i:normal(*(self.points[v] for v in self.faces[i])) for i in part}
        for i in part:
            if i not in pending:
                continue
            pending.remove(i)
            group = [i]
            origin = self.points[self.faces[i][0]]
            axis = norms[i]
            for face in group:
                for n in self._neighbours(face):
                    if n not in pending or dot(axis,norms[n]) < 1-1e-8:
                        continue
                    if all(abs(dot(_delta(self.points[v],origin),axis))<=1e-7 for v in self.faces[n]):
                        group.append(n)
                        pending.remove(n)
            members = set(group)
            boundary = {}
            for j in group:
                for u,v in _edges(self.faces[j]):
                    if self.edges[v,u] not in members:
                        if u in boundary:
                            raise ValueError("Branched mesh face")
                        boundary[u] = v
            if len(boundary)<3:
                raise ValueError("Missing mesh face boundary")
            outer,inner = [],[]
            for ring in cycles(boundary.items()):
                loop = simplify(ring,self.points)
                if not 3<=len(loop)<=256:
                    raise ValueError("Unsupported mesh boundary complexity")
                if orientation(loop,self.points,axis)>0:
                    outer.append(loop)
                else:
                    inner.append(loop)
            if len(outer)!=1 or len(inner)>24:
                raise ValueError("Unsupported mesh face boundaries")
            yield outer[0],axis,inner

    def prisms(self):
        for part in self._components():
            if len(part)>32768:
                raise ValueError("Mesh component exceeds prism complexity limit")
            volume = self._volume(part)
            if volume<=0:
                raise ValueError("Expected an outward, positive-volume shell")
            geometry = reconstruct(list(self._planes(part)),self.points)
            candidate = solid(dict(id="reference",type="solid",**geometry))
            if not isclose(candidate.volume,volume,rel_tol=2e-6,abs_tol=1e-12):
                raise ValueError("Reconstructed prism disagrees with mesh volume")
            yield geometry,candidate.volume


def _read(data,file_format,unit_m,up_axis,editable):
    factor,axis,objects = _objects(data,file_format,unit_m,up_axis)
    digest = sha256(data).hexdigest()
    result = dict(source_sha256=digest,source_format=file_format,source_length_to_m=factor,
                  source_up_axis=axis,review_required=True,issue_allowed=False,
                  warnings=["Local metres, Z up. No material, exact curve or BIM class inferred.",
                            "No external resources opened. Edge closure cannot rule out the presence of self-intersection."])
    records,elements,total = {},[],0
    for label,triangles in objects:
        if not isinstance(label,str) or not label.strip() or len(label)>255 or label in records:
            raise ValueError("Expected distinct mesh object names of up to 255 characters")
        if len(records)>=50000:
            raise ValueError("Too many mesh objects")
        surface = _Surface(triangles,MAX_TRIANGLES-total)
        total += len(surface.faces)
        records[label] = surface.summary()
        if editable:
            parts = list(surface.prisms())
            for i,(geometry,volume) in enumerate(parts,1):
                identity = label if len(parts)==1 else f"{label}-{i}"
                source = dict(format=file_format,object=label,component=i,sha256=digest,
                              length_to_m=factor,up_axis=axis)
                name_openings(geometry,f"mesh-{len(records)}-{i}",source)
                elements.append(dict(id=identity,type="solid",material=None,sources=[source],
                                     body_volume_m3=volume,**geometry))
    if not total:
        raise ValueError("No mesh geometry")
    if editable:
        result.update(project_id=digest,params={},elements=elements)
        solids(result)
    else:
        result.update(objects=records,triangle_count=total)
    return result


def read_mesh(data,file_format,*,unit_m=None,up_axis=None,editable=False):
    """Report local geometry. With editable=True accept only verified right prisms."""
    try:
        return _read(data,file_format,unit_m,up_axis,editable)
    except (IndexError,KeyError,AttributeError,OverflowError,TypeError,RecursionError,struct.error) as error:
        raise ValueError(f"Invalid mesh structure: {error}") from error
