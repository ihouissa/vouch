"""Low-speed forward tracking for a rigid body with a guided front axle.

The exact road alignment prescribes the front axle centre. The rear axle
has zero lateral velocity. A conservative polygon covers all intermediate
positions on a short arc or tangent, including the four body corners.
"""
from __future__ import annotations

from csv import writer
from dataclasses import dataclass
from io import StringIO
from math import (atan2, ceil, cos, degrees, dist, exp, hypot, pi, sin, sqrt,
                  tan, tanh)

from ._dxf import dxf
from .civil_alignment import horizontal
from .civil_geometry import (EPS, CivilError, bounds, cross, label, mapping, named,
                            number, pairs, positive, require, ring, sequence)
from .civil_parcel import _gap, _locate
from .civil_terrain import _hull

_PAD=2e-6  # Additional numerical allowance in metres, separate from the motion bound.


def _simplify(vertices):
    """Remove redundant tangent stations before simple-ring validation."""
    result=[]
    for p in vertices:
        point=tuple(p[:2])
        while len(result)>=2:
            a,b=result[-2:]
            if (abs(cross(a,b,point))>EPS*(dist(a,b)+dist(b,point)) or
                    (b[0]-a[0])*(point[0]-b[0])+(b[1]-a[1])*(point[1]-b[1])<=0):
                break
            result.pop()
        result.append(point)
    return result


def _road(spec,designs,frame):
    key=label(spec.get("design"),"route design")
    require(key in designs,"Choose an available road or site")
    road=designs[key].get("access",designs[key])
    require("horizontal_control_xy" in road and "stations" in road,
            "Vehicle tracking requires a tangent and circular-arc alignment")
    radii=[v["radius_m"] for v in road["horizontal"] if v["kind"]=="arc"]
    path=horizontal(road["horizontal_control_xy"],radii,road["width_m"]/2)
    require(abs(path[-1].end-road["plan_length_m"])<1e-7,"Road station reconstruction failed")
    edges=[[row["left_centre_right_m"][i] for row in road["stations"]] for i in (0,2)]
    before,after=[number(x,"end extension",0,1000) for x in
                  sequence(spec.get("extensions_m"),"entry and exit extensions",2,2)]
    def offset(point,angle,length):
        return point[0]+cos(angle)*length,point[1]+sin(angle)*length
    for edge in edges:
        if before:
            edge.insert(0,offset(edge[0],path[0].bearing,-before))
        if after:
            edge.append(offset(edge[-1],path[-1].bearing,after))
    pavement=ring(_simplify(edges[0])+_simplify(list(reversed(edges[1]))),"road review strip")
    frame.check(pavement)
    info=dict(design=key,width_m=road["width_m"],centreline=road["horizontal"],
              plan_length_m=road["plan_length_m"],extensions_m=[before,after],
              pavement_xy=[list(p) for p in pavement],road_source=road["source"])
    return path,pavement,info


def _steer(delta,k,length,base):
    """Exact solution of delta' = curvature - sin(delta)/base.

    With t = tan(delta/2), t' is a Riccati equation. Apply the linear
    two-dimensional matrix exponential to its homogeneous coordinates.
    The first term uses a scaled exponential to avoid overflow on straights.
    """
    u=tan(delta*.5)
    if k==0:
        return 2*atan2(u*exp(-length/base),1.)
    a=1/(2*base)
    b=k*.5
    disc=(a-b)*(a+b)
    w=sqrt(abs(disc))
    if w*length<1e-7:
        p,q=1.,length
    elif disc>0:
        p,q=1.,tanh(w*length)/w
    else:
        p,q=cos(w*length),sin(w*length)/w
    result=2*atan2(u*(p-a*q)+b*q,p+a*q-b*q*u)
    require(abs(result)<pi/2-1e-8,"Front path requires a stopped or reversing rear axle")
    return result


