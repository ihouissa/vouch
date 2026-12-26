"""End-of-day storage and site reservations tied to a checked IFC4 programme."""
from dataclasses import dataclass
from datetime import date,timedelta
from math import fsum
import re

from ._assembly_exchange import _index,move_assembly
from ._bcf import _stamp
from ._coordination import _lengths
from ._exchange_geometry import solid
from ._ifc_civil import _property
from ._installation_ifc import read_installation_ifc
from ._stock_common import _keys
from ._work_cost_data import _day,label

_SCOPE = ("End-of-day geometry study. Check separate stored groups, site reservations and installed products. "
          "No movement paths, erection sequence approval, site access, safety distance or stability assessment.")
_ROLES = ("access","exclusion","equipment","temporary")
_DIGEST = re.compile("[0-9a-f]{64}")


def _offset(day,n):
    try:
        return (date.fromisoformat(day)+timedelta(days=n)).isoformat()
    except OverflowError as error:
        raise ValueError("Site reservation exceeds the date range") from error


def _when(spec,tasks):
    if isinstance(spec,str):
        return _day(spec)
    _keys(spec,"activity","event","offset_days")
    key,event,offset = label(spec["activity"]),spec["event"],spec["offset_days"]
    if key not in tasks or event not in ("start","end") or type(offset) is not int or abs(offset)>36500:
        raise ValueError("Choose a known installation activity, start or end, and a calendar day offset")
    return _offset(tasks[key][event],offset)


def _envelope(row,tasks,storeys,source):
    _keys(row,"id","role","storey","origin","axes","size","begin","until")
    key,role = label(row["id"]),row["role"]
    if role not in _ROLES or label(row["storey"]) not in storeys:
        raise ValueError("Choose a known reservation role and storey")
    begin,until = (_when(row[k],tasks) for k in ("begin","until"))
    if begin>=until:
        raise ValueError(f"{key}: a reservation must end after its first day")
    fields = dict(Role=role,FirstDay=begin,EndExclusive=until,Source=source)
    element = {k:row[k] for k in ("id","storey","origin","axes","size")}
    element.update(type="reservation_"+role,material="Reserved space",sources=[source],
                   property_sets={"Study_Reservation":{k:_property(v) for k,v in fields.items()}},
                   source_model="access" if role=="access" else "reservation/"+key)
    solid(element)
    return dict(begin=begin,until=until,role=role,element=element)


def _stage(row,model,bodies,groups,tasks,targets,source):
    _keys(row,"assembly","origin","axes","arrive")
    key = label(row["assembly"])
    if key not in groups or key not in targets:
        raise ValueError(f"{key}: store only an explicitly assigned assembly target")
    task = targets[key]
    arrive,release = _when(row["arrive"],tasks),tasks[task]["end"]
    if arrive>=release:
        raise ValueError(f"{key}: arrival must precede installation visibility")
    # Move the subtree once. The wider frame can be partially visible, so no
    # placement change is applied to a parent outside this subtree.
    names = set()
    def descend(name):
        names.add(name)
        for member in groups[name].element["members"]:
            if member in groups:
                descend(member)
    descend(key)
    elements = [bodies[k].element for k in groups[key].leaves]
    branch = dict(elements=elements,assemblies=[groups[k].element for k in sorted(names)],storeys=model["storeys"])
    moved = move_assembly(branch,key,dict(origin=row["origin"],axes=row["axes"]),source)
    products = {item["id"]:dict(item,source_model="delivery/"+key) for item in moved["elements"]}
    parents = {item["id"]:item for item in moved["assemblies"]}
    return dict(arrive=arrive,release=release,activity=task,elements=products,assemblies=parents,
                volume_m3=fsum(bodies[k].volume for k in products))


