"""Tangent/arc centrelines, parabolic grades and a triangulated road corridor.

Station values are horizontal lengths in metres. The analytic centreline and
the faceted grading surface have distinct lengths and areas. Each cut or fill
volume uses the actual exported facets. There are no transverse end slopes.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from math import asin, asinh, atan2, ceil, cos, dist, fsum, hypot, pi, sin, sqrt, tan

from .civil_geometry import (EPS, Plane, XY, area, assert_area, label, mapping, number,
                             positive, require, sequence, split, xy)
from .civil_grading import Design, Patch
from .civil_sections import segments
from .civil_terrain import Terrain


@dataclass(frozen=True)
class Horizontal:
    start: float
    end: float
    point: XY
    bearing: float  # radians counterclockwise from east
    curvature: float

    def sample(self,s):
        d=s-self.start
        a=self.bearing
        b=a+d*self.curvature
        # Rotate a chord about its mid-bearing. This avoids subtracting two
        # large radius vectors when the angle is small.
        chord=2*sin(d*self.curvature/2)/self.curvature if self.curvature else d
        return (self.point[0]+chord*cos((a+b)/2),self.point[1]+chord*sin((a+b)/2)),b

    def report(self):
        k=self.curvature
        row=dict(kind="arc" if k else "tangent",start_m=self.start,end_m=self.end,
                 start_xy=list(self.point),end_xy=list(self.sample(self.end)[0]))
        if k:
            row.update(radius_m=1/abs(k),turn="left" if k>0 else "right",
                       deflection_rad=(self.end-self.start)*k,
                       centre_xy=[self.point[0]-sin(self.bearing)/k,self.point[1]+cos(self.bearing)/k])
        return row


def horizontal(control,radii,extent):
    points=[xy(v,"horizontal control") for v in sequence(control,"horizontal control",2,251)]
    radii=[positive(r,"radius_m",1e7) for r in
           sequence(radii,"interior radii",len(points)-2,len(points)-2)]
    lengths=[dist(a,b) for a,b in zip(points,points[1:])]
    require(min(lengths)>EPS,"Coincident horizontal controls")
    angles=[atan2(b[1]-a[1],b[0]-a[0]) for a,b in zip(points,points[1:])]
    turns=[atan2(sin(b-a),cos(b-a)) for a,b in zip(angles,angles[1:])]
    require(all(1e-8<abs(t)<pi-1e-8 for t in turns),"Remove collinear or reversed controls")
    require(all(r>extent+EPS for r in radii),"Radius must exceed the full corridor half-width")
    deductions=[0.]+[r*tan(abs(t)/2) for r,t in zip(radii,turns)]+[0.]
    segments=[]
    station=0.
    for i,(length,a) in enumerate(zip(lengths,angles)):
        length-=deductions[i]+deductions[i+1]
        require(length>EPS,"Horizontal curves overlap or leave no tangent")
        start=(points[i][0]+deductions[i]*cos(a),points[i][1]+deductions[i]*sin(a))
        line=Horizontal(station,station+length,start,a,0.)
        segments.append(line)
        station=line.end
        if i<len(radii):
            r,t=radii[i],turns[i]
            arc=Horizontal(station,station+r*abs(t),line.sample(station)[0],a,(1 if t>0 else -1)/r)
            segments.append(arc)
            station=arc.end
    require(all(dist(a.sample(a.end)[0],b.point)<1e-7 for a,b in zip(segments,segments[1:])),
            "Horizontal curve failed its endpoint check")
    return segments


@dataclass(frozen=True)
class Vertical:
    start: float
    end: float
    z: float
    grade: float
    rate: float

    def sample(self,s):
        d=s-self.start
        return self.z+d*(self.grade+.5*self.rate*d),self.grade+d*self.rate

    def slope_length(self):
        # Integrate sqrt(1+grade²) in plan station. Use the midpoint form
        # near zero rate, where a divided difference loses precision.
        a=self.grade
        b=self.sample(self.end)[1]
        if abs(a-b)<1e-7:
            return (self.end-self.start)*hypot(1,(a+b)/2)
        return (b*hypot(1,b)+asinh(b)-a*hypot(1,a)-asinh(a))/(2*self.rate)

    def report(self):
        z,g=self.sample(self.end)
        return dict(kind="parabola" if self.rate else "grade",start_m=self.start,end_m=self.end,
                    start_level_m=self.z,end_level_m=z,start_grade=self.grade,end_grade=g,
                    grade_rate_per_m=self.rate)


def vertical(profile,end):
    controls=sequence(profile,"vertical profile",2,251)
    stations,levels,half=[],[],[]
    for i,p in enumerate(controls):
        interior=0<i<len(controls)-1
        mapping(p,"profile control","station_m level_m"+(" length_m" if interior else ""))
        s=p.get("station_m")
        stations.append(end if i==len(controls)-1 and s=="end" else number(s,"station_m",0,end+EPS))
        levels.append(number(p.get("level_m"),"level_m",-12000,12000))
        half.append(positive(p.get("length_m"),"length_m",1e6)/2 if interior else 0.)
    require(stations[0]==0 and abs(stations[-1]-end)<=EPS,"Profile must cover the whole alignment")
    stations[-1]=end
    grades=[]
    for i,(a,b) in enumerate(zip(stations,stations[1:])):
        require(b-a>half[i]+half[i+1]+EPS,"Profile stations out of order or vertical curves overlap")
        grades.append((levels[i+1]-levels[i])/(b-a))
    segments=[]
    for i,g in enumerate(grades):
        a,b=stations[i]+half[i],stations[i+1]-half[i+1]
        segments.append(Vertical(a,b,levels[i]+g*half[i],g,0.))
        if half[i+1]:
            h=half[i+1]
            segments.append(Vertical(b,b+2*h,levels[i+1]-g*h,g,(grades[i+1]-g)/(2*h)))
    require(all(abs(a.sample(a.end)[0]-b.z)<1e-7 for a,b in zip(segments,segments[1:])),
            "Vertical curve failed its endpoint check")
    return segments,grades


class Alignment:
    """Independent horizontal and vertical geometry evaluated at any station."""
    def __init__(self,data,extent):
        mapping(data,"alignment","source control radii_m profile stations_m max_step_m "
                "chord_tolerance_m vertical_tolerance_m")
        self.source=label(data.get("source"),"alignment source")
        self.extent=extent
        self.horizontal=horizontal(data.get("control"),data.get("radii_m"),extent)
        self.control=[list(xy(p)) for p in data["control"]]
        self.he=[h.end for h in self.horizontal]
        self.length=self.he[-1]
        self.vertical,self.grades=vertical(data.get("profile"),self.length)
        self.controls=[dict(p) for p in data["profile"]]
        self.controls[-1]["station_m"]=self.length
        self.ve=[v.end for v in self.vertical]
        self.max_step=positive(data.get("max_step_m"),"max_step_m",1e4)
        self.chord_tolerance=positive(data.get("chord_tolerance_m"),"chord_tolerance_m",1e3)
        self.vertical_tolerance=positive(data.get("vertical_tolerance_m"),"vertical_tolerance_m",1e3)
        requested=[number(s,"requested station",0,self.length)
                   for s in sequence(data.get("stations_m",[]),"stations_m",0,2000)]
        self.stations=self._stations(requested)

    def elements(self,s):
        return self.horizontal[bisect_left(self.he,s)],self.vertical[bisect_left(self.ve,s)]

    def sample(self,s):
        require(0<=s<=self.length,"Station outside alignment")
        h,v=self.elements(s)
        (x,y),a=h.sample(s)
        z,g=v.sample(s)
        return (x,y,z),(-sin(a),cos(a)),g

    def _stations(self,requested):
        critical=[v.start-v.grade/v.rate for v in self.vertical if v.rate and
                  0<-v.grade/v.rate<v.end-v.start]
        anchors=[]
        for s in sorted([0.]+self.he+self.ve+requested+critical):
            if not anchors or s-anchors[-1]>EPS:
                anchors.append(s)
        anchors[-1]=self.length
        result=[0.]
        self.max_sag=self.max_lift=0.
        area_length=[]
        for a,b in zip(anchors,anchors[1:]):
            h,v=self.elements((a+b)/2)
            k,r=abs(h.curvature),abs(v.rate)
            step=self.max_step
            if k:
                # Restrict each chord to at most 90 degrees. Use the half
                # angle identity for a stable sagitta bound on large radii.
                outer=1/k+self.extent
                angle=min(pi/2,4*asin(sqrt(min(1.,self.chord_tolerance/(2*outer)))))
                step=min(step,angle/k)
            if r:
                step=min(step,sqrt(8*self.vertical_tolerance/r))
            count=max(1,ceil((b-a)/step))
            require(len(result)+count<=2001,"Reduce station density or split the corridor")
            ds=(b-a)/count
            result.extend(a+i*ds for i in range(1,count))
            result.append(b)
            self.max_lift=max(self.max_lift,r*ds**2/8)
            if k:
                self.max_sag=max(self.max_sag,2*outer*sin(k*ds/4)**2)
                area_length.append(count*sin(k*ds)/k)
            else:
                area_length.append(b-a)
        self.effective_length=fsum(area_length)
        return result

    def report(self,width):
        return dict(source=self.source,horizontal=[h.report() for h in self.horizontal],
                    horizontal_control_xy=self.control,profile_controls=self.controls,
                    vertical=[v.report() for v in self.vertical],plan_length_m=self.length,
                    centreline_length_m=fsum(v.slope_length() for v in self.vertical),
                    grades=self.grades,max_abs_grade=max(map(abs,self.grades)),
                    analytic_strip_m2=width*self.length,mesh_strip_m2=width*self.effective_length,
                    max_outer_chord_error_m=self.max_sag, max_profile_chord_error_m=self.max_lift,
                    discretisation=dict(max_step_m=self.max_step,chord_tolerance_m=self.chord_tolerance,
                                        vertical_tolerance_m=self.vertical_tolerance))


def _batter(terrain,poly,ref,offsets,ray,side,run,slopes):
    """Clip each side at its actual intersection with the measured TIN.

    Each loft triangle has one full cross-section edge. In its local affine
    coordinates, increasing offset by one metre moves parallel to that edge.
    A gradient bound on every intersected ground facet prevents detached
    islands of cut or fill beyond the first ground contact.
    """
    distance=Plane.through(*[(x,y,offsets[x,y]) for x,y in poly])
    patches=[]
    for f in terrain.overlay(poly):
        gradient=(f.ground.east-ref.east)*ray[0]+(f.ground.north-ref.north)*ray[1]
        require(-1/slopes[1]-1e-10<=gradient<=1/slopes[0]+1e-10,
                "Road batter can meet the ground more than once. Supply explicit faces")
        for name,sign,hv in (("cut",1,slopes[0]),("fill",-1,slopes[1])):
            design=Plane(ref.at,ref.level+sign*distance(ref.at)/hv,
                         ref.east+sign*distance.east/hv,ref.north+sign*distance.north/hv)
            def gap(p):
                return sign*(f.ground(p)-design(p))
            require(all(gap(v)<=1e-7 for v in f.polygon if abs(distance(v)-run)<1e-7),
                    "Road batter does not reach the ground within max_run_m")
            if max(map(gap,f.polygon))>1e-10:
                piece,_=split(f.polygon,gap,0)
                if piece:
                    patches.append(Patch(piece,f.ground,design,f.face,side+"_"+name+"_batter"))
    return patches


def _profile(terrain,stations):
    """Trace the exported centre chords across all intersected ground faces.

    Distinguish true arc stations from the cumulative distances of the chords.
    Both axes are useful for comparison with the exchanged surface.
    """
    chainage=0.
    profile=[]
    for row,next_row in zip(stations,stations[1:]):
        p,q=(s["left_centre_right_m"][1] for s in (row,next_row))
        length=dist(p[:2],q[:2])
        for piece in segments(terrain,p[:2],q[:2]):
            samples=[]
            for key in ("start_m","end_m"):
                d=piece[key]
                ratio=d/length
                s=row["chainage_m"]+ratio*(next_row["chainage_m"]-row["chainage_m"])
                samples.append((s,chainage+d,p[2]+ratio*(q[2]-p[2])))
            stations_m,chord_m,levels=map(list,zip(*samples))
            profile.append(dict(stations_m=stations_m,chord_m=chord_m,proposed_m=levels,
                                ground_m=piece["ground_m"],ground_face=piece["ground_face"]))
        chainage+=length
    return profile


def corridor(terrain: Terrain,data:dict) -> Design:
    mapping(data,"road","id kind alignment width_m crossfall max_grade tie_in_tolerance_m batter")
    ident=label(data.get("id"),"road id",100)
    kind=data.get("kind")
    require(kind in ("road","driveway"),"Set kind to road or driveway")
    width=number(data.get("width_m"),"width_m",1e-4,200)
    fall=number(data.get("crossfall"),"crossfall",-1,1)
    run=0.
    if "batter" in data:
        batter=mapping(data["batter"],"road batter","cut_hv fill_hv max_run_m")
        run=number(batter.get("max_run_m"),"max_run_m",1e-4,10000)
        slopes=[number(batter.get(k),k,1e-4,1000) for k in ("cut_hv","fill_hv")]
    half=width*.5
    a=Alignment(data.get("alignment"),half+run)
    points,faces,labels,stations=[],[],[],[]
    offsets={}
    rows=5 if run else 3
    for i,s in enumerate(a.stations):
        (x,y,z),(nx,ny),grade=a.sample(s)
        row=[]
        for d in (half,0.,-half):
            row.append((x+d*nx,y+d*ny,z+fall*d))
        samples=[terrain.sample(p[:2]) for p in row]
        stations.append(dict(chainage_m=s,left_centre_right_m=[list(p) for p in row],
                             ground_m=[value for value,_ in samples],ground_faces=[idx for _,idx in samples],
                             centre_cut_m=samples[1][0]-z,grade=grade))
        if run:
            row.insert(0,(x+(half+run)*nx,y+(half+run)*ny,z+fall*half))
            row.append((x-(half+run)*nx,y-(half+run)*ny,z-fall*half))
            for j,pt in enumerate(row):
                offsets[pt[:2]]=run if j in (0,4) else 0.
        points.extend(row)
        if not i:
            continue
        for j in range(rows-1):
            q=rows*(i-1)+j
            for triangle,edge in (((q,q+1,q+1+rows),q),((q,q+1+rows,q+rows),q+rows)):
                faces.append(triangle)
                if run and j in (0,3):
                    p,t=points[edge],points[edge+1]
                    sign=1 if j==0 else -1
                    ray=tuple(sign*(p[k]-t[k])/run for k in (0,1))
                    labels.append(("left" if j==0 else "right",ray))
                else:
                    labels.append(None)
    target=Terrain(dict(points=points,faces=faces),terrain.frame)
    patches=[]
    for poly,plane,side in zip(target.polygons,target.planes,labels):
        if side:
            patches.extend(_batter(terrain,poly,plane,offsets,side[1],side[0],run,slopes))
        else:
            patches.extend(Patch(f.polygon,f.ground,plane,f.face,kind) for f in terrain.overlay(poly))
    assert_area(a.effective_length*width,fsum(area(p.polygon) for p in patches if p.zone==kind),
                "Chorded road strip")
    checks={}
    if "max_grade" in data:
        limit=number(data["max_grade"],"max_grade",0,1)
        checks["over_grade_segments"]=[i for i,g in enumerate(a.grades) if abs(g)>limit+1e-10]
    if "tie_in_tolerance_m" in data:
        limit=number(data["tie_in_tolerance_m"],"tie_in_tolerance_m",0,100)
        checks["off_level_ends"]=[s["chainage_m"] for s in (stations[0],stations[-1])
                                  if abs(s["centre_cut_m"])>limit+1e-10]
    return Design(ident,kind,patches,dict(width_m=width,crossfall=fall,stations=stations,
                  batter=data.get("batter"),checks=checks,
                  centre_profile=_profile(terrain,stations),
                  tie_basis="Ground at centre. No transverse end slopes.",**a.report(width)))
