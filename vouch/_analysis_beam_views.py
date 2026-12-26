"""Member displacement diagrams from the selected signed or vector response."""
from __future__ import annotations

import math

from .analysis import AnalysisError,np
from ._analysis_deflection import _value
from ._analysis_loads import fingerprint
from ._analysis_views import Mesh, _display_text, _pair_plot, _Sheet


def _selected(data,selector):
    if selector is None:
        row = data["peaks"]["peak_m"]
        selector = row["check"]+"/"+row["response"]
    if not isinstance(selector,str) or "/" not in selector:
        raise AnalysisError("Select a deflection check and response")
    label,name = selector.split("/",1)
    check = data["checks"].get(label)
    if check is None or name not in check["responses"]:
        raise AnalysisError("Unknown beam check or response")
    return selector,check,check["responses"][name]


def _samples(check,result):
    axis = np.array(check["axis"])
    direction = check["direction"]
    def size(vector):
        if direction=="transverse":
            return math.hypot(*(vector-(vector @ axis)*axis))
        if direction=="resultant":
            return math.hypot(*vector)
        return float(vector @ direction)/math.hypot(*direction)
    # An envelope location is always included, independent of view density.
    count = max(1,math.ceil(28/len(result["pieces"])))
    for i,piece in enumerate(result["pieces"]):
        start,length = piece["start_m"],piece["length_m"]
        cuts = {k/count for k in range(0 if i==0 else 1,count+1)}
        for point in result["extremes"].values():
            t = (point["x_m"]-start)/length
            if 1e-10<t<1.-1e-10:
                cuts.add(t)
        a,b,r = (np.array(piece[k+"_coefficients_m"]) for k in ("movement","baseline","relative"))
        for t in sorted(cuts):
            delta,baseline,relative = _value(a,t),_value(b,t),_value(r,t)
            yield dict(x=start+length*t,member=piece["member"],segment=piece["segment"],
                       delta=size(delta),baseline=size(baseline),original=size(delta+baseline),
                       selected=size(relative),relative=relative.tolist())


def deflection_mesh(data,selection):
    name,check,result = _selected(data,selection)
    dimension = len(check["axis"])
    mesh = Mesh(3,"selected_movement_m","Governing selected movement per interval","m",
                selection=name,spatial=dimension==3)
    origin,axis = np.array(check["start_m"]),np.array(check["axis"])
    for key in ("original","baseline","delta"):
        mesh.extra[key+"_movement_m"] = []
    previous = None
    for i,row in enumerate(_samples(check,result)):
        pad = [0.]*(3-dimension)
        point = origin+row["x"]*axis
        mesh.point([row["member"],row["x"]],point.tolist()+pad,row["relative"]+pad)
        if previous is not None:
            high = max((previous,row),key=lambda x:abs(x["selected"]))
            mesh.element([row["member"],row["segment"]],[i-1,i],high["selected"])
            for key in ("original","baseline","delta"):
                mesh.extra[key+"_movement_m"].append(high[key])
        previous = row
    return mesh


def deflection_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,PAPER,DIM,LINE

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale displacement study")
    name,check,result = _selected(report["result"],selection)
    peak = result["absolute_peak"]
    samples = list(_samples(check,result))
    def series(key):
        return [(p["x"],p[key]*1000) for p in samples]
    sheet = _Sheet(report,"Beam displacement and reference movement. Independent review required.",canvas)
    text,line = sheet.text,sheet.line
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Beam displacement",8,bold=True)
    text(576,27,_display_text(name,54),6,anchor="end")
    text(18,54,"Source states",5.6,bold=True)
    text(288,54,"Span    "+f"{check['length_m']:.6g} m",4.2,anchor="end",colour=DIM)
    text(305,54,"Measured response",5.6,bold=True)
    reference = check["reference"].replace("_"," ")
    text(576,54,"Reference    "+reference,4.2,anchor="end",colour=DIM)
    labels = (_display_text(result["case"],24),_display_text(result["minus"] or "Zero baseline",24))
    vertical = "Movement (mm)" if isinstance(check["direction"],list) else "Magnitude (mm)"
    _pair_plot(sheet,10,"Distance along path (m)",vertical,series("original"),series("baseline"),labels)
    _pair_plot(sheet,297,"Distance along path (m)",vertical,series("selected"),series("delta"),
               ("Selected","Before reference"))
    note = "Subtract state vectors before the magnitude."
    if isinstance(check["direction"],list):
        note = "Positive direction    ["+", ".join(f"{x:.4g}" for x in check["direction"])+"]"
    else:
        note = check["direction"].capitalize()+"    /    "+note
    text(18,340,note,4.1,colour=DIM)
    text(305,340,f"Peak    {1000*peak['value_m']:.6g} mm at {peak['x_m']:.6g} m",4.3,bold=True)
    ratio = result["criterion_ratio"]
    label = "No movement limit" if ratio is None else f"Trial ratio    {ratio:.5g}"
    text(576,340,label,4.3,anchor="end",bold=ratio is not None and ratio>1.)
    text(18,366,"Source    "+_display_text(report["source"],60))
    text(576,366,"Peak member    "+_display_text(peak["member"],48),anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],28),3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    DISP-01",anchor="end")
    return sheet.finish()
