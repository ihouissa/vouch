"""Review the original mass inventory, independent of pressure-induced subdivisions."""
from __future__ import annotations

from collections import defaultdict
import json
import math

from .analysis import AnalysisError
from ._analysis_loads import fingerprint
from ._analysis_views import Mesh, _display_text, _interpolate, _project, _Sheet


def _change(data, selection):
    if selection is None:
        return max(sorted(data["changes"]), key=lambda k: abs(data["changes"][k]["factor"]))
    if not isinstance(selection, str) or selection not in data["changes"]:
        raise AnalysisError("Select a member weight combination")
    return selection


def weight_mesh(data, selection):
    """Store the change at the original nodes and the unfactored mass on each member."""
    case = _change(data, selection)
    row = data["changes"][case]
    basis = data["basis"]
    mesh = Mesh(3, "mass_kg_m", "Member mass per length", "kg/m", spatial=True, selection=case)
    mesh.extra = dict(member_mass_kg=[], unfactored_weight_N=[], factored_weight_N=[])
    index = {}
    for uid, p in basis["nodes_m"].items():
        index[uid] = len(index)
        mesh.point(uid, p, row["displacements"][uid][:3])
    for uid, item in sorted(basis["members"].items()):
        mesh.element(uid, [index[item["start"]], index[item["end"]]], item["mass_kg_m"])
        mesh.extra["member_mass_kg"].append(item["mass_kg"])
        mesh.extra["unfactored_weight_N"].append(item["weight_N"])
        mesh.extra["factored_weight_N"].append(item["weight_N"]*row["factor"])
    return mesh