@dataclass(frozen=True)
class Vehicle:
    length: float       # wheelbase
    forward: float      # front overhang
    back: float         # front axle to rear bumper
    half: float         # half body width
    track: float        # wheel centre spacing
    speed: float        # front axle speed, m/s

    @classmethod
    def read(cls,spec):
        mapping(spec,"rigid vehicle","id source wheelbase_m front_overhang_m rear_overhang_m width_m "
                "track_m speed_km_h steering_limit_deg steering_rate_deg_s clearance_m")
        label(spec.get("source"),"vehicle source")
        base=number(spec.get("wheelbase_m"),"wheelbase",.2,40)
        rear=number(spec.get("rear_overhang_m"),"rear overhang",0,20)
        front=number(spec.get("front_overhang_m"),"front overhang",0,20)
        width=number(spec.get("width_m"),"vehicle width",.2,20)
        track=number(spec.get("track_m"),"track",.1,width)
        speed=number(spec.get("speed_km_h"),"low speed",.01,20)
        return cls(base,front,base+rear,width*.5,track,speed/3.6)

    def pose(self,segment,initial,station):
        delta=_steer(initial,segment.curvature,station-segment.start,self.length)
        front,tangent=segment.sample(station)
        yaw=tangent-delta
        ux,uy=cos(yaw),sin(yaw)
        def at(x,y):
            return [front[0]+x*ux-y*uy,front[1]+x*uy+y*ux]
        body=[at(x,y) for x,y in ((self.forward,self.half),(-self.back,self.half),
                                  (-self.back,-self.half),(self.forward,-self.half))]
        wheels=[at(x,y) for x in (0,-self.length) for y in (self.track/2,-self.track/2)]
        return dict(station_m=station,front_xy=list(front),rear_xy=at(-self.length,0),
                    yaw_grid_deg=(90-degrees(yaw))%360,steering_deg=degrees(delta),
                    wheel_centres_xy=wheels,body_xy=body)

    def motion(self,path,step,tolerance):
        """Bounds follow from |body''| <= |front''| + radius*(|yaw''| + yaw'^2)."""
        initial=0.
        radius=hypot(max(self.forward,self.back),self.half)
        poses,patches,parts=[],[],[]
        for segment in path:
            length=segment.end-segment.start
            k=segment.curvature
            final=_steer(initial,k,length,self.length)
            # The steering angle is monotone on a constant-curvature segment.
            extreme=max(abs(initial),abs(final))
            rear_rate=sin(extreme)/self.length
            steering_rate=abs(k-sin(initial)/self.length)
            acceleration=abs(k)+radius*(steering_rate/self.length+rear_rate**2)
            span=min(step,sqrt(8*tolerance/acceleration)) if acceleration else step
            n=max(1,ceil(length/span))
            require(n+len(patches)<=4000,"Reduce path length or use a coarser motion tolerance")
            error=acceleration*(length/n)**2/8
            part=dict(start_m=segment.start,end_m=segment.end,curvature_m_inv=k,
                      start_deg=degrees(initial),end_deg=degrees(final),
                      peak_rate_deg_s=degrees(steering_rate*self.speed),steps=n,
                      motion_bound_m=error)
            parts.append(part)
            if not poses:
                poses.append(self.pose(segment,initial,segment.start))
            for i in range(1,n+1):
                station=segment.end if i==n else segment.start+length*i/n
                current=self.pose(segment,initial,station)
                previous=poses[-1]
                poses.append(current)
                padding=error+_PAD
                # Minkowski sum with a square covers a disc of radius padding.
                raw=previous["body_xy"]+current["body_xy"]
                envelope=_hull([(x+a,y+b) for x,y in raw
                                for a in (-padding,padding) for b in (-padding,padding)])
                patches.append(dict(start_m=previous["station_m"],end_m=station,
                                    motion_bound_m=error,envelope_xy=[list(p) for p in envelope]))
            initial=final
        return poses,patches,parts


