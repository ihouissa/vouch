"""Geometric station alternatives for a dated warehouse study. No crane or lift selection."""
from dataclasses import dataclass
from math import dist,hypot

from ._crane_geometry import Box,ZERO,disc_hits,minus,radial_limits,sphere_hits,sweep
from ._exchange_geometry import number,solid,transform,vector
from ._ifc_facilities import relative
from ._laydown import Laydown,_offset,laydown
from ._stock_common import _hash,_keys
from ._work_cost_data import label

SCOPE = ("Synthetic geometric envelopes at alternative stationary locations. The trial assumes one group "
         "moves at a time. It omits load capacity, rigging, ground, weather, utilities, people, control "
         "systems, adjacent routes and movement dynamics. No operating, lifting, engineering or site approval.")


def _range(value):
    lower,upper = vector(value,2)
    if not lower<upper:
        raise ValueError("Expected an increasing pair of geometric limits")
    return lower,upper


@dataclass
class Station:
    id: str
    pivot: tuple
    radius: tuple
    hook_z: tuple
    tip: float
    tail: float
    width: float
    depth: float
    parts: dict

    @property
    def disc(self):
        return hypot(max(self.tip,self.tail),self.width/2)

    @property
    def soffit(self):
        return self.pivot[2]-self.depth/2

    def reach(self,move):
        values = radial_limits(self.pivot,move.pick,move.place)
        low = min(move.pick[2],move.place[2])+move.head
        high = move.upper1[2]+move.head
        checks = dict(inner_limit=values["min_radius_m"]-self.radius[0],
                      outer_limit=self.radius[1]-values["max_radius_m"],
                      hook_lower_limit=low-self.hook_z[0],hook_upper_limit=self.hook_z[1]-high,
                      arm_underside=self.soffit-max(high,move.upper1[2]+move.top),
                      hook_above_envelope=move.head-move.top)
        return dict(station=self.id,assembly=move.id,**values,min_hook_elevation_m=low,max_hook_elevation_m=high,
                    margins_m=checks,outside=sorted(k for k,v in checks.items() if v< -1.e-9),
                    on_limit=sorted(k for k,v in checks.items() if abs(v)<=1.e-9))


def _station(row):
    _keys(row,"id","base_center_m","base_size_m","mast_width_m","arm_level_m","arm_width_m",
          "arm_depth_m","tip_m","tail_m","reach_m","hook_levels_m")
    key = label(row["id"])
    x,y,z = vector(row["base_center_m"])
    dx,dy,dz = vector(row["base_size_m"])
    width,level,arm,depth,tip,tail = (number(row[name]) for name in ("mast_width_m","arm_level_m",
                                             "arm_width_m","arm_depth_m","tip_m","tail_m"))
    reach,hook = map(_range,(row["reach_m"],row["hook_levels_m"]))
    sizes = (dx,dy,dz,width,arm,depth,tip,tail,level-z-dz)
    if (min(sizes)<1.e-4 or max(sizes)>1.e4 or width>min(dx,dy) or reach[0]<=0. or reach[1]>tip
            or max(map(abs,(x,y,z,level)))>1.e7 or not z<=hook[0]<hook[1]<=level-depth/2):
        raise ValueError(f"{key}: invalid geometric station bounds")
    parts = {"base":Box((x,y,z+dz/2),(dx/2,dy/2,dz/2)),
             "mast":Box((x,y,(z+dz+level)/2),(width/2,width/2,(level-z-dz)/2))}
    return Station(key,(x,y,level),reach,hook,tip,tail,arm,depth,parts)


@dataclass
class Motion:
    id: str
    day: str
    activity: str
    local: tuple
    pick: tuple
    place: tuple
    upper1: tuple
    upper2: tuple
    head: float
    top: float
    sphere: float | None
    phases: dict

    def line(self,station):
        """Vertical hook line in an idealised translation. No allowance for swing or rigging."""
        def span(p):
            low,high = sorted((p[2]+self.head,station.soffit))
            return Box((*p[:2],(high+low)/2),(0.,0.,(high-low)/2))
        # Include each endpoint of vertical travel. The longer vertical line
        # contains the shorter one unless the hook crosses the arm level.
        for phase,p in (("pick_line",self.pick),("set_line",self.place)):
            yield phase,span(p),ZERO
        yield "transfer_line",span(self.upper1),minus(self.upper2,self.upper1)

    def info(self):
        return dict(assembly=self.id,day=self.day,activity=self.activity,reference_m=self.local,
                    route_m=[self.pick,self.upper1,self.upper2,self.place],head_m=self.head,
                    upper_extent_m=self.top,turn_sphere_m=self.sphere,products=sorted(self.phases["lift"][0]))


