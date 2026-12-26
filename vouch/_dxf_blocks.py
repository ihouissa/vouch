"""Local DXF block references. Preserve provenance and cap expanded work."""
from dataclasses import dataclass
from math import atan2, cos, degrees, dist, hypot, radians, sin

from ._dxf_measure import bounds, circular, polyline


def _checked(values):
    if any(not abs(n)<=1e8 for n in values):
        raise ValueError("Transformed DXF coordinate outside the supported range")
    return values


@dataclass(frozen=True)
class Placement:
    """A single cell within a block reference. Offsets rotate without local scaling."""
    trace: dict
    base: list
    offset: list
    origin: list
    scale: list
    cosine: float
    sine: float

    def xy(self,x,y):
        return [x*self.cosine-y*self.sine,x*self.sine+y*self.cosine]

    def point(self,p):
        x,y,z = ((a-b)*s for a,b,s in zip(p,self.base,self.scale))
        u,v = self.xy(x+self.offset[0],y+self.offset[1])
        return _checked([a+b for a,b in zip(self.origin,(u,v,z))])

    def direction(self,vector):
        return self.xy(vector[0]*self.scale[0],vector[1]*self.scale[1])


def _conformal(path):
    """Test the composed axes. Anisotropic ancestors may cancel each other."""
    x,y = [1.,0.],[0.,1.]
    for p in reversed(path):
        x,y = p.direction(x),p.direction(y)
    length = hypot(*x)
    sign = 1 if x[0]*y[1]>x[1]*y[0] else -1
    if (not 1e-12<length<=1e12 or
            dist(y,[-x[1]*sign,x[0]*sign])>1e-12*length):
        raise ValueError("Nonuniform block scale or shear would distort a circle or text")
    return length,sign,atan2(x[1],x[0])


def _transform(entry,path,budget):
    def point(p):
        for step in reversed(path):
            p = step.point(p)
        return list(p)

    kind = entry["type"]
    if kind in ("CIRCLE","ARC"):
        size,sign,angle = _conformal(path)
        angles = None
        if kind=="ARC":
            sweep = radians(entry["sweep_deg"])
            start = angle+sign*radians(entry["start_deg"])
            # DXF ARC is counterclockwise. Reflection exchanges its end points.
            if sign<0:
                start -= sweep
            angles = (start,start+sweep)
        return circular(point(entry["centre_m"]),entry["radius_m"]*size,angles)
    points = [point(p) for p in entry["points"]]
    if kind in ("POLYLINE","LWPOLYLINE"):
        bulges = list(entry["bulges"])
        if any(bulges):
            _,sign,_ = _conformal(path)
            bulges = [value*sign for value in bulges]
        return polyline(points,bulges,entry["closed"],budget)
    result = dict(points=points,bounds_m=bounds(points),elevation_m=points[0][2])
    if kind=="LINE":
        length = dist(*points)
        if length<1e-8:
            raise ValueError("Collapsed DXF line in a block")
        if points[0][2]!=points[1][2]:
            result["elevation_m"] = None
        result["length_m"] = length
    elif kind=="TEXT":
        size,sign,angle = _conformal(path)
        if sign<0:
            raise ValueError("Reflected block text is not supported")
        height = entry["height_m"]*size
        if not 1e-12<=height<=1e8:
            raise ValueError("Unsupported block text height")
        result.update(height_m=height,rotation_deg=(entry["rotation_deg"]+degrees(angle))%360,
                      justification=list(entry["justification"]))
        if "alignment_m" in entry:
            result["alignment_m"] = point(entry["alignment_m"])
    return result


class Library:
    """Parse each used block once. Never access an external reference."""
    def __init__(self,budget):
        self.budget = budget
        self.blocks = {}
        self.compiled = {}
        self.remaining = 250_000
        self.vertices = 1_000_000

    def add(self,block):
        key = block["block"].casefold()
        if key in self.blocks:
            raise ValueError("Duplicate DXF block name")
        self.blocks[key] = block

    def _instances(self,entry,block):
        rows,columns = entry["shape"]
        if rows*columns>self.remaining:
            raise ValueError("Too many expanded DXF instances")
        angle = radians(entry["rotation_deg"])
        c,s = cos(angle),sin(angle)
        for row in range(rows):
            for column in range(columns):
                self.remaining -= 1
                if self.remaining<0:
                    raise ValueError("Too many expanded DXF instances")
                suffix = f"[{row},{column}]" if rows*columns>1 else ""
                trace = dict(block=block["block"],definition_line=block["line"],line=entry["line"],
                             handle=entry["handle"],instance=entry["id"]+suffix,row=row,column=column,
                             z_explicit=entry["z_explicit"] and block["z_explicit"])
                offset = [column*entry["spacing_m"][0],row*entry["spacing_m"][1]]
                yield Placement(trace,block["base_m"],offset,entry["point_m"],entry["scale"],c,s)

    def expand(self,entry,compile_record,path=(),inherited="0"):
        layer = inherited if entry["layer"]=="0" else entry["layer"]
        if entry["type"]!="INSERT":
            self.remaining -= 1
            self.vertices -= len(entry.get("points",())) or 1
            if self.remaining<0 or self.vertices<0:
                raise ValueError("Too many expanded DXF entities or vertices")
            if not path:
                yield entry
                return
            trail = [dict(p.trace) for p in path]
            entry = dict(entry,layer=layer,source_path=trail,
                         id="/".join([p["instance"] for p in trail]+[entry["id"]]),
                         z_explicit=entry["z_explicit"] and all(p["z_explicit"] for p in trail))
            if "vertex_lines" in entry:
                entry["vertex_lines"] = list(entry["vertex_lines"])
            entry.update(_transform(entry,path,self.budget))
            yield entry
            return
        key = entry["block"].casefold()
        block = self.blocks.get(key)
        if not block:
            raise ValueError(f"Unresolved DXF block {entry['block']}")
        if len(path)>=8 or any(p.trace["block"].casefold()==key for p in path):
            raise ValueError("Recursive or excessively nested DXF block")
        if block["reason"]:
            raise ValueError(block["reason"])
        if not block["records"]:
            raise ValueError("Empty DXF block")
        if key not in self.compiled:
            try:
                self.compiled[key] = [compile_record(row) for row in block["records"]]
            except ValueError as error:
                block["reason"] = str(error)
                raise
        for placement in self._instances(entry,block):
            for child in self.compiled[key]:
                yield from self.expand(child,compile_record,(*path,placement),layer)
