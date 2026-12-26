"""Optional outward stock reservations and separate end-section review drawings."""
from fractions import Fraction
from math import atan2,ceil,degrees,dist,isclose

from ._dxf import dxf
from ._dxf_plan import read_plan_dxf
from ._exchange_geometry import solid
from ._stock_common import _csv,_microns


def reserve(size,increment):
    """Use the shortest round-trip decimal length. Only the allocation box grows."""
    def above(metres):
        value = Fraction(str(metres))*1_000_000
        count = ceil(value/increment)
        if not 1<=value<=count*increment<=100_000_000:
            raise ValueError("Plate reservation must fit within 100000 mm per axis")
        return count*increment
    dx,dy,t = size
    thickness = _microns(t*1000)
    if increment is None:
        return _microns(dx*1000),_microns(dy*1000),thickness,None
    width,height = above(dx),above(dy)
    return width,height,thickness,dict(increment_mm=increment/1000,width_mm=width/1000,
                                      height_mm=height/1000,area_m2=width*height/1e12)


def end_bevel(body,axis):
    """Identify a pair of straight end planes through the complete plate thickness."""
    if (axis not in ("x","y") or body.shape!="polygon" or len(body.profile)!=4
            or body.voids or "material_layers" in body.element):
        raise ValueError("A bevel needs a four-sided section, thickness X or Y and no holes or layers")
    through = "xy".index(axis)
    along = 1-through
    span,thickness = body.size[along],body.size[through]
    low = sorted(p[along] for p in body.profile if abs(p[through])<=1e-12)
    high = sorted(p[along] for p in body.profile if abs(p[through]-thickness)<=1e-12)
    if (len(low)!=2 or len(high)!=2 or abs(min(low[0],high[0]))>1e-12 or
            abs(max(low[1],high[1])-span)>1e-12 or min(low[1]-low[0],high[1]-high[0])<1e-6):
        raise ValueError("Both plate faces must be flat and occupy the stated section bounds")
    profile = [(low[0],0.),(low[1],0.),(high[1],thickness),(high[0],thickness)]
    if max(abs(p-q) for p,q in zip(low,high))<=1e-12:
        raise ValueError("No end bevel in the supplied profile")
    axes = [(through+1)%3,(through+2)%3,through]
    flat = solid(dict(id=body.id,type="plate",origin=[0,0,0],size=[body.size[i] for i in axes]))
    gross = flat.volume
    length = body.size[2]
    net = thickness*length*((low[1]-low[0])+(high[1]-high[0]))/2
    if not isclose(net,body.volume,rel_tol=1e-10,abs_tol=1e-15) or gross<net:
        raise ValueError("The section dimensions disagree with the finished plate volume")
    ends = [dict(end=name,low_mm=p*1000,high_mm=q*1000,offset_mm=(q-p)*1000,
                 angle_deg=degrees(atan2(q-p,thickness))) for name,p,q in zip(("start","finish"),low,high)]
    return flat,axes,dict(profile_m=profile,section_axis="xy"[along],extrusion_axis="z",extrusion_mm=length*1000,
                          ends=ends,blank_volume_m3=gross,removed_volume_m3=gross-body.volume)


def _section(piece,files):
    """A separate drawing gives one end section, with thickness on drawing Y."""
    name = "section-"+piece["component"][:16]+".dxf"
    expected = piece["bevel"]["profile_m"]
    if name in files:
        raise ValueError("Repeated end-section drawing name")
    records = [("LWPOLYLINE","SECTION_ONLY",[(x,y,0.) for x,y in expected])]
    data = dxf(["SECTION_ONLY"],1,records,unit_m=.001)
    check = read_plan_dxf(data,require_z=True)
    row, = check["entities"]
    if (check["source_length_to_m"]!=.001 or row["type"]!="LWPOLYLINE" or row["layer"]!="SECTION_ONLY"
            or row["arcs"] or not row["closed"] or row["elevation_m"]!=0. or len(row["points"])!=4):
        raise ValueError("Incorrect end-section DXF")
    error = max(dist(p,q[:2]) for p,q in zip(expected,row["points"]))
    volume = row["area_m2"]*piece["bevel"]["extrusion_mm"]/1000
    if error>1e-10 or not isclose(volume,piece["net_volume_m3"],abs_tol=1e-14,rel_tol=1e-9):
        raise ValueError("Reopened DXF end section differs from the source plate")
    files[name] = data
    return dict(file=name,sha256=check["source_sha256"],max_point_error_m=error,verified_volume_m3=volume)


def review_parts(files,items,complete):
    """Record physical dimensions and conservative stock boxes independently."""
    reserved,bevels,drawings = [],[],{}
    for part in items:
        key = part["component"]
        if "reservation" in part:
            value = part["reservation"]
            reserved.append([part["id"],key,value["increment_mm"],part["width_mm"],part["height_mm"],
                            value["width_mm"],value["height_mm"],part["thickness_mm"],"Review only"])
        if "bevel" in part:
            data = part["bevel"]
            if complete and key not in drawings:
                drawings[key] = _section(part,files)
            drawing = drawings.get(key)
            if drawing:
                data["drawing"] = drawing
            position = part.get("placement",{})
            vector = None
            if position:
                directions = ("positive X","positive Y") if position["angle_deg"]==0 else ("positive Y","negative X")
                vector = directions[part["local_axes"].index(data["section_axis"])]
                data["sheet_axis"] = vector
            for end in data["ends"]:
                bevels.append([part["id"],key,part["assembly"],data["section_axis"],part["thickness_axis"],
                               position.get("sheet"),vector,end["end"],end["low_mm"],end["high_mm"],
                               end["offset_mm"],end["angle_deg"],drawing["file"] if drawing else None,
                               "Section review only"])
    if reserved:
        files["reservations.csv"] = _csv(["id","component","increment_mm","actual_width_mm","actual_height_mm",
            "reserved_width_mm","reserved_height_mm","thickness_mm","status"],reserved)
    if bevels:
        files["bevels.csv"] = _csv(["id","component","assembly","section_axis","thickness_axis","sheet",
            "sheet_axis","end","low_mm","high_mm","offset_mm","angle_deg","section_drawing","status"],bevels)
