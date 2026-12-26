"""Editable horizontal and vertical design segments. Project metres and radians."""
from bisect import bisect_left
from copy import deepcopy
from math import atan2,cos,dist,fsum,isclose,pi,sin

from ._bim import _fields,_label
from ._exchange_geometry import IDENTITY,number,transform,vector

_TOL = 1e-7
_NAMES = ("name","description","ifc_guid")
_H = ("point_m","direction_rad","radius_m","length_m")
_V = ("station_m","height_m","start_grade","end_grade","length_m")


def _angle(a):
    return atan2(sin(a),cos(a))


def _run(row,s):
    a,r = row["direction_rad"],row["radius_m"]
    turn = s/r if r else 0.
    chord = 2*r*sin(turn/2) if r else s
    x,y = row["point_m"]
    return [x+chord*cos(a+turn/2),y+chord*sin(a+turn/2)],_angle(a+turn)


def _rise(row,s):
    g = row["start_grade"]
    change = ((row["end_grade"]-g)*s/row["length_m"]) if row["length_m"] else 0.
    return row["height_m"]+s*(g+change/2),g+change


def _layout(data,horizontal):
    _fields(data,(*_NAMES,"segments"),"alignment layout")
    rows = data.get("segments")
    if not isinstance(rows,list) or not 2<=len(rows)<=4097:
        raise ValueError("Expected ordered alignment segments and one zero-length end segment")
    if "name" in data:
        _label(data["name"],"layout name")
    if "description" in data and not isinstance(data["description"],str):
        raise ValueError("Invalid layout description")
    result = deepcopy(data)
    station = 0.
    end,heading = None,None
    for i,row in enumerate(result["segments"]):
        fields = _H if horizontal else _V
        _fields(row,(*_NAMES,"start_tag","end_tag",*fields),"alignment segment")
        for k in ("start_tag","end_tag","name"):
            if k in row:
                _label(row[k],"alignment segment "+k)
        if "description" in row and not isinstance(row["description"],str):
            raise ValueError("Invalid segment description")
        for k in fields:
            if k!="point_m":
                row[k] = number(row.get(k))
        last = i==len(rows)-1
        length = row["length_m"]
        if (last and length!=0.) or (not last and not 1e-6<=length<=1e7):
            raise ValueError("Only the terminal alignment segment must have zero length")
        if horizontal:
            p = list(vector(row.get("point_m"),2))
            r = row["radius_m"]
            if (max(map(abs,p))>1e8 or abs(row["direction_rad"])>1e6 or abs(r)>1e8
                    or (r and (abs(r)<1e-6 or abs(length/r)>=2*pi)) or (last and r)):
                raise ValueError("Unsupported alignment coordinates, direction or radius")
            row.update(point_m=p,direction_rad=_angle(row["direction_rad"]))
            if end is not None and dist(p,end)>_TOL:
                raise ValueError("Horizontal alignment has a gap or a moved endpoint")
            if last and abs(_angle(row["direction_rad"]-heading))>1e-8:
                raise ValueError("Terminal horizontal direction disagrees with the preceding tangent")
            end,heading = _run(row,length)
        else:
            z = row["height_m"]
            g,h = row["start_grade"],row["end_grade"]
            if abs(z)>1e8 or max(abs(g),abs(h))>1e4 or (last and g!=h):
                raise ValueError("Invalid vertical alignment level or grade")
            if abs(row["station_m"]-station)>_TOL or (end is not None and abs(end-z)>_TOL):
                raise ValueError("Vertical alignment station or elevation does not close")
            if last and abs(g-heading)>1e-9:
                raise ValueError("Terminal vertical gradient disagrees with the preceding grade")
            if g!=h and abs(length/(h-g))>1e14:
                raise ValueError("Vertical curve is too flat to resolve. Supply a constant grade.")
            end,heading = _rise(row,length)
        station += length
    return result,fsum(s["length_m"] for s in result["segments"])