def _motion(row,site,bodies):
    _keys(row,"assembly","reference_m","transit_level_m","head_m")
    key = label(row["assembly"])
    stage = site.stages.get(key)
    if not stage:
        raise ValueError(f"{key}: select an assembly with a documented storage position")
    a,b = stage["assemblies"][key],site.groups[key].element
    before = {uid:Box.body(solid(item)) for uid,item in stage["elements"].items()}
    after = {uid:bodies[uid] for uid in before}
    reference = vector(row["reference_m"])
    local = [relative(a,p,())[0] for box in before.values() for p in box.corners]
    if any(not min(v)-1.e-8<=x<=max(v)+1.e-8 for x,v in zip(reference,zip(*local))):
        raise ValueError(f"{key}: the marker must lie inside the local group bounds")
    pick,place = (transform(t["origin"],t["axes"],reference) for t in (a,b))
    high,head = map(number,(row["transit_level_m"],row["head_m"]))
    if (max(pick[2],place[2])>=high or abs(high)>1.e7 or not 0.<head<=1.e4
            or dist(pick[:2],place[:2])<1.e-6):
        raise ValueError(f"{key}: supply a positive hook offset and a level above two distinct plan locations")
    u,v = (*pick[:2],high),(*place[:2],high)
    turning = any(tuple(x)!=tuple(y) for x,y in zip(a["axes"],b["axes"]))
    corners = [(p,ref) for boxes,ref in ((before,pick),(after,place)) for box in boxes.values() for p in box.corners]
    sphere = max(dist(p,ref) for p,ref in corners) if turning else None
    top = sphere or max(p[2]-ref[2] for p,ref in corners)
    def shift(offset):
        return {k:box.translated(offset) for k,box in after.items()}
    phases = {"lift":(before,minus(u,pick)),"transfer":(shift(minus(u,place)),minus(v,u)),
              "lower":(shift(minus(v,place)),minus(place,v))}
    return Motion(key,stage["release"],stage["activity"],reference,pick,place,u,v,head,top,sphere,phases)


@dataclass
class Obstacle:
    id: str
    role: str
    begin: str
    until: str
    box: Box

    def present(self,day):
        return self.begin<=day<self.until


def _obstacles(site,bodies):
    outcomes = site.programme["timeline"]["products"]
    for key,box in bodies.items():
        yield Obstacle(key,"installed",outcomes[key]["visible"],site.dates[-1],box)
    for uid,stage in site.stages.items():
        for key,item in stage["elements"].items():
            yield Obstacle(key,"delivery/"+uid,stage["arrive"],stage["release"],Box.body(solid(item)))
    for key,entry in site.reservations.items():
        yield Obstacle(key,entry["role"],entry["begin"],entry["until"],Box.body(solid(entry["element"])))


def _indexed(rows,limit,name,read):
    if not isinstance(rows,list) or not 1<=len(rows)<=limit:
        raise ValueError(f"Supply one to {limit} {name}")
    entries = [read(row) for row in rows]
    if len({obj.id for obj in entries})!=len(rows):
        raise ValueError(f"Repeated {name} ID")
    return {obj.id:obj for obj in sorted(entries,key=lambda obj:obj.id)}


@dataclass
class Study:
    site: Laydown
    stations: dict
    moves: dict
    obstacles: list
    buffer: float
    settings: dict


def study(data,layout,spec):
    _keys(spec,"revision","source","site_sha256","buffer_m","stations","moves")
    if spec["site_sha256"]!=_hash(layout):
        raise ValueError("The selected site revision differs from the crane study")
    site = laydown(data,layout)
    pad = number(spec["buffer_m"])
    if not 0.<=pad<=100.:
        raise ValueError("Expected a nonnegative review buffer up to 100 m")
    stations = _indexed(spec["stations"],16,"stations",_station)
    reserved = {"Study-crane-"+part for part in ("base","mast","arm")}
    occupied = site.groups.keys()|site.reservations.keys()
    bodies = {}
    for element in site.programme["model"]["elements"]:
        body = solid(element)
        bodies[body.id] = Box.body(body)
        occupied.add(body.id)
        occupied.update(cut.id for cut in body.voids)
    if reserved & occupied:
        raise ValueError("A site product uses a reserved crane display ID")
    moves = _indexed(spec["moves"],128,"moves",lambda row:_motion(row,site,bodies))
    obstacles = list(_obstacles(site,bodies))
    settings = dict(revision=label(spec["revision"]),source=label(spec["source"]),buffer_m=pad,
                    site_sha256=spec["site_sha256"],site_revision=site.settings["revision"],
                    installation_sha256=site.settings["installation_sha256"],scope=SCOPE,
                    selected_moves=len(moves),unselected_deliveries=sorted(site.stages.keys()-moves.keys()),
                    alternatives=len(stations),review_required=True,issue_allowed=False)
    return Study(site,stations,moves,obstacles,pad,settings)


