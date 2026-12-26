"""Steady stormwater, pressure networks and underground service coordination."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from dataclasses import dataclass
from math import dist, fsum, log, pi, sin, sqrt

from ._coordination import _edge_distance_sq
from .civil_geometry import (EPS, CivilError, bounds, label, line_interval, mapping, named, number,
                             positive, require, sequence, xy, xyz)


def cover_profile(terrain, a, b):
    """Trace a straight outer crown segment against every crossed ground triangle."""
    require(terrain is not None,"A terrain model is required to check cover")
    start,end = a[:2],b[:2]
    length = dist(start,end)
    require(length>EPS,"A vertical service needs a separate surface cover check")
    sections = []
    for i in terrain.index.candidates(bounds([start,end])):
        interval = line_interval(terrain.polygons[i],start,end)
        if interval:
            sections.append((*interval,i))
    through = 0.
    lowest = None
    for lo,hi,i in sorted(sections):
        require((lo-through)*length<=1e-7,"Survey gap along service")
        through = max(through,hi)
        for t in (lo,hi):
            point = tuple(x+t*(y-x) for x,y in zip(a,b))
            ground = terrain.planes[i](point)
            value = ground-point[2]
            if lowest is None or value<lowest["cover_m"]:
                lowest = dict(cover_m=value,ground_face=i,fraction=t,chainage_m=t*length,
                              ground_level_m=ground,crown_m=list(point))
    require(lowest and (1-through)*length<=1e-7,"Survey does not cover the whole service")
    return lowest


def _circular(diameter, slope, roughness, flow):
    """Uniform Manning flow in SI, plus the shallow open-channel solution."""
    scale = sqrt(slope)/roughness
    full_area = pi*diameter**2/4
    velocity = (diameter/4)**(2/3)*scale
    capacity = full_area*velocity
    margin = capacity-flow
    normal = speed = None
    if flow==0:
        normal,speed = 0.,0.
    elif flow <= capacity:
        # The rising branch reaches full-flow discharge before 3*pi/2.
        # Avoid the deeper second branch and loss of precision for small angles.
        lo,hi = 0.,1.5*pi
        for _ in range(75):
            theta = (lo+hi)/2
            segment = theta-sin(theta) if theta>.01 else theta**3*(1/6-theta**2/120+theta**4/5040)
            area = diameter**2 * segment/8
            radius = area/(diameter*theta/2)
            discharge = area * radius**(2/3) * scale
            if discharge < flow:
                lo = theta
            else:
                hi = theta
        normal = diameter*sin(theta/4)**2
        speed = flow/area
    return dict(full_capacity_m3_s=capacity,full_velocity_m_s=velocity,peak_m3_s=flow,
                capacity_margin_m3_s=margin,over_full_capacity=margin<0,
                shallow_normal_depth_m=normal,shallow_velocity_m_s=speed)


def _ends(spec, nodes):
    a = label(spec.get("from"),"from")
    b = label(spec.get("to"),"to")
    require(a!=b and a in nodes and b in nodes,"A pipe needs two different known node IDs")
    return a,b


def drainage(spec, frame, terrain=None):
    """Route a uniform Rational Method event over an explicit downhill forest."""
    frame.check_terrain(terrain)
    mapping(spec,"drainage","source intensity_mm_h duration_min response_min nodes catchments outlets "
            "pipes min_cover_m")
    source = label(spec.get("source"),"event and runoff source")
    rain = number(spec.get("intensity_mm_h"),"intensity_mm_h",0,10000)
    duration = positive(spec.get("duration_min"),"duration_min",1000000)
    response = positive(spec.get("response_min"),"response_min",1000000)
    require(duration>=response,"Storm duration must cover the supplied network response time")
    min_cover = number(spec["min_cover_m"],"min_cover_m",0,10000) if "min_cover_m" in spec else None
    nodes = {}
    for key,item in named(spec.get("nodes"),"nodes",1000):
        mapping(item,"drain node","id xy invert_m")
        nodes[key] = xyz([*xy(item.get("xy")),item.get("invert_m")],"node")
    frame.check(nodes.values())
    out = [label(k,"outlet id") for k in sequence(spec.get("outlets"),"outlets",1,1000)]
    require(len(out)==len(set(out)) and set(out)<=nodes.keys(),"Unknown or repeated outlet")
    local = defaultdict(list)
    catchments = {}
    for key,item in named(spec.get("catchments"),"catchments",1000):
        mapping(item,"catchment","id node area_m2 coefficient")
        node = label(item.get("node"),"catchment node")
        require(node in nodes,"Unknown catchment node")
        area = positive(item.get("area_m2"),"area_m2")
        coefficient = number(item.get("coefficient"),"runoff coefficient",0,1)
        flow = coefficient*rain*area/3600000
        local[node].append(flow)
        catchments[key] = dict(node=node,peak_m3_s=flow,
                               rainfall_m3=rain*duration*area/60000,runoff_m3=flow*duration*60)
    require(catchments,"Supply at least one catchment")
    links = {}
    for key,item in named(spec.get("pipes"),"gravity pipes",1000):
        mapping(item,"gravity pipe","id from to diameter_m manning_n wall_thickness_m")
        a,b = _ends(item,nodes)
        require(a not in out and a not in links,"An outlet cannot discharge again and flow splits are unsupported")
        length = dist(nodes[a][:2],nodes[b][:2])
        require(length>EPS,"Gravity pipe has zero plan length")
        fall = nodes[a][2]-nodes[b][2]
        require(fall>0,"Gravity pipe must fall downstream. Check for a loop or adverse grade")
        diameter = number(item.get("diameter_m"),"diameter_m",.001,100)
        roughness = number(item.get("manning_n"),"manning_n",.0001,10)
        wall = number(item.get("wall_thickness_m"),"wall_thickness_m",0,10)
        links[a] = (key,b,length,fall/length,diameter,roughness,wall)
    require(links and set(links)==nodes.keys()-set(out),"Every non-outlet needs exactly one downstream pipe")
    require(set(out)<=set(link[1] for link in links.values()),"Isolated outlet")
    pipes,flows,services = {},{},[]
    # Strict fall makes descending invert order a valid topological order.
    for a in sorted(nodes,key=lambda k:(-nodes[k][2],k)):
        flow = flows[a] = fsum(local[a])
        if a in out:
            continue
        key,b,length,slope,d,n,wall = links[a]
        local[b].append(flow)
        profile = _circular(d,slope,n,flow)
        result = dict(start=a,end=b,plan_length_m=length,slope=slope,**profile)
        crown = [(*nodes[k][:2],nodes[k][2]+d+wall) for k in (a,b)]
        if terrain is not None or min_cover is not None:
            try:
                result["minimum_cover"] = cover_profile(terrain,*crown)
                if min_cover is not None:
                    result["under_cover_limit"] = result["minimum_cover"]["cover_m"]<min_cover-1e-8
            except CivilError as exc:
                result["cover_issue"] = str(exc)
        pipes[key] = result
        services.append(dict(id="drain/"+key,outer_diameter_m=d+2*wall,
                             centreline=[[*nodes[k][:2],nodes[k][2]+d/2] for k in (a,b)]))
    rainfall = fsum(c["rainfall_m3"] for c in catchments.values())
    runoff = fsum(c["runoff_m3"] for c in catchments.values())
    total = fsum(flows[k] for k in out)
    residual = total*duration*60-runoff
    require(abs(residual)<=max(1e-9,runoff*1e-10),"Drainage water balance failed")
    return dict(source=source,catchments=catchments,pipes=pipes,services=services,
                outlet_peak_m3_s={k:flows[k] for k in out},total_peak_m3_s=total,
                rainfall_m3=rainfall,runoff_m3=runoff,unrouted_losses_m3=rainfall-runoff,
                volume_residual_m3=residual,
                capacity_flags=[k for k,p in pipes.items() if p["over_full_capacity"]],
                cover_flags=[k for k,p in pipes.items() if p.get("under_cover_limit")],
                assumptions=["Steady uniform rainfall on distinct declared catchments.",
                             "The supplied response time must include travel to outlets.",
                             "All demanded flow continues downstream, even across flagged pipes.",
                             "No routing delays, storage, inlet losses, backwater or surcharge simulation.",
                             "Cover uses a vertical diameter and crown wall allowance."])


def utilities(spec,frame,terrain=None,drains=None):
    frame.check_terrain(terrain)
    mapping(spec,"utilities","services clearance_m min_cover_m include_drainage")
    clearance = number(spec.get("clearance_m"),"clearance_m",0,10000)
    min_cover = number(spec["min_cover_m"],"min_cover_m",0,10000) if "min_cover_m" in spec else None
    include = spec.get("include_drainage",False)
    require(type(include) is bool,"include_drainage must be a boolean")
    inputs = list(sequence(spec.get("services"),"services",1,100))
    connected = {}
    if include:
        require(drains is not None,"A calculated drainage network is required")
        inputs.extend(drains["services"])
        connected = {"drain/"+k:{p["start"],p["end"]} for k,p in drains["pipes"].items()}
    services,cover = {},{}
    total_segments = 0
    for key,item in named(inputs,"services",200):
        mapping(item,"service","id centreline outer_diameter_m")
        line = [xyz(p,"service centreline") for p in sequence(item.get("centreline"),"centreline",2,1000)]
        frame.check(line)
        require(all(dist(a,b)>EPS for a,b in zip(line,line[1:])),"Zero length utility segment")
        radius = positive(item.get("outer_diameter_m"),"outer_diameter_m",120)/2
        services[key] = (line,radius)
        total_segments += len(line)-1
        require(total_segments<=1500,"Reduce utility segments for pairwise clearance checks")
        if terrain is not None or min_cover is not None:
            crown = [(x,y,z+radius) for x,y,z in line]
            try:
                record = min((dict(segment=i,**cover_profile(terrain,a,b))
                              for i,(a,b) in enumerate(zip(crown,crown[1:]))),key=lambda r:r["cover_m"])
                if min_cover is not None:
                    record["under_cover_limit"] = record["cover_m"]<min_cover-1e-8
                cover[key] = record
            except CivilError as exc:
                cover[key] = dict(cover_issue=str(exc))
    checks,connections = [],[]
    for (a,(line,r1)),(b,(other,r2)) in combinations(services.items(),2):
        common = connected.get(a,set()) & connected.get(b,set())
        if common:
            connections.append(dict(first=a,second=b,nodes=sorted(common)))
            continue
        sq,i,j = min((_edge_distance_sq(p,q,r,s),i,j)
                     for i,(p,q) in enumerate(zip(line,line[1:]))
                     for j,(r,s) in enumerate(zip(other,other[1:])))
        gap = sqrt(max(0,sq))-r1-r2
        state = "clash" if gap < -EPS else "shortfall" if gap < clearance-EPS else "clear"
        checks.append(dict(first=a,second=b,segments=[i,j],surface_gap_m=gap,
                           required_m=clearance,classification=state))
    return dict(checks=checks,cover=cover,declared_drain_connections=connections,
                clash_count=sum(r["classification"]=="clash" for r in checks),
                shortfall_count=sum(r["classification"]=="shortfall" for r in checks),
                assumptions=["Straight segments with circular outer envelopes and rounded end caps.",
                             "Only drain pairs sharing a declared node are excluded.",
                             "No fittings, supports, bedding, access zones or self-clash checks."])


_POWER = 1.852


@dataclass(frozen=True)
class _Link:
    a: str
    b: str
    resistance: float
    exponent: float
    diameter: float = 0.
    minor: float = 0.
    shutoff: float = 0.
    rated: float = 0.
    limit: float = 0.

    def headloss(self,q):
        return self.resistance*q*abs(q)**(self.exponent-1)+self.minor*q*abs(q)-self.shutoff


def _pump(item,nodes):
    mapping(item,"pressure pump","id from to curve_l_s_m")
    a,b=_ends(item,nodes)
    points=[]
    for pair in sequence(item.get("curve_l_s_m"),"pump curve",1,3):
        q,h=sequence(pair,"pump duty point",2,2)
        points.append((number(q,"pump flow L/s",0,1e6)/1000,number(h,"pump gain m",0,12000)))
    require(len(points) in (1,3),"Use one rated point or three pump curve points")
    if len(points)==1:
        # EPANET 2.2 single-point power curve convention.
        q,h=points[0]
        points=[(0.,1.33334*h),(q,h),(2*q,0.)]
    (q0,h0),(q1,h1),(q2,h2)=points
    require(q0==0 and 1e-8<=q1<q2 and h0>h1>h2 and q2-q1>=1e-9 and h0-h1>=1e-8,
            "Supply a falling pump curve from zero flow with distinct points")
    exponent=log((h0-h2)/(h0-h1))/log(q2/q1)
    require(.999999999<=exponent<=5.000000001,"Pump curve exponent outside supported range 1 to 5")
    exponent=min(5.,max(1.,exponent))
    return _Link(a,b,(h0-h1)/q1**exponent,exponent,shutoff=h0,rated=q1,limit=q2)


def _tree(root,fixed,demand,links,order,parent):
    """Direct demand accumulation and energy propagation in a rooted tree."""
    outgoing = defaultdict(float,demand)
    flows = {}
    for node in reversed(order[1:]):
        prior,key = parent[node]
        flows[key] = outgoing[node] if links[key].a==prior else -outgoing[node]
        outgoing[prior] += outgoing[node]
    heads = {root:fixed[root]}
    for node in order[1:]:
        prior,key = parent[node]
        link=links[key]
        heads[node] = heads[prior]-link.headloss(flows[key])*(1 if link.a==prior else -1)
    return flows,heads,dict(method="tree accumulation",iterations=1)


def _gradient(fixed,demand,links):
    """Mixed head-flow Newton method with diagonal link derivatives."""
    try:
        import numpy as np
        from .analysis import AnalysisError, _solve
    except ImportError as exc:
        raise CivilError("Use the project's local NumPy environment for looped pressure networks") from exc
    free = {key:i for i,key in enumerate(demand)}
    base = next(iter(fixed.values()))
    incidence = np.zeros((len(free),len(links)))
    offset = np.zeros(len(links))
    resistance = np.array([row.resistance for row in links.values()])
    exponent = np.array([row.exponent for row in links.values()])
    minor = np.array([row.minor for row in links.values()])
    shutoff = np.array([row.shutoff for row in links.values()])
    withdrawals = np.array(list(demand.values()),dtype=float)
    for i,row in enumerate(links.values()):
        for key,sign in ((row.a,1),(row.b,-1)):
            if key in fixed:
                offset[i] += sign*(fixed[key]-base)
            else:
                incidence[free[key],i] = sign
    start = max(1e-5,float(withdrawals.sum())/len(links))
    flow = np.array([row.rated or start for row in links.values()])

    def loss_at(q):
        # Continue the pump curve monotonically for trial steps only. The
        # converged point must be forward and within the declared flow range.
        return resistance*q*np.abs(q)**(exponent-1)+minor*q*np.abs(q)-shutoff

    for iteration in range(1,101):
        # Use a nonzero derivative near zero only when forming the step.
        # Test residuals against the unmodified hydraulic equations.
        loss = loss_at(flow)
        gradient = exponent*resistance*np.maximum(np.abs(flow),1e-8)**(exponent-1)+2*minor*np.abs(flow)
        weighted = incidence/gradient
        matrix = weighted @ incidence.T
        rhs = -withdrawals - incidence @ (flow+(offset-loss)/gradient)
        require(np.isfinite(matrix).all() and np.isfinite(rhs).all(),"Non-finite hydraulic iteration")
        try:
            head,condition = _solve(matrix,rhs)
        except (AnalysisError,np.linalg.LinAlgError) as exc:
            raise CivilError("Singular or ill-conditioned pressure network") from exc
        delta = offset + incidence.T @ head
        change = (delta-loss)/gradient
        flow += change
        residual = loss_at(flow)-delta
        continuity = incidence @ flow + withdrawals
        if (np.max(np.abs(change)) <= 1e-9 and np.max(np.abs(residual))<=1e-8
                and np.max(np.abs(continuity),initial=0.)<=1e-9):
            flows = {k:float(q) for k,q in zip(links,flow)}
            heads = fixed | {k:float(head[i])+base for k,i in free.items()}
            return flows,heads,dict(method="global gradient",iterations=iteration,
                                    scaled_matrix_condition=condition,derivative_floor_m3_s=1e-8)
    raise CivilError("Pressure network failed to converge within 100 iterations")


def pressure(spec):
    """Steady demand-driven pipe network with fixed heads and water friction."""
    mapping(spec,"hydraulics","source nodes pipes pumps basis")
    source = label(spec.get("source"),"head, demand and friction source")
    basis=spec.get("basis","SI")
    require(basis in ("SI","EPANET-2.2"),"Choose SI or EPANET-2.2 for the loss formula")
    factor=10.67 if basis=="SI" else 4.727*.3048**(4.871-3*_POWER)
    fixed,demand,elevation = {},{},{}
    for key,item in named(spec.get("nodes"),"pressure nodes",200):
        if "head_m" in item:
            mapping(item,"fixed head","id head_m")
            fixed[key] = number(item["head_m"],"head_m",-12000,12000)
        else:
            mapping(item,"pressure node","id elevation_m demand_l_s")
            demand[key] = number(item.get("demand_l_s"),"demand_l_s",0,1000000)/1000
            elevation[key] = number(item.get("elevation_m"),"elevation_m",-12000,12000)
    require(fixed,"Supply at least one fixed head")
    nodes = set(fixed)|set(demand)
    links,adj = {},defaultdict(list)
    for key,item in named(spec.get("pipes",[]),"pressure pipes",1000):
        mapping(item,"pressure pipe","id from to diameter_m length_m hazen_williams_c minor_loss_k")
        a,b = _ends(item,nodes)
        length = number(item.get("length_m"),"length_m",.001,1000000)
        d = number(item.get("diameter_m"),"diameter_m",.001,100)
        c = number(item.get("hazen_williams_c"),"Hazen-Williams C",1,200)
        k=number(item.get("minor_loss_k",0),"minor loss K",0,1e5)
        minor=k*(8/(9.80665*pi**2) if basis=="SI" else .02517/.3048)/d**4
        links[key] = _Link(a,b,factor*length/(c**_POWER*d**4.871),_POWER,d,minor)
    for key,item in named(spec.get("pumps",[]),"pressure pumps",100):
        require(key not in links,"Pipe and pump IDs must be distinct")
        links[key]=_pump(item,nodes)
    for key,link in links.items():
        a,b=link.a,link.b
        adj[a].append((b,key))
        adj[b].append((a,key))
    require(links,"Supply pressure pipes or pumps")
    root = next(iter(fixed))
    order = [root]
    parent = {root:None}
    for a in order:
        for b,key in adj[a]:
            if b not in parent:
                order.append(b)
                parent[b] = (a,key)
    require(len(order)==len(nodes),"Pressure network contains disconnected nodes")
    if len(links)==len(nodes)-1 and len(fixed)==1:
        flows,heads,solver = _tree(root,fixed,demand,links,order,parent)
    else:
        flows,heads,solver = _gradient(fixed,demand,links)
    balance = defaultdict(list)
    pipes,pumps = {},{}
    for key,link in links.items():
        a,b,d=link.a,link.b,link.diameter
        flow = flows[key]
        loss = link.headloss(flow)
        balance[a].append(flow)
        balance[b].append(-flow)
        result=dict(start=a,end=b,flow_l_s=flow*1000,head_loss_m=loss,
                    energy_residual_m=heads[a]-heads[b]-loss)
        if d:
            pipes[key]=dict(result,velocity_m_s=flow*4/(pi*d*d),minor_loss_m=link.minor*flow*abs(flow))
        else:
            require(0<flow<=link.limit+1e-12 and loss<-1e-9,
                    f"Pump {key} requires forward flow within the supplied curve and positive gain")
            pumps[key]=dict(result,head_gain_m=-loss,shutoff_head_m=link.shutoff,
                            power_exponent=link.exponent,hydraulic_power_kW=-9.80665*flow*loss)
    supplies = {k:fsum(balance[k]) for k in fixed}
    total_residual = fsum(supplies.values())-fsum(demand.values())
    max_mass = max([abs(total_residual)]+[abs(fsum(balance[k])+demand[k]) for k in demand])
    max_energy = max(abs(p["energy_residual_m"]) for p in (pipes|pumps).values())
    require(max_mass<=1e-8 and max_energy<=1e-7,"Pressure network residuals exceed numerical tolerance")
    pressure_heads = {k:heads[k]-elevation[k] for k in demand}
    return dict(source=source,solver=solver,pipes=pipes,pumps=pumps,heads_m=heads,pressure_heads_m=pressure_heads,
                basis=basis,hazen_williams_factor_si=factor,
                negative_pressure_nodes=[k for k,h in pressure_heads.items() if h<0],
                fixed_head_supply_l_s={k:q*1000 for k,q in supplies.items()},
                max_energy_residual_m=max_energy,max_mass_residual_m3_s=max_mass,
                assumptions=["Steady demand-driven water network with supplied fixed heads.",
                             "Hazen-Williams friction and explicit minor loss K values. Check applicability.",
                             "Pump power uses 1000 kg/m³ and 9.80665 m/s². No motor or pump efficiency.",
                             "No speed changes, valves, transients, quality or pressure-dependent demand.",
                             "Negative pressure means the prescribed demands may not be achievable."])
