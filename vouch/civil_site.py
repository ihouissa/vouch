"""Parcel selection, bounded development options and terrain-aware height checks.

Rule values are supplied project criteria. No automatic legal applicability,
survey authority, market valuation or regulatory approval is implied.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from itertools import product
from math import ceil, floor, fsum, prod

from . import civil_apartments as apartments
from .civil_geometry import (EPS, CivilError, Plane, area, assert_area, clip, count, cross,
                             integral, label, mapping, named, number, pairs, positive, require,
                             ring, sequence, side, split, partition)
from .civil_layout import Candidate,conflict,layouts,pack
from .civil_parcel import outside as _outside, screen, select, setback
from .civil_terrain import MGA
from .standards import JURISDICTIONS, RuleError, _day


def _date(value):
    try:
        return _day(value)
    except RuleError as exc:
        raise CivilError("Record a date in YYYY-MM-DD format") from exc


def _criteria(raw,parcel):
    mapping(raw,"rules","id source revision as_of zone setbacks_m coverage_ratio max_height_m "
            "max_floor_area_ratio recession clearance_m corner_tolerance_m")
    for key in ("id","source","revision","zone"):
        label(raw.get(key),"rules "+key)
    _date(raw.get("as_of"))
    require(raw["zone"]==parcel.zone,"Rules do not match the selected parcel zone")
    height = positive(raw.get("max_height_m"),"max_height_m",2000)
    coverage = number(raw.get("coverage_ratio"),"coverage_ratio",0,1)
    far = (number(raw["max_floor_area_ratio"],"max_floor_area_ratio",0,200)
           if "max_floor_area_ratio" in raw else None)
    boundary=parcel.parts[0][0]
    caps = [("height",Plane(boundary[0],height))]
    if "clearance_m" in raw:
        return setback(parcel,raw)|dict(coverage=coverage,far=far,caps=caps)
    require("corner_tolerance_m" not in raw,"A corner tolerance requires a uniform boundary clearance")
    require(len(parcel.parts)==1 and len(parcel.parts[0])==1 and
            all(cross(boundary[i-1],a,b)>0 for i,(a,b) in enumerate(pairs(boundary))),
            "Edge setbacks need one convex parcel. Supply a clearance rule for this boundary")
    n = len(boundary)
    offsets = [number(v,"setback",0,10000) for v in sequence(raw.get("setbacks_m"),"setbacks_m",n,n)]
    clockwise = parcel.clockwise
    # Keep each setback attached to its input edge even where ring() reversed it.
    fields = {}
    horizontal = boundary
    for i,(a,b) in enumerate(pairs(boundary)):
        edge = n-i-1 if clockwise else i
        fields[edge] = side(a,b)
        horizontal,_ = split(horizontal,lambda p:fields[edge](p)-offsets[edge])
    used = set()
    for rec in sequence(raw.get("recession",[]),"recession planes",0,n):
        mapping(rec,"recession plane","edge start_m rise_per_m")
        edge = count(rec.get("edge"),"edge",0,n-1)
        require(edge not in used,"Multiple recession planes on one edge")
        used.add(edge)
        start = number(rec.get("start_m"),"start_m",0,2000)
        slope = number(rec.get("rise_per_m"),"rise_per_m",0,100)
        caps.append((f"edge-{edge}",lambda p,f=fields[edge],s=start,g=slope:s+g*f(p)))
    return dict(fields=fields,offsets=offsets,coverage=coverage,far=far,caps=caps,
                horizontal=[horizontal] if horizontal else [])


def _regions(facet,caps):
    """Return disjoint regions, each with one controlling affine criterion."""
    regions=[(facet.polygon,*caps[0])]
    for name,cap in caps[1:]:
        updated=[]
        for piece,old,limit in regions:
            lower,higher=split(piece,lambda p:limit(p)-cap(p))
            if lower:
                updated.append((lower,name,cap))
            if higher:
                updated.append((higher,old,limit))
        regions=updated
    return regions


def _envelope(terrain,limits,exclusions):
    allowed = limits["horizontal"]
    inset = fsum(map(area,allowed))
    for shapes in exclusions.values():
        for boundary in shapes:
            allowed = _outside(allowed,boundary)
    horizontal = fsum(map(area,allowed))
    result = dict(setback_area_m2=inset,allowed_area_m2=horizontal,
                  exclusion_m2=inset-horizontal,
                  plan=[ [list(p) for p in poly] for poly in allowed ])
    if "clearance" in limits:
        result["boundary_clearance"]=limits["clearance"]
    if terrain is None:
        return result|dict(height_issue="A valid survey is required for the height envelope")
    surfaces = []
    try:
        for poly in allowed:
            for f in terrain.overlay(poly):
                for piece,name,cap in _regions(f,limits["caps"]):
                    surfaces.append(dict(ground_face=f.face,criterion=name,
                                         roof_limit_m=[[*p,f.ground(p)+cap(p)] for p in piece]))
                    require(len(surfaces)<=100000,"Crop the planning envelope")
        assert_area(horizontal,fsum(area(p["roof_limit_m"]) for p in surfaces),"Envelope")
    except CivilError as exc:
        return result|dict(height_issue=str(exc))
    return result|dict(top_faces=surfaces)


@dataclass(frozen=True)
class Building:
    key: str
    footprint: list
    base: float
    storeys: int
    height: float
    roof: float
    source: str

    @property
    def gross(self):
        return area(self.footprint)*self.storeys


def _building(key,item,frame,allow_range=False):
    mapping(item,"building","id footprint base_m storeys storey_height_m roof_allowance_m source")
    polygon = ring(item.get("footprint"),"footprint",convex=True)
    frame.check(polygon)
    level = number(item.get("base_m"),"base_m",-12000,12000)
    height = positive(item.get("storey_height_m"),"storey_height_m",100)
    roof = number(item.get("roof_allowance_m"),"roof_allowance_m",0,200)
    branches = item.get("storeys")
    if allow_range and isinstance(branches,(list,tuple)):
        low,high = sequence(branches,"storey range",2,2)
    else:
        low = high = branches
    count(low,"min storeys",1,200)
    count(high,"max storeys",low,200)
    source = label(item.get("source"),"building source")
    return [Building(key,polygon,level,n,height,roof,source) for n in range(low,high+1)]


def _scenarios(spec,existing,frame):
    seen = set()
    for key,item in named(spec.get("options",[]),"options",100):
        mapping(item,"option","id remove add_storeys new")
        demolition = [label(x,"removed asset") for x in sequence(item.get("remove",[]),"remove",0,100)]
        removed = set(demolition)
        require(len(removed)==len(demolition) and removed<=existing.keys(),"Duplicate or unknown removal")
        stock = {k:b for k,b in existing.items() if k not in removed}
        for target,extra in mapping(item.get("add_storeys",{}),"add_storeys").items():
            require(target in stock,"An addition requires a retained asset")
            n = stock[target].storeys+count(extra,"additional storeys",1,200)
            stock[target] = replace(stock[target],storeys=count(n,"total storeys",1,200))
        variants = []
        for bid,obj in named(item.get("new",[]),"new buildings",50):
            require(bid not in existing,"Use a new ID for each new building")
            variants.append(_building(bid,obj,frame,True))
        total = prod(len(group) for group in variants)
        require(len(seen)+total<=256,"Limit the declared alternative set to 256 combinations")
        for index,addition in enumerate(product(*variants),1):
            variant = key if total==1 else f"{key}/{index}"
            require(variant not in seen and variant!="existing","Duplicate or reserved option ID")
            seen.add(variant)
            yield variant,key,stock|{b.key:b for b in addition}


def _basis(data,jurisdiction):
    mapping(data,"basis","source as_of currency unit_net_m2 net_ratio build_per_m2 remove_per_m2 "
            "build_m2_per_shift remove_m2_per_shift crew calendar apartment_fit")
    label(data.get("source"),"basis source")
    _date(data.get("as_of"))
    expected = "NZD" if jurisdiction=="NZ" else "AUD"
    require(data.get("currency")==expected,f"Declare the site comparison in {expected}")
    for field in ("unit_net_m2","build_m2_per_shift","remove_m2_per_shift"):
        positive(data.get(field),field)
    for field in ("build_per_m2","remove_per_m2"):
        number(data.get(field),field,0)
    positive(data.get("net_ratio"),"net_ratio",1)
    label(data.get("crew"),"crew")
    if "calendar" in data:
        calendar = mapping(data["calendar"],"calendar","start workdays holidays")
        _date(calendar.get("start"))
        days = [count(d,"workday",0,6) for d in sequence(calendar.get("workdays"),"workdays",1,7)]
        require(len(days)==len(set(days)),"Repeated workday")
        for day in sequence(calendar.get("holidays",[]),"holidays",0,1000):
            _date(day)
    return data


def _ratio(quantity,step):
    """Avoid a spurious extra shift or missing unit from grid-coordinate roundoff."""
    value=quantity/step
    integer=round(value)
    if integer>0 and abs(value-integer)<=1e-6 and abs(quantity-integer*step)<=max(2e-8,quantity*2e-10):
        return integer
    return value


def _value(removed,added,basis):
    """Price like-for-like work and allocate one declared crew in sequence."""
    tasks,rows = [],[]
    total = Decimal(0)
    for kind,quantity in (("remove",removed),("build",added)):
        rate = basis[kind+"_per_m2"]
        dollars = Decimal(str(quantity))*Decimal(str(rate))
        total += dollars
        shifts = ceil(_ratio(quantity,basis[kind+"_m2_per_shift"])) if quantity else 0
        if shifts:
            require(shifts<=10000,"An activity exceeds the project calendar limit")
            tasks.append(dict(id=kind,crew=basis["crew"],duration=shifts,
                              after=[tasks[-1]["id"]] if tasks else []))
        rows.append(dict(task=kind,area_m2=quantity,rate=rate,unrounded_cost=str(dollars),shifts=shifts))
    result = dict(currency=basis["currency"],rows=rows,
                  total=float(total.quantize(Decimal(".01"),rounding=ROUND_HALF_UP)),
                  shifts=sum(t["duration"] for t in tasks),tasks=tasks)
    if "calendar" in basis and tasks:
        try:
            from .programme import schedule
            dated = schedule(tasks,basis["calendar"])
            result.update(tasks=dated,finish=dated[-1]["end"])
        except ImportError as exc:
            raise CivilError("Use the project's local Python dependencies for dated schedules") from exc
        except (ValueError,OverflowError) as exc:
            raise CivilError("Invalid or unsupported calendar") from exc
    return result


def _screen(building,limits,exclusions,terrain,cache):
    polygon = building.footprint
    top = building.base+building.height*building.storeys+building.roof
    if "clearance" in limits:
        code=("clearance",tuple(polygon))
        if code not in cache:
            cache[code]=screen(polygon,limits)
        location,flags=cache[code]
        flags=list(flags)
    else:
        margins = [min(limits["fields"][i](p) for p in polygon)-d for i,d in enumerate(limits["offsets"])]
        location=dict(setback_margins_m=margins)
        flags=["setback or boundary"] if min(margins)<-EPS else []
    excluded = {k:fsum(area(clip(polygon,p)) for p in shapes) for k,shapes in exclusions.items()}
    conflicts = [k for k,value in excluded.items() if value>1e-8]
    if conflicts:
        flags.append("excluded footprint")
    result = dict(id=building.key,storeys=building.storeys,footprint_m2=area(polygon),
                  footprint=[list(p) for p in polygon],
                  floor_m2=building.gross,base_m=building.base,roof_m=top,
                  exclusion_ids=conflicts,source=building.source,flags=flags,**location)
    if terrain is None:
        flags.append("unknown ground")
        return result
    key = tuple(polygon)
    try:
        if key not in cache:
            # On a clipped ground face every individual limit is affine.
            # Its minimum occurs at a vertex, including internal TIN corners.
            cache[key] = min((f.ground(p)+limit(p),name,f.face,p,f.ground(p))
                             for f in terrain.overlay(polygon)
                             for p in f.polygon for name,limit in limits["caps"])
        allowed,name,face,pos,ground = cache[key]
        result.update(roof_limit_m=allowed,critical_xy=list(pos),ground_face=face,ground_m=ground,
                      height_criterion=name,height_excess_m=max(0,top-allowed))
        if top-allowed>EPS:
            flags.append("height")
    except CivilError as exc:
        result["height_issue"] = str(exc)
        flags.append("unknown ground")
    return result


def _breach(b,row,limits,terrain,cache):
    """Clip the building volume above the local height cap, including the roof allowance."""
    if "roof_limit_m" not in row:
        return
    ceiling=row["roof_m"]
    eaves=b.base+b.storeys*b.height
    threshold=row["roof_limit_m"]
    zones=[]
    if ceiling-threshold>EPS:
        key=("height caps",tuple(b.footprint))
        if key not in cache:
            cache[key]=[(piece,name,cap,f.ground,f.face)
                        for f in terrain.overlay(b.footprint)
                        for piece,name,cap in _regions(f,limits["caps"])]
        for polygon,rule,cap,ground,face in cache[key]:
            def level(p):
                return ground(p)+cap(p)
            def excess(z):
                if all(z<=level(v)+EPS for v in polygon):
                    return [],0.
                delta=lambda p:z-level(p)
                positive,_=split(polygon,delta,0)
                return positive,max(0.,integral(positive,delta))
            over,total=excess(ceiling)
            if not over:
                continue
            # A cap lower than the base cannot add more volume than the
            # full solid. Resolve the storey and roof portions separately.
            _,floor_sum=excess(eaves)
            _,below_base=excess(b.base)
            zones.append(dict(criterion=rule,ground_face=face,plan_m2=area(over),
                              floor_volume_m3=max(0.,floor_sum-below_base),
                              roof_volume_m3=max(0.,total-floor_sum),
                              limit_m=[[*p,level(p)] for p in over]))
            require(len(zones)<=10000,"Crop the building height intersections")
    first=max(1,floor((threshold+EPS-b.base)/b.height)+1)
    storeys=list(range(first,b.storeys+1))
    floors=fsum(p["floor_volume_m3"] for p in zones)
    roof=fsum(p["roof_volume_m3"] for p in zones)
    row["height_breach"]=dict(affected_storeys=storeys,plan_m2=fsum(p["plan_m2"] for p in zones),
                              floor_volume_m3=floors,roof_volume_m3=roof,volume_m3=floors+roof,
                              zones=zones)


def _units(b,basis,item,cache):
    ratio=_ratio(area(b.footprint)*basis["net_ratio"],basis["unit_net_m2"])
    nominal=b.storeys*floor(ratio)
    if "apartment_brief" in cache:
        return apartments.capacity(b,item,cache,nominal)
    return nominal


def _evaluate(identifier,group,stock,existing,limits,exclusions,terrain,site_area,basis,cache):
    flags,shapes,items = [],{},[]
    union = 0.
    for key,b in stock.items():
        row = _screen(b,limits,exclusions,terrain,cache)
        _breach(b,row,limits,terrain,cache)
        parts = [b.footprint]
        for previous,boundary in shapes.items():
            if area(clip(b.footprint,boundary))>1e-8:
                flags.append(f"overlap {key} with {previous}")
            parts = _outside(parts,boundary)
        union += fsum(map(area,parts))
        shapes[key] = b.footprint
        if basis is not None:
            row["estimated_units"] = _units(b,basis,row,cache)
        flags.extend(f"{key} {cause}" for cause in row["flags"])
        items.append(row)
    gross = fsum(b.gross for b in stock.values())
    coverage = union/site_area
    if coverage>limits["coverage"]+1e-10:
        flags.append("site coverage")
    if limits["far"] is not None and gross/site_area>limits["far"]+1e-10:
        flags.append("floor area ratio")
    removed = sorted(existing.keys()-stock.keys())
    built = sorted(stock.keys()-existing.keys())
    changed = sorted(k for k in existing.keys()&stock.keys() if existing[k]!=stock[k])
    demolished = fsum(existing[k].gross for k in removed)
    added = fsum([stock[k].gross for k in built]+[stock[k].gross-existing[k].gross for k in changed])
    answer = dict(id=identifier,group=group,buildings=items,coverage_m2=union,coverage_ratio=coverage,
                  gross_floor_m2=gross,floor_area_ratio=gross/site_area,flags=flags,
                  within_supplied_limits=not flags,removed=removed,added=built,modified=changed,
                  demolished_m2=demolished,additional_floor_m2=added)
    if basis is not None:
        answer.update(estimated_units=sum(t["estimated_units"] for t in items),
                      comparison=_value(demolished,added,basis))
        if "apartment_brief" in cache:
            answer["area_estimated_units"]=sum(t["area_estimated_units"] for t in items)
    return answer


def _search(identifier,spec,frame,existing,limits,exclusions,terrain,site_area,basis,cache):
    """Screen placements with the same rules and price the chosen option once."""
    require(basis is not None,"A layout search requires a unit, cost and shift basis")
    gap=number(spec.get("gap_m"),"gap_m",0,10000)
    max_new=count(spec.get("max_new"),"max_new",1,50)
    node_limit=count(spec.get("node_limit"),"node_limit",1,100000)
    remove=[label(k,"removal") for k in sequence(spec.get("remove",[]),"remove",0,50)]
    require(len(remove)==len(set(remove)) and set(remove)<=existing.keys(),"Duplicate or unknown removal")
    retained={k:b for k,b in existing.items() if k not in remove}
    context=existing,limits,exclusions,terrain,site_area,basis,cache
    base=_evaluate("retained","retained",retained,*context)
    blocked=list(base["flags"])
    for key,a in retained.items():
        for other,b in retained.items():
            if key<other and conflict(a.footprint,b.footprint,gap):
                blocked.append(f"gap {key} with {other}")
    coverage=(limits["coverage"]+1e-10)*site_area-base["coverage_m2"]
    far=limits["far"]
    floor_limit=None if far is None else (far+1e-10)*site_area-base["gross_floor_m2"]
    records=[]
    bodies={}
    proposals=[]
    unresolved=any("unknown ground" in b["flags"] for b in base["buildings"])
    for key,raw,origin in layouts(spec):
        require(key not in existing,"An existing asset ID conflicts with a generated grid ID")
        variants=_building(key,raw,frame,True)
        require(len(records)+len(variants)<=512,"Limit a search to 512 candidate variants")
        polygon=variants[0].footprint
        neighbours=[k for k,b in retained.items() if conflict(polygon,b.footprint,gap)]
        for b in variants:
            candidate=f"{key}/{b.storeys}"
            checked=_screen(b,limits,exclusions,terrain,cache)
            flags=checked["flags"]
            if neighbours:
                flags.append("retained building gap")
            if checked["footprint_m2"]>coverage:
                flags.append("site coverage")
            if floor_limit is not None and b.gross>floor_limit:
                flags.append("floor area ratio")
            if flags==["unknown ground"]:
                unresolved=True
            units=_units(b,basis,checked,cache)
            records.append(checked|origin|dict(candidate=candidate,estimated_units=units,
                                              retained_conflicts=neighbours))
            if not flags and not blocked:
                bodies[candidate]=b
                proposals.append(Candidate(candidate,polygon,units,checked["footprint_m2"],b.gross))
    result=pack(proposals,gap=gap,max_new=max_new,node_limit=node_limit,
                coverage=coverage,floor_limit=floor_limit)
    if blocked:
        status="retained conflicts"
    elif not result["exhausted"]:
        status="node limit"
    elif unresolved:
        status="missing heights"
    else:
        status="solved" if bodies else "no eligible placement"
    audit=dict(id=identifier,source=spec["source"],status=status,retained_flags=blocked,
               candidate_count=len(records),eligible_count=len(proposals),candidates=records,
               basis={k:v for k,v in spec.items() if k!="id"},
               objective="Most estimated additional units, then least additional floor area",
               retained_estimated_units=base["estimated_units"],
               upper_bound_scope="Eligible variants only. Missing heights can hide other placements.",
               unresolved_heights=unresolved,**result)
    if not result["chosen"]:
        return audit,None
    added=[bodies[key] for key in result["chosen"]]
    stock=retained|{b.key:b for b in added}
    option=_evaluate(identifier,identifier,stock,*context)
    require(option["within_supplied_limits"] and
            option["estimated_units"]==base["estimated_units"]+result["additional_units"],
            "Search result failed a separate option check")
    audit["option"]=dict(id=identifier,remove=remove,new=[
        dict(id=b.key,footprint=[list(p) for p in b.footprint],source=b.source,
             base_m=b.base,storeys=b.storeys,storey_height_m=b.height,roof_allowance_m=b.roof) for b in added])
    return audit,option


def planning(spec,frame,terrain=None):
    frame.check_terrain(terrain)
    mapping(spec,"planning","jurisdiction site_xy parcels rules exclusions existing options basis layout_searches")
    jurisdiction = label(spec.get("jurisdiction"),"jurisdiction")
    require(jurisdiction in JURISDICTIONS,"Choose NZ or an AU state or territory")
    if frame.crs!="LOCAL":
        require((jurisdiction=="NZ")==(frame.crs not in MGA),"Project grid and jurisdiction differ")
    selected = select(spec,frame)
    parcel = selected.report()
    limits = _criteria(spec.get("rules"),selected)
    exclusions = {}
    for key,item in named(spec.get("exclusions",[]),"exclusions",50):
        mapping(item,"exclusion","id source boundary")
        label(item.get("source"),"exclusion source")
        shape=ring(item.get("boundary"),"exclusion")
        frame.check(shape)
        exclusions[key]=partition(shape)
    envelope = _envelope(terrain,limits,exclusions)
    existing = {k:_building(k,v,frame)[0] for k,v in named(spec.get("existing",[]),"existing assets",50)}
    basis = _basis(spec["basis"],jurisdiction) if "basis" in spec else None
    cache={}
    if basis and "apartment_fit" in basis:
        cache["apartment_brief"]=apartments.Brief.read(basis["apartment_fit"])
    context = existing,limits,exclusions,terrain,parcel["area_m2"],basis,cache
    baseline = _evaluate("existing","existing",existing,*context)
    options = [_evaluate(k,group,stock,*context) for k,group,stock in _scenarios(spec,existing,frame)]
    searches=[]
    reserved={k for o in [baseline,*options] for k in (o["id"],o["group"])}
    for key,item in named(spec.get("layout_searches",[]),"layout searches",8):
        require(key not in reserved,"Duplicate layout search or option ID")
        audit,selected_option=_search(key,item,frame,*context)
        searches.append(audit)
        if selected_option:
            options.append(selected_option)
    eligible = [o for o in options if o["within_supplied_limits"]]
    def score(o):
        if basis is None:
            return -o["gross_floor_m2"],o["id"]
        return -o["estimated_units"],o["comparison"]["total"],o["comparison"]["shifts"],o["id"]
    selected=min(eligible,key=score) if eligible else None
    winner=selected["id"] if selected else None
    result=dict(parcel=parcel,jurisdiction=jurisdiction,rules=spec["rules"],basis=basis,envelope=envelope,
                baseline=baseline,options=options,best_option=winner,layout_searches=searches,
                objective="maximum floor area" if basis is None else "most estimated units, then cost and shifts",
                assumptions=["Convex building footprints. Edge setbacks follow the supplied parcel order.",
                             "Uniform clearance uses finite edges and conservative masks at inside corners.",
                             "Heights are above the supplied TIN. Recession limits also use local ground.",
                             "Height breach volumes use the full footprint and the vertical limits only.",
                             "Uniform floor plates and a flat roof datum. Check excavations and steps separately.",
                             "Searches cover only declared centres, angles, templates and inclusive storey ranges.",
                             "The best option comes from evaluated layouts only. Check each search status and bound.",
                             "Estimates use area allowances. Floor layouts, setbacks and actual yield need review.",
                             "Only declared build and removal rates are included. No land, finance or tax forecast."],
                regulatory_compliance="not assessed",review_required=True,issue_allowed=False)
    if "apartment_brief" in cache:
        result["apartments"]=apartments.layouts(selected,cache)
        result["objective"]="most fitted units, then cost and shifts"
        result["assumptions"][-2]="Unit counts use a repeated module fit. Area-based counts remain for comparison."
    return result


def assets(spec,frame):
    """Apply the existing model comparison and solid clash tools to two options."""
    from ._coordination import clashes, compare_models
    from ._exchange_geometry import solids

    mapping(spec,"assets","source before after tolerance_m clearance_m")
    source = label(spec.get("source"),"asset source")
    tolerance = number(spec.get("tolerance_m"),"asset tolerance_m",0,100)
    clearance = number(spec.get("clearance_m"),"asset clearance_m",0,100)
    checks,volumes = {},{}
    try:
        for key in ("before","after"):
            model = mapping(spec.get(key),key+" model")
            label(model.get("project_id"),"asset project ID")
            sequence(model.get("elements"),key+" elements",1,5000)
            objects = solids(model)
            frame.check(b.origin for b in objects)
            volumes[key] = {b.id:b.volume for b in objects if b.element["type"]!="space"}
            checks[key] = clashes(model,tolerance_m=tolerance,clearance_m=clearance)
        changes = compare_models(spec["before"],spec["after"],tolerance_m=tolerance)
    except (ValueError,KeyError,TypeError) as exc:
        raise CivilError(f"Asset comparison failed. {exc}") from exc
    old,new = ({i["id"] for i in checks[k]["issues"]} for k in ("before","after"))
    return dict(source=source,model_changes=changes,body_volumes_m3=volumes,clash_checks=checks,
                cleared_pairs=sorted(old-new),introduced_pairs=sorted(new-old),persistent_pairs=sorted(old&new),
                assumptions=["Inputs must already share one metric project frame.",
                             "Check all modelled solids, including openings. Intentional contacts need review.",
                             "A missing issue after removal is not proof of an approved correction."],
                review_required=True,issue_allowed=False)
