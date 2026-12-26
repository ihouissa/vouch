"""Signed member diagram sheets with piecewise envelopes and explicit load jumps."""
from __future__ import annotations

import json
import math

from .analysis import AnalysisError
from ._analysis_actions import _polynomial, _station
from ._analysis_loads import fingerprint
from ._analysis_views import _display_text, _Sheet


_NAMES = dict(axial_N="N   /   Axial force", force_y_N="Vy   /   Shear", force_z_N="Vz   /   Shear",
              torsion_Nm="T   /   Torsion", moment_y_Nm="My   /   Moment",moment_z_Nm="Mz   /   Moment")


def _measure(v, scale):
    return "0" if abs(v)<max(1e-10, 1e-12*scale) else f"{v/1000:.5g}"


def _plot(sheet,member,component,left,top,width,height):
    from .drawings import INK, PAPER, FILL, DIM, LINE

    line, text = sheet.line, sheet.text
    data = member["diagrams"][component]
    spans = {p["segment"]:p for p in member["spans"]}
    length = member["length_m"]
    high,low = data["maximum"],data["minimum"]
    vmax,vmin = max(high["value"],0.), min(low["value"],0.)
    scale = vmax-vmin
    field = "kN" if data["unit"]=="N" else "kNm"
    x0,x1 = left+24,left+width-4
    y0,y1 = top+18,top+height-24

    def x(pos):
        return x0+(x1-x0)*(pos/length)

    def y(value):
        if scale < 1e-10:
            return (y0+y1)/2
        return y1-(value-vmin)/scale*(y1-y0)

    def label(row,name):
        return (name+"   "+_measure(row["value"],scale)+f"   at {row['x_m']:.5g} m   /   "
                +_display_text(row["case"],16))

    text(left,top+9,_NAMES[component],5.1,bold=True)
    text(left+width,top+9,field,4.7,anchor="end",colour=DIM)
    for i in range(5):
        pos = i*length/4
        line([(x(pos),y0-1),(x(pos),y1+1)],FILL,LINE["grid"])
        text(x(pos),y1+7,f"{pos:.5g}",3.6,anchor="middle",colour=DIM)
    for span in member["spans"][1:]:
        sx = x(span["start_m"])
        line([(sx,y0-1),(sx,y1+1)],DIM,LINE["grid"],dashed=True)
    line([(x0,y0),(x0,y1)],DIM,LINE["grid"])
    line([(x0,y(0)),(x1,y(0))],DIM,LINE["edge"])
    ticks = [0.]
    for level in (vmin,vmax):
        if abs(y(level)-y(0.))>=5.:
            ticks.append(level)
    for level in ticks:
        line([(x0-1.3,y(level)),(x0,y(level))],DIM,LINE["edge"])
        text(x0-2.3,y(level)+1.2,f"{level/1000:.4g}",3.4,anchor="end",colour=DIM)
    previous = {}
    switches = []
    for interval in data["envelope"]:
        span = spans[interval["segment"]]
        t0,t1 = interval["t0"],interval["t1"]
        curves = {}
        steps = max(2,math.ceil((interval["end_m"]-interval["start_m"])/length*100))
        ts = [t0+(t1-t0)*i/steps for i in range(steps)]+[t1]
        for bound in ("minimum","maximum"):
            key = interval[bound+"_case"]
            coefficients = span["coefficients"][key][component]
            curves[bound] = [(x(_station(span,t)),y(_polynomial(coefficients,t))) for t in ts]
        p,q = curves["minimum"],curves["maximum"]
        single = interval["minimum_case"]==interval["maximum_case"]
        if single:
            line(p+[(p[-1][0],y(0)),(p[0][0],y(0))],FILL,LINE["grid"],fill=FILL)
        else:
            line(p+list(reversed(q)),FILL,LINE["grid"],fill=FILL)
        for bound,colour in (("minimum",DIM),("maximum",INK)):
            case = interval[bound+"_case"]
            curve = curves[bound]
            if bound in previous:
                old, prior_case = previous[bound]
                if abs(old[1]-curve[0][1]) > .01:
                    line([old,curve[0]],colour,LINE["edge"],dashed=True)
                elif case!=prior_case:
                    switches.append(curve[0])
            previous[bound] = curve[-1],case
            if bound=="minimum" and single:
                continue
            line(curve, colour, LINE["cut"], close=False,
                 **{"data-field":component,"data-bound":bound,
                    "data-case":json.dumps(case,ensure_ascii=True)[1:-1]})
    for pos in switches:
        sheet.circle(*pos, .9, DIM, LINE["edge"], PAPER)
    for row,fill in ((low,PAPER),(high,INK)):
        sheet.circle(x(row["x_m"]),y(row["value"]),1.4,INK,LINE["edge"],fill)
    text(left,top+height-6,label(low,"Min"),3.95,colour=DIM)
    text(left+width,top+height-6,label(high,"Max"),3.95,anchor="end",bold=True)