def weight_sheet(request, report, selection=None, canvas=None):
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if fingerprint(request) != report["input_sha256"]:
        raise AnalysisError("Stale member weight view")
    data = report["result"]
    if report["operation"] == "warehouse_space":
        key = selection
        basis = data["actions"][key]["member_weight"]
        changes = {case:dict(factor=row["factors"][key]) for case,row in data["combinations"].items()}
        case = None
    else:
        key = data["case_id"]
        basis, changes = data["basis"], data["changes"]
        case = _change(data, selection)
    sheet = _Sheet(report, "Spatial mass and load transfer. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10,10), (584,10), (584,410), (10,410)], INK, LINE["edge"], fill=PAPER)
    for y in (39,352,385):
        line([(10,y), (584,y)], DIM, LINE["edge"])
    line([(382,39), (382,352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Member weight", 8, bold=True)
    text(576, 27, "Case   " + _display_text(key, 32), 6, anchor="end")
    text(18, 55, "Mass per length   /   kg per m", 5.4, bold=True)
    text(372, 55, "Isometric   /   global Z up", anchor="end")
    nodes = basis["nodes_m"]
    cloud = list(nodes.values())+[basis["centroid_m"]]
    points = _project(cloud, True)
    def scales(xy):
        return [(min(axis), max(axis)) for axis in zip(*xy)]
    box = scales(points)
    if max(b-a for a,b in box) < 1e-7*max(b-a for a,b in scales(cloud)):
        points = _project(cloud,"alternate")
        box = scales(points)
    ((x0,x1),(y0,y1)) = box
    factor = min(318/max(x1-x0,1e-14), 182/max(y1-y0,1e-14))
    xy = [(195+(x-(x0+x1)/2)*factor, 165+(y-(y0+y1)/2)*factor) for x,y in points]
    locations = dict(zip(nodes,xy[:-1],strict=True))
    masses = [r["mass_kg_m"] for r in basis["members"].values()]
    low, high = min(masses), max(masses)
    groups = defaultdict(list)
    for uid, row in sorted(basis["members"].items()):
        points = [locations[row["start"]], locations[row["end"]]]
        shade = (row["mass_kg_m"]-low)/(high-low) if high>low else .7
        groups[row["group"]].append(row["mass_kg"])
        line(points, _interpolate(FILL, INK, shade), LINE["cut"]*2, dashed=row["kind"]=="truss",
             **{"data-member":json.dumps(uid,ensure_ascii=True)[1:-1], "data-mass-kg":str(row["mass_kg"])})
    x,y = xy[-1]
    sheet.circle(x, y, 4., INK, LINE["cut"], PAPER)
    for along, across in ((6.,0.),(0.,6.)):
        line([(x-along,y-across),(x+along,y+across)], INK, LINE["cut"])
    line([(x,y+6),(x,y+17)], INK, LINE["cut"])
    line([(x-2.2,y+13),(x,y+17),(x+2.2,y+13)], INK, LINE["cut"], close=False)
    if high>low:
        for k in range(100):
            pos = 30+3.31*k
            line([(pos,286),(pos+3.31,286)],_interpolate(FILL,INK,k/99),3.4)
        text(30,299,f"{low:.6g} kg/m",colour=DIM)
        text(361,299,f"{high:.6g} kg/m",anchor="end")
    else:
        text(30,298,f"All members   {low:.6g} kg/m")
    text(18,317,"The cross marks the centre of mass. The arrow shows the gravity direction.")
    text(18,330,"Dashed lines indicate axial links. Each end receives half of the link weight.")
    text(18,342,"Only the selected primary members and links contribute to this inventory.")
    text(392,55,"Unfactored member inventory",5.4,bold=True)
    summary = [("Members", str(len(masses))), ("Gravity (m/s^2)", f"{basis['gravity_m_s2']:.8g}"),
               ("Mass (kg)", f"{basis['total_mass_kg']:.9g}"),
               ("Weight (kN)", f"{basis['total_weight_N']/1000:.9g}")]
    for i, (label, value) in enumerate(summary):
        y = 71+12*i
        text(392,y,label,colour=DIM)
        text(575,y,value,anchor="end",bold=True)
        line([(392,y+3),(575,y+3)], DIM, LINE["grid"])
    text(392,125,"Centre of mass   /   global XYZ (m)",bold=True)
    text(392,137,"     ".join(f"{a:.7g}" for a in basis["centroid_m"]))
    text(392,154,"Mass group",bold=True)
    text(575,154,"Mass (kg)",anchor="end",bold=True)
    records = sorted((k, math.fsum(v)) for k,v in groups.items())
    if len(records)>6:
        records = records[:5]+[("All other groups",math.fsum(m for _,m in records[5:]))]
    for i,(name,mass) in enumerate(records):
        text(392,167+i*11,_display_text(name,24))
        text(575,167+i*11,f"{mass:.8g}",anchor="end")
    text(392,239,"Combination factors and load change",5.1,bold=True)
    if case is not None:
        row = changes[case]
        peak = row["maximum_nodal_vertical_change"]
        text(392,253,_display_text(case,24)+"   /   factor "+f"{row['factor']:.6g}")
        text(392,267,"Vertical reaction change (kN)",colour=DIM)
        text(575,267,f"{row['vertical_reaction_change_N']/1000:.8g}",anchor="end",bold=True)
        text(392,281,"Peak nodal change (mm)",colour=DIM)
        text(575,281,f"{peak['signed_m']*1000:.8g}",anchor="end",bold=True)
        text(392,295,"At   "+_display_text(peak["node"],34))
        text(392,310,"Signed vertical changes from the original study.",4.,colour=DIM)
    else:
        for i, (name,row) in enumerate(sorted(changes.items())):
            left = 392+(i//8)*94
            text(left,250+9*(i%8),_display_text(name,13),3.8)
            text(left+85,250+9*(i%8),f"{row['factor']:.6g}",3.8,anchor="end")
    text(392,332,"Check mass omissions and duplicate dead loads.",4.1,bold=True)
    text(18,366,"Source    " + _display_text(basis["source"],68))
    text(576,366,"Revision    " + _display_text(report["revision"],28),anchor="end")
    text(18,377,"Input SHA-256    " + report["input_sha256"],3.8,colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    MASS-01",anchor="end")
    return sheet.finish()
