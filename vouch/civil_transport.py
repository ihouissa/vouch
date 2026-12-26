"""Deterministic approach queues and station-based concept bridge geometry."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from math import dist, fsum, hypot

from ._dxf import dxf
from ._exchange_geometry import cross as cross3, dot, solid
from .civil_geometry import (EPS, CivilError, area, assert_area, count, cross, label, mapping,
                             named, number, pairs, positive, require, sequence, xyz)
from .civil_grading import _miter
from .civil_terrain import Terrain


def _queue(timing,arrivals,initial,service,storage):
    """Exact piecewise-linear queue area across demand and effective green events."""
    mapping(timing,"timing","id cycle_s green_s green_start_s")
    cycle = count(timing.get("cycle_s"),"cycle_s",1,86400)
    green = count(timing.get("green_s"),"green_s",0,cycle)
    offset = count(timing.get("green_start_s"),"green_start_s",0,cycle-1)
    q,peak = initial,initial
    entered = passed = waiting = excess = available = 0.
    start = 0
    trace = []
    for duration,rate in arrivals:
        end = start+duration
        while start<end:
            phase = (start-offset)%cycle
            moving = phase<green
            edge = start+(green-phase if moving else cycle-phase)
            stop = min(end,edge)
            dt = stop-start
            capacity = service if moving else 0.
            available += capacity*dt
            trend = rate-capacity
            raw = q+trend*dt
            finish = max(0.,raw)
            active = dt if raw>=0 else q/(-trend)
            delay = .5*(finish+q)*active
            if q>storage and finish>storage:
                excess += dt
            elif q>storage or finish>storage:
                crossing = (storage-q)/trend
                excess += crossing if q>storage else dt-crossing
            departure = q+rate*dt-finish
            entered += rate*dt
            passed += departure
            waiting += delay
            peak = max(peak,finish)
            trace.append(dict(start_s=start,end_s=stop,effective_green=moving,
                              arrivals_veh=rate*dt,departures_veh=departure,start_queue_veh=q,
                              end_queue_veh=finish,delay_veh_s=delay))
            require(len(trace)<=20000,"Reduce traffic horizon or phase count")
            start,q = stop,finish
    residual = initial+entered-passed-q
    require(abs(residual)<=max(1e-8,(initial+entered)*1e-10),"Queue conservation failed")
    return dict(duration_s=start,entered_veh=entered,departed_veh=passed,unused_capacity_veh=max(0.,available-passed),
                peak_queue_veh=peak,final_queue_veh=q,above_storage_s=excess,total_delay_veh_s=waiting,
                observed_delay_per_veh_s=waiting/(initial+entered) if initial+entered else None,
                unfinished_at_horizon=q>EPS,residual_veh=residual,trace=trace)


def traffic(spec):
    mapping(spec,"traffic","source arrivals timings lanes saturation_per_lane_veh_h initial_queue_veh storage_veh")
    source = label(spec.get("source"),"traffic source")
    lanes = count(spec.get("lanes"),"lanes",1,100)
    initial = number(spec.get("initial_queue_veh"),"initial_queue_veh",0,1000000)
    service = positive(spec.get("saturation_per_lane_veh_h"),"saturation_per_lane_veh_h",100000)*lanes/3600
    storage = number(spec.get("storage_veh"),"storage_veh",0,1000000)
    arrivals = []
    for item in sequence(spec.get("arrivals"),"arrivals",1,1000):
        mapping(item,"arrivals","duration_s veh_h")
        dt = count(item.get("duration_s"),"duration_s",1,86400)
        rate = number(item.get("veh_h"),"veh_h",0,1000000)/3600
        arrivals.append((dt,rate))
    require(sum(dt for dt,_ in arrivals)<=7*86400,"Reduce the demand horizon")
    timings = {}
    events = 0
    for key,timing in named(spec.get("timings"),"timings",100):
        result = _queue(timing,arrivals,initial,service,storage)
        events += len(result["trace"])
        require(events<=50000,"Reduce traffic timing alternatives or the horizon")
        timings[key] = result
    require(timings,"Provide at least one signal timing")
    return dict(source=source,timings=timings,
                assumptions=["Single approach, uniform deterministic arrivals within each interval.",
                             "Green times are effective service times after all lost time.",
                             "Queues can exceed storage. Blocking and spillback are not modelled.",
                             "Delay stops at the horizon. It excludes future delay on unfinished vehicles."])


class Alignment:
    def __init__(self,coords):
        self.points = [xyz(p,"bridge centreline") for p in sequence(coords,"alignment",2,501)]
        self.chain = [0.]
        self.normals = []
        for a,b in zip(self.points,self.points[1:]):
            length = dist(a[:2],b[:2])
            require(length>EPS,"Zero-length horizontal bridge segment")
            self.chain.append(self.chain[-1]+length)
            self.normals.append(((a[1]-b[1])/length,(b[0]-a[0])/length))
        self.length = self.chain[-1]

    def at(self,s):
        """XYZ position and transverse miter vector at horizontal chainage s."""
        require(-EPS<=s<=self.length+EPS,"Bridge station outside alignment")
        i = bisect_right(self.chain,s+EPS)-1
        if abs(s-self.chain[i])<=EPS:
            normal = (self.normals[0] if i==0 else self.normals[-1] if i==len(self.points)-1
                      else _miter(self.normals[i-1],self.normals[i]))
            return self.points[i],normal
        a,b = self.points[i:i+2]
        fraction = (s-self.chain[i])/(self.chain[i+1]-self.chain[i])
        return tuple(x+fraction*(y-x) for x,y in zip(a,b)),self.normals[i]

    def offset(self,s,u):
        (x,y,z),(dx,dy) = self.at(s)
        return (x+dx*u,y+dy*u,z)


def _closure(points,faces,thickness):
    """Make the top triangulation into a closed deck with a vertical thickness."""
    n = len(points)
    vertices = points+[(p[0],p[1],p[2]-thickness) for p in points]
    shell = list(faces)+[(c+n,b+n,a+n) for a,b,c in faces]
    edges = Counter(e for f in faces for e in pairs(f))
    for a,b in edges:
        if (b,a) not in edges:
            shell.extend([(a,a+n,b+n),(a,b+n,b)])
    origin = vertices[0]
    local = [tuple(x-y for x,y in zip(p,origin)) for p in vertices]
    volume = fsum(dot(local[a],cross3(local[b],local[c]))/6 for a,b,c in shell)
    return dict(vertices=[list(p) for p in vertices],faces=[list(f) for f in shell],volume_m3=volume)


def _upright(key,kind,alignment,station,offset,width,depth,low,top,source):
    require(top-low>EPS,"Support or pylon base must be below its top")
    x,y,_ = alignment.offset(station,offset)
    _,(u,v) = alignment.at(station)
    length = hypot(u,v)
    u,v = u/length,v/length
    origin = [x-v*depth/2-u*width/2,y+u*depth/2-v*width/2,low]
    item = dict(id=key,type=kind,origin=origin,axes=[[v,-u,0],[u,v,0],[0,0,1]],
                size=[depth,width,top-low],station_m=station,offset_m=offset,source=source)
    item["volume_m3"] = solid(item).volume
    return item


def _top(alignment,stations,offsets,frame):
    points,faces = [],[]
    n = len(offsets)
    require(n*len(stations)<=30000,"Reduce bridge stations or sections")
    for i,s in enumerate(stations):
        points.extend(alignment.offset(s,u) for u in offsets)
        if i:
            for j in range(n-1):
                k = (i-1)*n+j
                for tri in ((k,k+1,k+1+n),(k,k+1+n,k+n)):
                    require(cross(*(points[a] for a in tri))>0,
                            "Deck folds at an alignment corner. Revise the stations or section")
                    faces.append(tri)
    return Terrain(dict(points=points,faces=faces),frame)


def bridge(spec,frame,terrain=None):
    """Concept mass model with explicit spans, deck bands, supports and straight stays."""
    frame.check_terrain(terrain)
    mapping(spec,"bridge","source alignment bands deck_thickness_m spans_m supports pylons clearance_targets")
    source = label(spec.get("source"),"bridge source")
    axis = Alignment(spec.get("alignment"))
    frame.check(axis.points)
    thickness = positive(spec.get("deck_thickness_m"),"deck_thickness_m",100)
    widths,uses = {},{}
    for key,item in named(spec.get("bands"),"deck bands",40):
        mapping(item,"deck band","id width_m use")
        uses[key] = label(item.get("use"),"deck band use")
        widths[key] = positive(item.get("width_m"),"band width",100)
    require(widths,"Specify the transverse deck bands from left to right")
    width = fsum(widths.values())
    edges = [width/2]
    for w in widths.values():
        edges.append(edges[-1]-w)
    edges = [0. if abs(v)<EPS else v for v in edges]
    edges[-1] = -width/2
    require(all(a-b>EPS for a,b in zip(edges,edges[1:])),"Deck bands are too narrow to resolve")
    spans = [positive(v,"span length",10000) for v in sequence(spec.get("spans_m"),"spans_m",1,300)]
    require(abs(fsum(spans)-axis.length)<=max(EPS,axis.length*1e-9),
            "Horizontal span lengths do not close to the centreline length")
    supports_at = [fsum(spans[:i]) for i in range(len(spans))]+[axis.length]
    stations = set(axis.chain+supports_at)
    supports = []
    details = sequence(spec.get("supports"),"supports",len(spans)+1,len(spans)+1)
    for i,(s,item) in enumerate(zip(supports_at,details)):
        mapping(item,"support","base_m width_m depth_m")
        low = number(item.get("base_m"),"support base",-12000,12000)
        w = positive(item.get("width_m"),"support width",width)
        depth = positive(item.get("depth_m"),"support depth",100)
        z = axis.at(s)[0][2]-thickness
        kind = "abutment" if i in (0,len(spans)) else "pier"
        supports.append(_upright(f"support-{i}",kind,axis,s,0,w,depth,low,z,source))
    pylons,stays,conflicts = [],[],[]
    offsets = {0.,*edges}
    for key,item in named(spec.get("pylons",[]),"pylons",50):
        mapping(item,"pylon","id support offset_m height_m width_m depth_m anchor_stations_m")
        require(key not in {s["id"] for s in supports},"Duplicate bridge member ID")
        s = supports_at[count(item.get("support"),"pylon support index",0,len(spans))]
        w = positive(item.get("width_m"),"pylon width",width)
        d = positive(item.get("depth_m"),"pylon depth",100)
        offset = number(item.get("offset_m"),"pylon offset",-(width-w)/2,(width-w)/2)
        for i,band in enumerate(widths):
            shared = min(edges[i],offset+w/2)-max(edges[i+1],offset-w/2)
            if shared>EPS and uses[band]!="structure":
                conflicts.append(dict(pylon=key,band=band,overlap_m=shared))
        for previous in pylons:
            if previous["station_m"]==s:
                require(abs(offset-previous["offset_m"])>=(w+previous["size"][1])/2,
                        "Pylons overlap at a shared support")
        offsets.add(offset)
        height = positive(item.get("height_m"),"pylon height",2000)
        x,y,z = axis.offset(s,offset)
        pylons.append(_upright(key,"pylon",axis,s,offset,w,d,z,z+height,source))
        anchors = [number(t,"anchor station",0,axis.length)
                   for t in sequence(item.get("anchor_stations_m",[]),"anchor stations",0,100)]
        require(len(set(anchors))==len(anchors),"Repeated stay station")
        for i,t in enumerate(anchors):
            require(abs(t-s)>d/2,"Stay anchor intersects the pylon")
            stations.add(t)
            a,b = [x,y,z+height],list(axis.offset(t,offset))
            stays.append(dict(id=f"{key}-stay-{i}",pylon=key,anchor_station_m=t,
                              start_m=a,end_m=b,chord_length_m=dist(a,b)))
    ordered = sorted(stations)
    require(all(b-a>EPS for a,b in zip(ordered,ordered[1:])),"Ambiguous nearly coincident stations")
    cross_stations = sorted(offsets,reverse=True)
    top = _top(axis,ordered,cross_stations,frame)
    assert_area(axis.length*width,top.report()["plan_m2"],"Bridge deck")
    deck = _closure(top.points,top.faces,thickness)
    expected = axis.length*width*thickness
    require(abs(deck["volume_m3"]-expected)<=max(1e-7,1e-8*expected),
            "Closed bridge mesh and vertical extrusion volume disagree")
    sections = [dict(station_m=s,centre_m=list(axis.at(s)[0]),
                     band_edges_m=[list(axis.offset(s,u)) for u in edges]) for s in ordered]
    # A bend shortens the inside band and lengthens the outside band.
    strips = [row["band_edges_m"] for row in sections]
    bands = []
    for i,(key,w) in enumerate(widths.items()):
        plan = fsum(area([a[i],a[i+1],b[i+1],b[i]]) for a,b in zip(strips,strips[1:]))
        bands.append(dict(id=key,use=uses[key],width_m=w,plan_m2=plan))
    assert_area(axis.length*width,fsum(b["plan_m2"] for b in bands),"Bridge band sum")
    deck.update(thickness_m=thickness,width_m=width,plan_m2=axis.length*width,bands=bands)
    targets = []
    for key,item in named(spec.get("clearance_targets",[]),"clearance targets"):
        mapping(item,"clearance target","id station_m level_m required_m")
        s = number(item.get("station_m"),"clearance station",0,axis.length)
        level = number(item.get("level_m"),"clearance level",-12000,12000)
        need = number(item.get("required_m"),"required clearance",0,1000)
        gap = axis.at(s)[0][2]-thickness-level
        targets.append(dict(id=key,station_m=s,vertical_gap_m=gap,shortfall_m=max(0.,need-gap)))
    answer = dict(source=source,length_m=axis.length,spans_m=spans,support_stations_m=supports_at,
                  sections=sections,deck=deck,supports=supports,pylons=pylons,stays=stays,
                  pylon_band_conflicts=conflicts,
                  stay_chord_sum_m=fsum(c["chord_length_m"] for c in stays),clearances=targets,
                  assumptions=["Horizontal chainage along a piecewise linear 3D centreline.",
                               "Solid deck envelope with vertical thickness. No material take-off.",
                               "Support and pylon masses use explicit bases. No bearing or founding design.",
                               "Straight stay chords only. No cable sag, prestress, strength or stability model.",
                               "Review road and path segregation, navigation, hydrology, ground and loads."])
    if terrain is not None:
        try:
            gap,face,i,p = min((plane(p)-thickness-f.ground(p),f.face,i,p)
                               for i,(poly,plane) in enumerate(zip(top.polygons,top.planes))
                               for f in terrain.overlay(poly) for p in f.polygon)
            answer["minimum_ground_gap"] = dict(gap_m=gap,ground_face=face,deck_face=i,xy=list(p))
        except CivilError as exc:
            answer["clearance_issue"] = str(exc)
    return answer


def bridge_dxf(result):
    deck = result["deck"]
    records = [("3DFACE","DECK",[deck["vertices"][i] for i in face]) for face in deck["faces"]]
    for obj in result["supports"]+result["pylons"]:
        body = solid(obj)
        points = body.vertices()
        records.extend(("3DFACE",obj["type"].upper(),[points[i] for i in f]) for f in body.faces())
    records.extend(("LINE","STAYS",[c["start_m"],c["end_m"]]) for c in result["stays"])
    for a,b in zip(result["sections"],result["sections"][1:]):
        records.extend(("LINE","BANDS",[p,q]) for p,q in zip(a["band_edges_m"],b["band_edges_m"]))
    return dxf(sorted({item[1] for item in records}),len(records),records)