def action_sheet(request, report, member=None, canvas=None):
    from .drawings import INK, PAPER, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale signed member diagram")
    data = report["result"]
    records = data["members"]
    if member is None:
        member = max(sorted(records),key=lambda k:len(records[k]["components"]))
    if not isinstance(member,str) or member not in records:
        raise AnalysisError("Select a member included in the signed diagram study")
    record = records[member]
    sheet = _Sheet(report, "Member action envelopes. Independent review required.", canvas)
    line,text = sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,59,348,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Member actions",8,bold=True)
    text(576,27,_display_text(member,42),6,anchor="end")
    text(18,52,"Start   "+_display_text(record["start"],19)+"     /     End   "+_display_text(record["end"],19))
    text(296,52,f"Length   {record['length_m']:.7g} m",anchor="middle",bold=True)
    count, pieces = len(data["selected_cases"]), record["segment_count"]
    text(576,52,f"{count} selected combination{'s' if count!=1 else ''}   /   {pieces} piece{'s' if pieces!=1 else ''}",
         anchor="end",colour=DIM)
    keys = record["components"]
    if len(keys)==1:
        _plot(sheet,record,keys[0],23,65,547,132)
        line([(10,198),(584,198)],DIM,LINE["edge"])
        text(18,212,"Selected axial sections   /   first eight rows",5.1,bold=True)
        for x, name in ((21,"Position (m)"),(103,"Side"),(170,"Min (kN)"),(258,"Combination"),
                        (380,"Max (kN)"),(463,"Combination")):
            text(x,225,name,colour=DIM)
        for i,row in enumerate(record["sections"][:8]):
            cases = row["cases"]
            values = {k: v["axial_N"] for k,v in cases.items()}
            lo,hi = min(values,key=values.get),max(values,key=values.get)
            for x, value in ((21,f"{row['x_m']:.7g}"),(103,row["side"]),(170,f"{values[lo]/1000:.6g}"),
                             (258,_display_text(lo,22)),(380,f"{values[hi]/1000:.6g}"),
                             (463,_display_text(hi,22))):
                text(x,238+13*i,value,4.1)
    else:
        cols = len(keys)//3
        if cols==2:
            line([(297,59),(297,348)],DIM,LINE["edge"])
        for i in (1,2):
            line([(10,59+96*i),(584,59+96*i)],DIM,LINE["grid"])
        for i,key in enumerate(keys):
            _plot(sheet,record,key,21+287*(i//3),61+96*(i%3),574/cols-22,92)
    text(18,360,"The horizontal axis gives metres from the start. Dashed guides mark load boundaries.",4.15)
    text(18,371,"Open and filled points mark the minimum and maximum. Small rings indicate a change of case.",4.15)
    text(18,381,"Input SHA-256    "+report["input_sha256"],3.7,colour=DIM)
    text(575,360,"Signed local cuts   /   positive x face",4.15,anchor="end",bold=True)
    text(575,371,"Components may have different governing cases.",4.15,anchor="end")
    text(575,381,"Revision    "+_display_text(report["revision"],28),3.7,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    ACT-01",anchor="end")
    return sheet.finish()
