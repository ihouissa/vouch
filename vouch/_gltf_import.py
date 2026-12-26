"""Static glTF 2.0 triangle reader. Embedded geometry only, with no URI lookup."""
from base64 import b64decode
import json
from math import isclose
import struct

from ._exchange_geometry import IDENTITY, cross, dot, transform, vector

_ZERO = (0.,0.,0.)


def _integer(n):
    if type(n) is not int or n < 0:
        raise ValueError("Expected an unsigned integer in glTF")
    return n


def _item(entries,key):
    if not isinstance(entries,list) or _integer(key) >= len(entries):
        raise ValueError("Invalid glTF array reference")
    return entries[key]


def _unique(items):
    obj = dict(items)
    if len(obj)!=len(items):
        raise ValueError("Duplicate glTF JSON field")
    return obj


def _document(data,binary):
    payload = None
    if binary:
        signature,version,size = struct.unpack_from("<4sII",data)
        if signature!=b"glTF" or version!=2 or size!=len(data):
            raise ValueError("Invalid GLB header")
        offset,chunks = 12,[]
        for kind in (b"JSON",b"BIN\0"):
            length,tag = struct.unpack_from("<I4s",data,offset)
            offset += 8
            if tag!=kind or length%4 or offset+length>len(data):
                raise ValueError("Invalid GLB chunk")
            chunks.append(data[offset:offset+length])
            offset += length
        if offset!=size:
            raise ValueError("Unexpected GLB chunks")
        data,payload = chunks
    doc = json.loads(data.decode("utf-8"),object_pairs_hook=_unique)
    json.dumps(doc,allow_nan=False)
    if doc["asset"]["version"]!="2.0" or len(doc["buffers"])!=1:
        raise ValueError("Expected glTF 2.0 with a single buffer")
    if any(doc.get(k) for k in ("animations","skins","extensionsRequired","images","textures")):
        raise ValueError("Only static, untextured glTF without required extensions is supported")
    buffer = doc["buffers"][0]
    length = _integer(buffer["byteLength"])
    if binary:
        if "uri" in buffer or not 0<=len(payload)-length<=3 or any(payload[length:]):
            raise ValueError("Invalid GLB buffer length or padding")
        payload = payload[:length]
    else:
        header,_,body = buffer.get("uri","").partition(",")
        if header not in ("data:application/octet-stream;base64","data:application/gltf-buffer;base64"):
            raise ValueError("External glTF files and network URIs are disabled")
        payload = b64decode(body,validate=True)
        if len(payload)!=length:
            raise ValueError("glTF payload length mismatch")
    return doc,payload


def _local(node):
    if "matrix" in node:
        if any(k in node for k in ("translation","rotation","scale")):
            raise ValueError("Conflicting glTF local transforms")
        m = vector(node["matrix"],16)
        if m[3::4] != (0.,0.,0.,1.):
            raise ValueError("Expected an affine glTF transform")
        return m[12:15],(m[0:3],m[4:7],m[8:11])
    origin = vector(node.get("translation",_ZERO))
    scale = vector(node.get("scale",(1,1,1)))
    x,y,z,w = vector(node.get("rotation",(0.,0.,0.,1.)),4)
    if not isclose(x*x+y*y+z*z+w*w,1.,abs_tol=1e-6):
        raise ValueError("Expected a unit rotation quaternion")
    axes = ((1-2*(y*y+z*z),2*(x*y+w*z),2*(x*z-w*y)),
            (2*(x*y-w*z),1-2*(x*x+z*z),2*(y*z+w*x)),
            (2*(x*z+w*y),2*(y*z-w*x),1-2*(x*x+y*y)))
    return origin,tuple(tuple(t*s for t in axis) for axis,s in zip(axes,scale))


