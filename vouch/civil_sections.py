"""Exact straight sections through ground and grade facets in SI metres."""
from __future__ import annotations

import csv
from io import StringIO
from math import dist, fsum

from ._dxf import dxf
from .civil_geometry import (EPS, bounds, count, label, line_interval, mapping, require, xy)

PAPERS = {"A1":(841,594),"A2":(594,420),"A3":(420,297)}


def _segment(x0,x1,g0,g1,d0,d1,face,zone):
    return dict(start_m=x0,end_m=x1,ground_m=[g0,g1],
                proposed_m=None if d0 is None else [d0,d1],ground_face=face,zone=zone)


def _cut_piece(x0,x1,g0,g1,d0,d1,face,zone):
    """Include the exact chainage of every cut to fill transition."""
    if d0 is not None and (g0-d0)*(g1-d1)<0 and min(abs(g0-d0),abs(g1-d1))>1e-10:
        t = (g0-d0)/(g0-d0-g1+d1)
        x,z = x0+t*(x1-x0),g0+t*(g1-g0)
        return [_segment(x0,x,g0,z,d0,z,face,zone),_segment(x,x1,z,g1,z,d1,face,zone)]
    return [_segment(x0,x1,g0,g1,d0,d1,face,zone)]


def _events(terrain,start,end,design):
    # All intervals opening or closing along the line. End events precede
    # starts at coincident breakpoints. Triangles can share the line itself.
    events = [(0.,0,0,0),(1.,0,0,0)]
    box = bounds([start,end])
    candidates = set(terrain.index.candidates(box))
    for i in candidates:
        interval = line_interval(terrain.polygons[i],start,end)
        if interval:
            events.extend([(interval[0],1,0,i),(interval[1],-1,0,i)])
    if design:
        for i,patch in enumerate(design.patches):
            if patch.face in candidates:
                interval = line_interval(patch.polygon,start,end)
                if interval:
                    events.extend([(interval[0],1,1,i),(interval[1],-1,1,i)])
    return sorted(events)


def segments(terrain,start,end,design=None):
    """Linear runs between ground and design breaks, with true plan distance."""
    length = dist(start,end)
    require(length>EPS,"Section endpoints coincide")
    events = _events(terrain,start,end,design)
    ground,grades = set(),set()
    pieces = []
    def position(t):
        return start[0]+t*(end[0]-start[0]),start[1]+t*(end[1]-start[1])
    for event,next_event in zip(events,events[1:]):
        t0,side,kind,index = event
        t1 = next_event[0]
        if side:
            active = grades if kind else ground
            (active.add if side==1 else active.discard)(index)
        if (t1-t0)*length<=EPS:
            continue
        require(ground,"Section crosses an unsurveyed gap")
        face = min(ground)
        a,b = position(t0),position(t1)
        g0,g1 = terrain.planes[face](a),terrain.planes[face](b)
        zone = d0 = d1 = None
        if grades:
            patch = design.patches[min(grades)]
            d0,d1,zone = patch.design(a),patch.design(b),patch.zone
            for idx in grades:
                other = design.patches[idx].design
                require(abs(other(a)-d0)<1e-7 and abs(other(b)-d1)<1e-7,
                        "Conflicting grades along the section line")
        pieces.extend(_cut_piece(t0*length,t1*length,g0,g1,d0,d1,face,zone))
    require(pieces and abs(fsum(s["end_m"]-s["start_m"] for s in pieces)-length)<1e-6,
            "Section length reconciliation failed")
    require(not design or any(s["proposed_m"] for s in pieces),"Section misses its design")
    return pieces


def section(spec,terrain,designs):
    mapping(spec,"section","id start_xy end_xy design paper scale detail_vertical_scale")
    require(terrain is not None,"A valid survey is required")
    key = label(spec.get("id"),"section id",100)
    start,end = (xy(spec.get(k),k) for k in ("start_xy","end_xy"))
    terrain.frame.check([start,end])
    length = dist(start,end)
    require(length>EPS,"Section endpoints coincide")
    paper = label(spec.get("paper"),"paper")
    require(paper in PAPERS,"Choose A1, A2 or A3 for the section")
    scale = count(spec.get("scale"),"scale denominator",1,1000000)
    design = None
    if "design" in spec:
        selected = label(spec["design"],"section design")
        require(selected in designs,"Section references an unavailable surface")
        design = designs[selected]
    pieces = segments(terrain,start,end,design)
    values = [v for p in pieces for v in p["ground_m"]+(p["proposed_m"] or [])]
    width,height = PAPERS[paper]
    require(length*1000/scale<=width-90 and (max(values)-min(values))*1000/scale<=height-190,
            "Section does not fit the requested scale and paper")
    detail = None
    if "detail_vertical_scale" in spec:
        detail = count(spec["detail_vertical_scale"],"detail vertical denominator",1,scale-1)
        require((max(values)-min(values))*1000/detail<=(height-216)/2,
                "Vertical detail does not fit the section panel")
    signed = [fsum(g-d for g,d in zip(s["ground_m"],s["proposed_m"]))*(s["end_m"]-s["start_m"])/2
              for s in pieces if s["proposed_m"]]
    return dict(id=key,design=design.identifier if design else None,
                start_xy=list(start),end_xy=list(end),length_m=length,scale=scale,paper=paper,
                min_level_m=min(values),max_level_m=max(values),segments=pieces,
                cut_m2=fsum(x for x in signed if x>0) if design else None,
                fill_m2=fsum(-x for x in signed if x<0) if design else None,
                plotted_length_mm=length*1000/scale,detail_vertical_scale=detail)


def section_files(profile):
    """DXF and CSV in chainage versus level, no vertical exaggeration."""
    lines = []
    csv_text = StringIO()
    writer = csv.writer(csv_text)
    writer.writerow(["segment","chainage_m","existing_m","proposed_m","ground_face"])
    for i,p in enumerate(profile["segments"]):
        run = [p["start_m"],p["end_m"]]
        for j,chain in enumerate(run):
            writer.writerow([i,chain,p["ground_m"][j],p["proposed_m"][j] if p["proposed_m"] else "",
                             p["ground_face"]])
        for key,layer in (("ground_m","GROUND"),("proposed_m","PROPOSED")):
            if p[key]:
                lines.append(("LINE",layer,[(x,y,0) for x,y in zip(run,p[key])]))
    return dxf(["GROUND","PROPOSED"],len(lines),lines),csv_text.getvalue().encode()