@dataclass
class Laydown:
    programme: dict
    groups: dict
    stages: dict
    reservations: dict
    sources: dict
    settings: dict
    dates: list

    def at(self,day):
        """A product has at most one site location. Do not invent links across locations."""
        day = _day(day)
        if not self.dates[0]<=day<self.dates[-1]:
            raise ValueError("Choose an end-of-day date within the site study")
        base = self.programme["model"]
        outcomes = self.programme["timeline"]["products"]
        present = {p["id"]:dict(p,source_model="installed")
                   for p in base["elements"] if outcomes[p["id"]]["visible"]<=day}
        installed = len(present)
        groups = {}
        active = []
        for key,stage in sorted(self.stages.items()):
            if stage["arrive"]<=day<stage["release"]:
                if present.keys()&stage["elements"].keys():
                    raise ValueError("A product cannot occupy two locations in one state")
                active.append(key)
                present.update(stage["elements"])
                groups.update(stage["assemblies"])
        for key,when in self.programme["timeline"]["assemblies"].items():
            if when["all_visible"]<=day:
                groups[key] = self.groups[key].element
        material = len(present)
        zones = []
        for key,entry in sorted(self.reservations.items()):
            if entry["begin"]<=day<entry["until"]:
                zones.append(key)
                present[key] = entry["element"]
        links = []
        for link in base.get("connections",[]):
            a,b = present.get(link["from"]),present.get(link["to"])
            if a and b and a["source_model"]==b["source_model"]:
                links.append(link)
        elements = [present[k] for k in sorted(present)]
        model = {k:base[k] for k in ("project_id","ifc_project_guid","site","building","storeys","map_conversion") if k in base}
        model.update(elements=elements,assemblies=[groups[k] for k in sorted(groups)],connections=links,
                     review_required=True,issue_allowed=False,warnings=[_SCOPE])
        used = {p["ifc_type_guid"] for p in elements if "ifc_type_guid" in p}
        if used:
            model["ifc_types"] = {k:base["ifc_types"][k] for k in sorted(used)}
        summary = dict(day=day,visible_products=installed,stored_products=material-installed,deliveries=active,
                       stored_volume_m3=fsum(self.stages[k]["volume_m3"] for k in active),reservations=zones,
                       groups=len(groups),same_location_links=len(links))
        return model,summary


def laydown(data,specification):
    s = specification
    _keys(s,"revision","source","author","created_at","installation_sha256","clearance_m","deliveries","reservations")
    for key in ("revision","source","author"):
        label(s[key])
    _stamp(s["created_at"])
    _,clearance = _lengths(0.,s["clearance_m"])
    if not isinstance(s["installation_sha256"],str) or not _DIGEST.fullmatch(s["installation_sha256"]):
        raise ValueError("Supply the installation IFC SHA-256 digest")
    for key in ("deliveries","reservations"):
        if not isinstance(s[key],list) or len(s[key])>256:
            raise ValueError(f"Supply a list with up to 256 {key}")
    if not s["deliveries"] and not s["reservations"]:
        raise ValueError("The site study requires a delivery or a reservation")
    programme = read_installation_ifc(data,expected_sha256=s["installation_sha256"])
    model = programme["model"]
    bodies,groups,_ = _index(model)
    if any(body.element["type"]=="space" for body in bodies.values()):
        raise ValueError("The site study requires a physical assembly model without room containment")
    tasks = {t["id"]:t for t in programme["programme"]["tasks"]}
    targets = {k:t["id"] for t in tasks.values() for k in t["targets"]}
    events = {t["end"] for t in tasks.values()}
    events.update((_offset(max(events),1),programme["programme"]["calendar"]["start"]))
    stages,source,zones = {},{},{}
    for row in s["deliveries"]:
        stage = _stage(row,model,bodies,groups,tasks,targets,s["source"])
        key = row["assembly"]
        if key in stages:
            raise ValueError(f"{key}: repeated delivery")
        stages[key] = stage
        events.add(stage["arrive"])
        source.update({k:key for k in stage["elements"]})
    products = programme["timeline"]["products"]
    for key,body in bodies.items():
        for cut in body.voids:
            fill = cut.item.get("filling")
            if fill and (source.get(key)!=source.get(fill) or products[key]["visible"]!=products[fill]["visible"]):
                raise ValueError(f"{key}: the host and its fill must share a location and release")
    reserved = bodies.keys()|groups.keys()|{cut.id for body in bodies.values() for cut in body.voids}
    storeys = {level["id"] for level in model["storeys"]}
    for row in s["reservations"]:
        entry = _envelope(row,tasks,storeys,s["source"])
        key = row["id"]
        if key in zones or key in reserved:
            raise ValueError(f"{key}: repeated reservation or occupied product ID")
        zones[key] = entry
        events.update((entry["begin"],entry["until"]))
    if (len(events)-1)*(len(bodies)+len(zones))>150000:
        raise ValueError("Select a smaller site model or fewer event dates")
    settings = {k:s[k] for k in ("revision","source","author","created_at","installation_sha256")}
    settings.update(clearance_m=clearance,review_required=True,issue_allowed=False,scope=_SCOPE,
                    installation_revision=programme["specification"]["revision"])
    return Laydown(programme,groups,stages,zones,source,settings,sorted(events))