class _Scene:
    def __init__(self,data,binary,limit):
        self.doc,self.payload = _document(data,binary)
        self.remaining = limit
        self.points_left = 3*limit
        self.visited = set()
        self.cache = {}

    def values(self,index,*,positions):
        key = (_integer(index),positions)
        if key in self.cache:
            return self.cache[key]
        a = _item(self.doc["accessors"],index)
        v = _item(self.doc["bufferViews"],a["bufferView"])
        if (_integer(v["buffer"])!=0 or "sparse" in a or v.get("extensions") or a.get("extensions")
                or a.get("normalized",False) is not False):
            raise ValueError("Unsupported glTF accessor or buffer view")
        component = _integer(a["componentType"])
        if positions and a["type"]=="VEC3" and component==5126:
            decoder = struct.Struct("<3f")
        elif not positions and a["type"]=="SCALAR" and component in (5121,5123,5125):
            decoder = struct.Struct({5121:"<B",5123:"<H",5125:"<I"}[component])
        else:
            raise ValueError("Expected float position vectors or unsigned scalar indices")
        start,size = _integer(v.get("byteOffset",0)),_integer(v["byteLength"])
        offset,count = _integer(a.get("byteOffset",0)),_integer(a["count"])
        step = _integer(v.get("byteStride",decoder.size))
        if "byteStride" in v and (not positions or step%4 or step>252 or step<decoder.size):
            raise ValueError("Invalid glTF vertex stride")
        align = 4 if positions else decoder.size
        if (offset%align or (start+offset)%align or count<1 or start+size>len(self.payload)
                or offset+(count-1)*step+decoder.size>size):
            raise ValueError("glTF accessor exceeds its view or is misaligned")
        if positions:
            self.points_left -= count
            if self.points_left<0:
                raise ValueError("Too many glTF positions")
        elif count>self.remaining*3:
            raise ValueError("Too many glTF indices")
        decoded = (decoder.unpack_from(self.payload,start+offset+i*step) for i in range(count))
        result = [vector(p) if positions else p[0] for p in decoded]
        if positions:
            for label,reducer in (("min",min),("max",max)):
                declared = vector(a[label])
                if any(not isclose(x,reducer(p[i] for p in result),abs_tol=1e-9,rel_tol=2e-7)
                       for i,x in enumerate(declared)):
                    raise ValueError("glTF position bounds differ from declared values")
        self.cache[key] = result
        return result

    def mesh(self,ref,origin,axes,reverse):
        primitives = _item(self.doc["meshes"],ref)["primitives"]
        if not isinstance(primitives,list) or not primitives:
            raise ValueError("Missing glTF mesh primitives")
        for p in primitives:
            if _integer(p.get("mode",4)) != 4 or p.get("extensions") or p.get("targets"):
                raise ValueError("Only ordinary glTF TRIANGLES are supported")
            positions = self.values(p["attributes"]["POSITION"],positions=True)
            indices = self.values(p["indices"],positions=False) if "indices" in p else range(len(positions))
            if len(indices)%3 or len(indices)>3*self.remaining:
                raise ValueError("Invalid or excessive glTF triangle count")
            self.remaining -= len(indices)//3
            for i in range(0,len(indices),3):
                points = []
                for j in indices[i:i+3]:
                    x,y,z = transform(origin,axes,_item(positions,j))
                    points.append((x,-z,y))
                if reverse:
                    points.reverse()
                yield tuple(points)

    def visit(self,index,origin=_ZERO,axes=IDENTITY,depth=0):
        node = _item(self.doc["nodes"],index)
        if index in self.visited or depth>64 or len(self.visited)>=50000:
            raise ValueError("Repeated, cyclic or excessive glTF node hierarchy")
        self.visited.add(index)
        if node.get("extensions") or any(k in node for k in ("skin","weights")):
            raise ValueError("Unsupported glTF node extension or deformation")
        point,directions = _local(node)
        origin = vector(transform(origin,axes,point))
        axes = tuple(vector(transform(_ZERO,axes,u)) for u in directions)
        det = dot(cross(axes[0],axes[1]),axes[2])
        if abs(det)<1e-25:
            raise ValueError("Singular glTF transform")
        if "mesh" in node:
            extras = node.get("extras")
            key = extras.get("elementId") if isinstance(extras,dict) else None
            key = key or node.get("name") or f"node-{index}"
            # Consume this primitive stream before descending to child nodes.
            yield key,self.mesh(node["mesh"],origin,axes,det<0)
        for child in node.get("children",[]):
            yield from self.visit(child,origin,axes,depth+1)

    def objects(self):
        scenes = self.doc["scenes"]
        if "scene" not in self.doc and len(scenes)!=1:
            raise ValueError("Select one active glTF scene")
        scene = _item(scenes,self.doc.get("scene",0))
        for root in scene["nodes"]:
            yield from self.visit(root)


def gltf_objects(data,binary,limit):
    scene = _Scene(data,binary,limit)
    yield from scene.objects()