class _Limit:
    """Euclidean gap from a convex body to the outside of a strip or to an obstacle."""
    def __init__(self,poly,inside):
        self.poly=poly
        self.inside=inside
        self.edges=[(a,b,*bounds((a,b))) for a,b in pairs(poly)]
        self.minimum=float("inf")
        self.lower=float("inf")
        self.observed=self.interval=None

    def gap(self,body):
        # If the body crosses the ring an edge pair has zero gap. Otherwise
        # containment is decided by one vertex from each shape.
        if _locate(body[0],self.poly)!=(1 if self.inside else -1):
            return 0.
        if not self.inside and _locate(self.poly[0],body)!=-1:
            return 0.
        x0,y0,x1,y1=bounds(body)
        distances=[]
        for a,b,l,d,r,u in self.edges:
            lower=hypot(max(l-x1,x0-r,0.),max(d-y1,y0-u,0.))
            distances.append((lower,a,b))
        nearest=float("inf")
        edges=list(pairs(body))
        for estimate,a,b in sorted(distances,key=lambda x:x[0]):
            if estimate>nearest+EPS:
                break
            for c,d in edges:
                nearest=min(nearest,_gap(a,b,c,d))
                if nearest==0:
                    return 0.
        return nearest

    def check(self,poses,patches,margin):
        samples=[]
        for pose in poses:
            value=self.gap(pose["body_xy"])
            samples.append(value)
            if value<self.minimum:
                self.minimum=value
                self.observed=pose["station_m"]
        possible=[]
        for i,patch in enumerate(patches):
            value=self.gap(patch["envelope_xy"])
            # Every footprint at either end is inside its conservative patch.
            require(value<=min(samples[i],samples[i+1])+1e-7,"Swept envelope missed an end footprint")
            if value<self.lower:
                self.lower=value
                self.interval=[patch["start_m"],patch["end_m"]]
            if value<=margin+EPS:
                possible.append(i)
        status=("contact" if self.minimum==0 else
                "shortfall" if self.minimum<margin-EPS else
                "clear" if self.lower>margin+EPS else "unresolved")
        return dict(status=status,lower_gap_m=self.lower,observed_gap_m=self.minimum,
                    observed_station_m=self.observed,lower_interval_m=self.interval,
                    possible_intervals=possible)


def _vehicle(spec,path,pavement,obstacles,step,tolerance):
    vehicle=Vehicle.read(spec)
    limit=number(spec.get("steering_limit_deg"),"centre steering limit",.01,89.99)
    rate=positive(spec.get("steering_rate_deg_s"),"centre steering rate limit",1000)
    margin=number(spec.get("clearance_m"),"required body clearance",0,50)
    poses,patches,parts=vehicle.motion(path,step,tolerance)
    require(len(patches)*(len(pavement)+sum(len(s["boundary"]) for s in obstacles.values()))<=600000,
            "Too many sweep comparisons. Split the survey or shorten the path")
    steer=max(poses,key=lambda p:abs(p["steering_deg"]))
    maximum=abs(steer["steering_deg"])
    turning=maximum*pi/180
    inner=degrees(atan2(vehicle.length*sin(turning),
                        vehicle.length*cos(turning)-vehicle.track*sin(turning)/2))
    fastest=max(parts,key=lambda p:p["peak_rate_deg_s"])
    problems=[]
    if maximum>limit+1e-9:
        problems.append("centre steering limit")
    if fastest["peak_rate_deg_s"]>rate+1e-9:
        problems.append("centre steering rate")
    if inner>=90.:
        problems.append("inner rear wheel reverses")
    barriers={"pavement":_Limit(pavement,True)}
    for key,shape in obstacles.items():
        barriers[key]=_Limit(shape["boundary"],False)
    checks={k:v.check(poses,patches,margin) for k,v in barriers.items()}
    for key,check in checks.items():
        if check["status"]!="clear":
            problems.append(key+" "+check["status"])
    return dict(vehicle=spec,poses=poses,patches=patches,segments=parts,checks=checks,
                body_length_m=vehicle.back+vehicle.forward,
                peak_centre_steering_deg=maximum,peak_inner_steering_deg=inner,
                steering_station_m=steer["station_m"],peak_centre_rate_deg_s=fastest["peak_rate_deg_s"],
                rate_station_m=fastest["start_m"],duration_s=path[-1].end/vehicle.speed,
                max_motion_bound_m=max(p["motion_bound_m"] for p in patches),
                flags=problems)


