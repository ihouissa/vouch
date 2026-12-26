"""Exact component dimensions in the selected plate face and thickness view, in mm."""
from math import dist,isclose


def plate_view(piece):
    """Turn a long plate clockwise. U, V, W must retain a right-handed basis."""
    width,height,t = (piece[k+"_mm"] for k in ("width","height","thickness"))
    bevel = piece.get("bevel")
    turn = piece["local_axes"][1]==bevel["section_axis"] if bevel else height>width
    length,breadth = (height,width) if turn else (width,height)

    def point(pair):
        x,y = (1000*v for v in pair)
        return [y,width-x] if turn else [x,y]

    def circle(item):
        if item["type"]!="CIRCLE":
            raise ValueError("Shop review supports circular through holes only")
        return dict(centre_mm=point(item["centre_m"]),diameter_mm=item["radius_m"]*2000)

    outer = piece["outer"]
    if outer["type"]=="CIRCLE":
        outline = circle(outer)
    else:
        if not 3<=len(outer["points_m"])<=12:
            raise ValueError("Shop review supports up to 12 straight perimeter edges")
        outline = dict(points_mm=[point(p) for p in outer["points_m"]])
    if len(piece["openings"])>12:
        raise ValueError("Shop review supports up to 12 round holes on a sheet")
    holes = [dict(id=h["id"],ifc_guid=h["ifc_guid"],filling=h["filling"],**circle(h["outline"]))
             for h in piece["openings"]]
    holes.sort(key=lambda h:(h["centre_mm"][1],h["centre_mm"][0]))
    for i,h in enumerate(holes,1):
        h["number"] = f"{i:02d}"
    if bevel:
        section = [[1000*x,1000*y] for x,y in bevel["profile_m"]]
        if (not isclose(breadth,bevel["extrusion_mm"],abs_tol=1e-7) or
                not isclose(length,max(p[0] for p in section),abs_tol=1e-7)):
            raise ValueError("The bevel outline does not match the thickness projection")
    else:
        section = [[0.,0.],[length,0.],[length,t],[0.,t]]
    origin = piece["origin_m"]
    x,y,z = piece["world_axes"]
    axes = piece["local_axes"]
    if turn:
        origin = [a+b*width/1000 for a,b in zip(origin,x)]
        x,y = y,[-q for q in x]
        axes = [axes[1],"-"+axes[0],axes[2]]
    return dict(u_mm=length,v_mm=breadth,w_mm=t,origin_m=origin,axes=[x,y,z],local_uvw=axes,
                face=outline,holes=holes,edge_mm=section,ends=bevel["ends"] if bevel else [])


def world_point(view,u,v,w=0.):
    return [start+(a*u+b*v+c*w)/1000 for start,a,b,c in zip(view["origin_m"],*view["axes"])]


def check_view(piece,view):
    """Check source-local hole centres independently of the sheet projection."""
    rows = {h["id"]:h for h in piece["openings"]}
    for h in view["holes"]:
        pair = rows[h["id"]]["outline"]["centre_m"]
        xyz = [p+a*pair[0]+b*pair[1] for p,a,b in zip(piece["origin_m"],*piece["world_axes"][:2])]
        if dist(xyz,world_point(view,*h["centre_mm"]))>1e-8:
            raise ValueError("A hole centre moved in the plate projection")