def alignments(model,parts=None):
    if not isinstance(model,dict):
        raise ValueError("Expected a route model")
    records = model.get("alignments",[])
    if not isinstance(records,list) or len(records)>256:
        raise ValueError("Expected up to 256 alignments")
    if not records:
        return {}
    if parts is None:
        from ._ifc_facilities import facilities
        parts = facilities(model)
    ids = set(parts)|{e["id"] for e in model.get("elements",[])}
    ids.update(e["id"] for e in model.get("axis_members",[]))
    ids.update(o["id"] for e in model.get("elements",[]) for o in e.get("openings",[]))
    checked = {}
    for item in records:
        _fields(item,("id","source","facility","horizontal","vertical","ifc_guid","ifc_source","geometry"),"alignment")
        key = _label(item.get("id"),"alignment ID")
        if key in ids or key in checked:
            raise ValueError("Duplicate alignment or product identity")
        if "source" in item and (not isinstance(item["source"],str) or not item["source"].strip()):
            raise ValueError("Expected alignment source text")
        if type(item.get("geometry",False)) is not bool:
            raise ValueError("Use true or false for route curve geometry")
        if "facility" in item and (
            not isinstance(item["facility"],str) or item["facility"] not in parts
            or parts[item["facility"]]["kind"] not in ("road","bridge")
        ):
            raise ValueError("An alignment can reference one road or bridge")
        horizontal,length = _layout(item.get("horizontal"),True)
        row = dict(item,horizontal=horizontal)
        if not row.get("geometry"):
            row.pop("geometry",None)
        if "vertical" in item:
            vertical,distance = _layout(item["vertical"],False)
            if not isclose(length,distance,abs_tol=_TOL,rel_tol=1e-12):
                raise ValueError("Horizontal and vertical alignment lengths differ")
            row["vertical"] = vertical
        checked[key] = row
    if "map_conversion" in model:
        from ._ifc_grid import _Grid
        check_grid_extent(checked,_Grid.read(model["map_conversion"]))
    return checked


class Alignment:
    """Validate once, then query the analytic centreline without a station mesh."""
    def __init__(self,model,alignment_id):
        records = alignments(model)
        if not isinstance(alignment_id,str) or alignment_id not in records:
            raise ValueError("Unknown route alignment")
        axis = records[alignment_id]
        self.horizontal = axis["horizontal"]["segments"]
        self.vertical = axis.get("vertical",{}).get("segments")
        self.starts = [0.]
        for row in self.horizontal[:-1]:
            self.starts.append(self.starts[-1]+row["length_m"])
        self.length = self.starts[-1]
        if self.vertical:
            self.vertical_starts = [v["station_m"] for v in self.vertical]

    def at(self,station_m,*,side="ahead",offset_m=0.):
        distance,offset = number(station_m),number(offset_m)
        if distance<0 or distance>self.length+1e-9 or side not in ("ahead","back"):
            raise ValueError("Select a station within the alignment and an ahead or back tangent")
        if abs(offset)>1e8:
            raise ValueError("Requested offset exceeds the supported coordinate range")
        s = min(self.length,distance)
        def locate(starts):
            i = bisect_left(starts,s)
            for k in (i,i-1):
                if 0<=k<len(starts) and abs(starts[k]-s)<1e-10:
                    return k if side=="ahead" else max(0,k-1)
            return max(0,i-1)
        h = locate(self.starts)
        segment = self.horizontal[h]
        (x,y),direction = _run(segment,s-self.starts[h])
        # The last zero-length segment continues the preceding tangent.
        radius = self.horizontal[min(h,len(self.horizontal)-2)]["radius_m"]
        if radius and offset/radius>=1:
            raise ValueError("Requested offset reaches or crosses the arc centre")
        xyz = [x-offset*sin(direction),y+offset*cos(direction)]
        result = dict(station_m=s,point_m=xyz,direction_rad=direction,horizontal_segment=h,offset_m=offset)
        if self.vertical:
            i = locate(self.vertical_starts)
            z,g = _rise(self.vertical[i],s-self.vertical_starts[i])
            xyz.append(z)
            result.update(grade=g,vertical_segment=i)
        return result


def alignment_point(model,alignment_id,station_m,*,side="ahead",offset_m=0.,grid=False):
    """Positive offset is left. Elevations are centreline levels, without pavement crossfall."""
    if not isinstance(model,dict) or model.get("issues"):
        raise ValueError("Resolve incomplete model issues before station queries")
    result = Alignment(model,alignment_id).at(station_m,side=side,offset_m=offset_m)
    if grid:
        from ._ifc_grid import map_point
        pt = result["point_m"]
        mapping = model.get("map_conversion")
        result["grid_m"] = map_point(mapping,(*pt,0.)[:3])[:len(pt)]
        result["crs"] = mapping["crs"]
        if len(pt)==3:
            result["vertical_datum"] = mapping["vertical_datum"]
    return result