def sweep(spec,designs,frame):
    mapping(spec,"swept path","source design extensions_m max_step_m motion_tolerance_m obstacles vehicles")
    source=label(spec.get("source"),"sweep source")
    path,pavement,road=_road(spec,designs,frame)
    step=number(spec.get("max_step_m"),"maximum motion step",.001,5)
    tolerance=number(spec.get("motion_tolerance_m"),"motion tolerance",.00001,.1)
    obstacles={}
    for key,item in named(spec.get("obstacles",[]),"obstacles",24):
        require(key!="pavement","Reserve pavement for the road")
        mapping(item,"obstacle","id source boundary")
        boundary=ring(item.get("boundary"),"obstacle")
        frame.check(boundary)
        obstacles[key]=dict(source=label(item.get("source"),"obstacle source"),
                            boundary=[list(p) for p in boundary])
    runs,errors={},[]
    for key,item in named(sequence(spec.get("vehicles"),"vehicles",1,6),"vehicles"):
        try:
            runs[key]=_vehicle(item,path,pavement,obstacles,step,tolerance)
        except CivilError as exc:
            errors.append(dict(id=key,reason=str(exc)))
    return dict(source=source,route=road,obstacles=obstacles,vehicles=runs,errors=errors,
                max_step_m=step,motion_tolerance_m=tolerance,additional_pad_m=_PAD,
                assumptions=["The front axle centre follows the horizontal alignment at constant speed.",
                             "Forward rigid bicycle model. No slip, suspension, driver correction or vertical check.",
                             "The whole rectangular body uses the same required gap at every boundary.",
                             "The review strip uses the graded road edges and declared tangent extensions.",
                             "Each patch covers all positions between two poses. Patches overlap.",
                             "Zero gap denotes contact, overlap or departure from the review strip.",
                             "Unresolved gaps require finer steps or independent review."])


def _transfer(route,obstacles,result):
    """Plan only. DXF z=0 is a drawing plane, never a survey level."""
    shapes=[]
    def loop(layer,points):
        shapes.append(("LWPOLYLINE",layer,[(x,y,0.) for x,y in points]))
    def line(layer,a,b):
        shapes.append(("LINE",layer,[(*a,0.),(*b,0.)]))
    loop("PAVEMENT",route["pavement_xy"])
    for shape in obstacles.values():
        loop("OBSTACLE",shape["boundary"])
    for row in result["patches"]:
        loop("OUTER_COVER",row["envelope_xy"])
    poses=result["poses"]
    stride=ceil(len(poses)/25)
    for i,pose in enumerate(poses):
        if i%stride==0 or i+1==len(poses):
            loop("BODY",pose["body_xy"])
        if i:
            for j,k in enumerate(("FRONT_LEFT","FRONT_RIGHT","REAR_LEFT","REAR_RIGHT")):
                line(k,poses[i-1]["wheel_centres_xy"][j],pose["wheel_centres_xy"][j])
    return dxf(sorted({s[1] for s in shapes}),len(shapes),shapes)


def sweep_files(study):
    files,index={},{}
    for i,(name,record) in enumerate(study["vehicles"].items(),1):
        key=f"sweep-{i:03d}"
        files[key+".dxf"]=_transfer(study["route"],study["obstacles"],record)
        stream=StringIO(newline="")
        schedule=writer(stream,lineterminator="\n")
        schedule.writerow(["station_m","yaw_grid_deg","steering_deg","front_e_m","front_n_m","rear_e_m","rear_n_m",
                           *(f"{wheel}_{axis}_m" for wheel in ("front_left","front_right","rear_left","rear_right")
                             for axis in ("e","n"))])
        for row in record["poses"]:
            schedule.writerow([row["station_m"],row["yaw_grid_deg"],row["steering_deg"],*row["front_xy"],
                               *row["rear_xy"],*(v for p in row["wheel_centres_xy"] for v in p)])
        files[key+".csv"]=stream.getvalue().encode()
        index[name]=dict(dxf=key+".dxf",csv=key+".csv",intervals=len(record["patches"]),
                         basis="Plan only. Z=0 is a drawing plane.")
    return files,index