def _station_obstructions(station,obstacles,buffer):
    """Each alternative is considered present for the entire site study."""
    for obj in obstacles:
        hits = [name for name,box in station.parts.items() if sweep(box,ZERO,obj.box,buffer) is not None]
        if disc_hits(station.pivot,station.disc,station.depth,obj.box,buffer):
            hits.append("rotation_disc")
        for component in hits:
            yield dict(station=station.id,component=component,obstacle=obj.id,role=obj.role,
                       begin=obj.begin,until=obj.until)


def _load_contacts(move,fixed,buffer,station=None):
    for obj,period in fixed:
        base = dict(station=station,assembly=move.id,day=move.day,obstacle=obj.id,role=obj.role,present=period)
        for phase,(boxes,delta) in move.phases.items():
            for key,box in boxes.items():
                interval = sweep(box,delta,obj.box,buffer)
                if interval is not None:
                    yield dict(base,phase=phase,product=key,enter=interval[0],leave=interval[1])
        if move.sphere and sphere_hits(move.upper1,move.sphere,obj.box,buffer):
            yield dict(base,phase="turn_envelope",product=None,enter=None,leave=None)


def _line_contacts(station,move,fixed,buffer):
    for phase,line,delta in move.line(station):
        for obj,period in fixed:
            interval = sweep(line,delta,obj.box,buffer)
            if interval is not None:
                yield dict(station=station.id,assembly=move.id,day=move.day,obstacle=obj.id,role=obj.role,
                           present=period,phase=phase,product=None,enter=interval[0],leave=interval[1])


def _active(move,obstacles):
    before = _offset(move.day,-1)
    moving = move.phases["lift"][0]
    for obj in obstacles:
        if obj.id in moving:
            continue
        previous,current = obj.present(before),obj.present(move.day)
        if previous or current:
            yield obj,"both" if previous and current else "previous" if previous else "release"


def assess(trial):
    """One conservative overlap screen. Leave every possible contact open for review."""
    reserve,travel,checks = [],[],[]
    count = len(trial.stations)*len(trial.obstacles)*3
    def append(output,rows):
        for row in rows:
            if len(output)>=20000:
                raise ValueError("Too many possible crane contacts. Select a smaller study")
            output.append(row)

    for crane in trial.stations.values():
        append(reserve,_station_obstructions(crane,trial.obstacles,trial.buffer))
    for move in trial.moves.values():
        fixed = list(_active(move,trial.obstacles))
        n = len(move.phases["lift"][0])*3+int(move.sphere is not None)
        count += n*len(fixed)+(2*n+3*(len(fixed)+2))*len(trial.stations)
        if count>2_000_000:
            raise ValueError("Too many crane envelope comparisons. Select fewer groups or stations")
        start = len(travel)
        append(travel,_load_contacts(move,fixed,trial.buffer))
        shared = len(travel)-start
        for crane in trial.stations.values():
            own = [(Obstacle(key,"station",trial.site.dates[0],trial.site.dates[-1],box),"station")
                   for key,box in crane.parts.items()]
            start = len(travel)
            append(travel,_load_contacts(move,own,trial.buffer,crane.id))
            append(travel,_line_contacts(crane,move,[*own,*fixed],trial.buffer))
            checks.append(dict(crane.reach(move),day=move.day,site_bounds=len(fixed),
                               load_contacts=shared,station_or_line_contacts=len(travel)-start))

    summary = {}
    for key in trial.stations:
        measures = [row for row in checks if row["station"]==key]
        summary[key] = dict(outside_limits=sum(bool(row["outside"]) for row in measures),
                            on_limits=sum(bool(row["on_limit"]) for row in measures),
                            static_contacts=sum(row["station"]==key for row in reserve),
                            station_or_line_contacts=sum(row["station_or_line_contacts"] for row in measures),
                            common_load_contacts=sum(row["load_contacts"] for row in measures))
    return dict(summary=summary,moves=[m.info() for m in trial.moves.values()],bounds_checked=count,
                checks=checks,static_contacts=reserve,motion_contacts=travel)