def check_grid_extent(routes,grid):
    """Check horizontal endpoints and all interior projected arc extrema."""
    azimuth = atan2(grid.axis[1],grid.axis[0])
    for item in routes.values():
        for row in item["horizontal"]["segments"]:
            grid.to_grid((*row["point_m"],0.))
            r = row["radius_m"]
            if not r:
                continue
            heading = row["direction_rad"]+azimuth
            sign = 1 if r>0 else -1
            for k in range(4):
                length = (sign*(k*pi/2-heading)%(2*pi))*abs(r)
                if 0<length<row["length_m"]:
                    grid.to_grid((*_run(row,length)[0],0.))


def from_study(key,facility,source,points,*,horizontal=None,vertical=None):
    """Use exact tangent, arc and parabola limits if present. Otherwise keep line vertices."""
    h,v = [],[]
    if horizontal is None:
        station = 0.
        for a,b in zip(points,points[1:]):
            length = dist(a[:2],b[:2])
            g = (b[2]-a[2])/length
            h.append(dict(point_m=a[:2],direction_rad=atan2(b[1]-a[1],b[0]-a[0]),radius_m=0.,length_m=length))
            v.append(dict(station_m=station,height_m=a[2],start_grade=g,end_grade=g,length_m=length))
            station += length
    else:
        for row in horizontal:
            a,b = row["start_xy"],row["end_xy"]
            length = row["end_m"]-row["start_m"]
            r = (row["radius_m"]*(1 if row["turn"]=="left" else -1) if row["kind"]=="arc" else 0.)
            heading = atan2(b[1]-a[1],b[0]-a[0])-(length/(2*r) if r else 0.)
            h.append(dict(point_m=a,direction_rad=_angle(heading),radius_m=r,length_m=length))
        for row in vertical:
            v.append(dict(station_m=row["start_m"],height_m=row["start_level_m"],
                          start_grade=row["start_grade"],end_grade=row["end_grade"],
                          length_m=row["end_m"]-row["start_m"]))
        station = vertical[-1]["end_m"]
    _,heading = _run(h[-1],h[-1]["length_m"])
    h.append(dict(point_m=points[-1][:2],direction_rad=heading,radius_m=0.,length_m=0.))
    grade = v[-1]["end_grade"]
    v.append(dict(station_m=station,height_m=points[-1][2],start_grade=grade,end_grade=grade,length_m=0.))
    return dict(id=key,source=source,facility=facility,geometry=True,horizontal=dict(name="Horizontal",segments=h),
                vertical=dict(name="Vertical",segments=v))


def merge_alignments(result,model,name,origin,axes,unique):
    records = alignments(model)
    if records and dist(axes[2],IDENTITY[2])>1e-9:
        raise ValueError("Keep the vertical axis of route alignments during federation")
    for key,item in records.items():
        entry = deepcopy(item)
        entry["id"] = name+"::"+key
        if "facility" in item:
            entry["facility"] = name+"::"+item["facility"]
        unique(entry)
        for kind in ("horizontal","vertical"):
            if kind not in entry:
                continue
            layout = entry[kind]
            unique(layout)
            for row in layout["segments"]:
                unique(row)
                if kind=="horizontal":
                    row["point_m"] = list(transform(origin,axes,(*row["point_m"],0.))[:2])
                    row["direction_rad"] = _angle(row["direction_rad"]+atan2(axes[0][1],axes[0][0]))
                else:
                    row["height_m"] += origin[2]
        result.setdefault("alignments",[]).append(entry)


def compare_alignments(before,after,tolerance):
    """Keep changes to native identities when both files supply them."""
    old,new = alignments(before),alignments(after)
    def compare(a,b):
        if "ifc_guid" not in a or "ifc_guid" not in b:
            a.pop("ifc_guid",None)
            b.pop("ifc_guid",None)
        for k in a.keys() & b.keys():
            if k=="point_m" and dist(a[k],b[k])<=tolerance:
                b[k]=a[k]
            if k in ("height_m","station_m","length_m","radius_m") and abs(a[k]-b[k])<=tolerance:
                b[k]=a[k]
            if k=="direction_rad" and abs(_angle(a[k]-b[k]))<=1e-9:
                b[k]=a[k]
            if k in ("start_grade","end_grade") and abs(a[k]-b[k])<=1e-10:
                b[k]=a[k]
            if k in ("horizontal","vertical"):
                compare(a[k],b[k])
            if k=="segments":
                for u,v in zip(a[k],b[k]):
                    compare(u,v)
    for state in (old,new):
        for entry in state.values():
            entry.pop("ifc_source",None)
    for key in old.keys() & new.keys():
        compare(old[key],new[key])
    return old,new
