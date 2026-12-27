"""Comparable development schemes from component dimensions and one rate book.

All costs are supplied study inputs. No market pricing or design adequacy is
inferred. Each option has its own activities under a common calendar.
"""
from __future__ import annotations

from collections import defaultdict
import csv
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re

from .civil_geometry import (CivilError,count,label,mapping,named,number,require,
                             sequence)
from .civil_site import _date, _ratio
from .price_check import round_to

COLUMNS="id currency as_of trade unit material waste labour_h labour_rate plant_h plant_rate crew per_shift source".split()
_COSTS=("material","waste","labour_h","labour_rate","plant_h","plant_rate","per_shift")


def load_rates(request,directory,*,partial=False):
    """Expand a local CSV to ordinary inert data. The API never opens paths."""
    spec=request.get("schemes")
    if not isinstance(spec,dict) or not isinstance(spec.get("rates"),dict) or "file" not in spec["rates"]:
        return request,None
    try:
        meta=mapping(spec["rates"],"rates file","file")
        path=Path(label(meta["file"],"rates file"))
        require(len(path.parts)==1 and not path.is_absolute() and path.name not in (".",".."),
                "Keep the rate file beside the request")
        file=directory/path
        require(file.is_file() and not file.is_symlink() and 0<file.stat().st_size<=2*1024**2,
                "Supply a local CSV rate file up to 2 MiB")
        data=file.read_bytes()
        reader=csv.reader(StringIO(data.decode("utf-8-sig")),strict=True)
        require(next(reader,None)==COLUMNS,"Use the complete option rate CSV header")
        rows=[]
        for line,fields in enumerate(reader,2):
            require(len(fields)==len(COLUMNS),f"Wrong options rate column count on row {line}")
            require(len(rows)<500,"Crop rate book to 500 items")
            rows.append(dict(zip(COLUMNS,fields)))
        status=dict(file=path.name,sha256=sha256(data).hexdigest(),bytes=len(data),rates=len(rows))
    except (OSError,UnicodeError,csv.Error,CivilError) as exc:
        reason=str(exc) if isinstance(exc,CivilError) else "Unreadable UTF-8 rate file"
        if not partial:
            raise CivilError(reason) from exc
        rows=status=dict(unavailable=reason)
    return request|dict(schemes=spec|dict(rates=rows)),status


def _amount(value,field,limit=10**9,*,positive=False):
    if isinstance(value,str):
        require(re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,12})?",value),f"Invalid decimal value for {field}")
    else:
        number(value,field,0,limit)
    d=Decimal(str(value))
    require((0<d if positive else 0<=d) and d<=limit and (d==0 or d>=Decimal("1E-12")),
            f"Unsupported {field}")
    return d


def _rates(items,currency,as_of):
    if isinstance(items,dict) and "unavailable" in items:
        raise CivilError(label(items["unavailable"],"rate error"))
    book={}
    for key,item in named(items,"rates",500):
        mapping(item,"rate"," ".join(COLUMNS))
        require(item.get("currency")==currency and item.get("as_of")==as_of,
                f"Rate {key} does not share the currency and price date")
        unit=item.get("unit")
        require(unit in ("m","m2","m3","kg","each"),f"Unsupported unit for rate {key}")
        for field in ("trade","crew","source"):
            label(item.get(field),field)
        d={k:_amount(item.get(k),k,1 if k=="waste" else 10**9,positive=k=="per_shift") for k in _COSTS}
        unit_cost=d["material"]*(1+d["waste"])+d["labour_h"]*d["labour_rate"]+d["plant_h"]*d["plant_rate"]
        require(0<unit_cost<=10**9,f"Check the unit cost for {key}")
        book[key]=dict(item,unit_cost=str(unit_cost))
    require(book,"Supply a rate book")
    return book


def _calendar(raw):
    mapping(raw,"scheme calendar","start workdays holidays crew_holidays")
    _date(raw.get("start"))
    days=[count(n,"workday",0,6) for n in sequence(raw.get("workdays"),"workdays",1,7)]
    require(len(days)==len(set(days)),"Duplicate workday")
    crews=mapping(raw.get("crew_holidays",{}),"crew holidays")
    for key in crews:
        label(key,"crew")
    for holidays in [raw.get("holidays",[]),*crews.values()]:
        values=[_date(v) for v in sequence(holidays,"holidays",0,1000)]
        require(len(values)==len(set(values)),"Duplicate holiday")
    return raw


def _measure(spec,report,request):
    kind=spec.get("kind")
    fields={
        "plate":"count length_m width_m thickness_m openings_m",
        "member":"count length_m width_m depth_m",
        "rolled":"count length_m mass_kg_m",
        "items":"count",
        "grade":"design",
        "planning":"option",
        "project":"",
    }
    require(isinstance(kind,str) and kind in fields,"Unknown component geometry")
    mapping(spec,"component","id source kind "+fields[kind])
    label(spec.get("source"),"component source")
    evidence={}
    if kind in ("plate","member","rolled","items"):
        n=count(spec.get("count"),"component count",1,1000000)
        output={"count_each":Decimal(n)}
        def dim(name):
            return _amount(spec.get(name),name,100000,positive=True)
        if kind!="items":
            length=dim("length_m")
            output["length_m"]=length*n
        if kind=="rolled":
            output["mass_kg"]=length*dim("mass_kg_m")*n
            evidence["formula"]="count × length × declared section mass per metre"
        if kind=="member":
            w,h=dim("width_m"),dim("depth_m")
            output.update(volume_m3=n*length*w*h,three_sides_m2=n*length*(w+2*h),
                          four_sides_m2=2*n*length*(w+h))
            evidence["formula"]="rectangular section × clear length × count. Side areas exclude end faces."
        if kind=="plate":
            w,h=dim("width_m"),dim("thickness_m")
            holes=[]
            removed=perimeter=Decimal(0)
            for raw in sequence(spec.get("openings_m",[]),"plate openings",0,300):
                x,y,a,b=(_amount(v,"opening dimension",100000)
                         for v in sequence(raw,"opening x y length width",4,4))
                require(x>0 and y>0 and a>0 and b>0 and x+a<length and y+b<w,
                        "Openings must lie strictly inside each plate")
                for x0,y0,x1,y1 in holes:
                    require(x+a<x0 or y+b<y0 or x>x1 or y>y1,"Plate openings overlap or touch")
                holes.append((x,y,x+a,y+b))
                removed+=a*b
                perimeter+=2*(a+b)
            net=length*w-removed
            output.update(net_m2=n*net,volume_m3=n*net*h,edge_m2=n*h*(2*(length+w)+perimeter))
            evidence.update(formula="count × (length × width less internal openings) × thickness",
                            gross_m2=float(n*length*w),removed_m2=float(n*removed))
    elif kind=="grade":
        key=label(spec.get("design"),"grade design")
        d=report.get("designs",{}).get(key)
        require(d and not d.get("level_conflicts"),"A reconciled grade design is required")
        require(not any(x.get("id")==key for x in report["issues"]),"Resolve the grade design issues first")
        output={k:_amount(d["quantities"][k],k) for k in ("cut_m3","fill_m3","plan_m2","proposed_surface_m2")}
        evidence.update(design=key,ground_faces=d["ground_faces"])
    elif kind=="planning":
        key=label(spec.get("option"),"planning option")
        option=next((o for o in report.get("planning",{}).get("options",[]) if o["id"]==key),None)
        require(option and option["within_supplied_limits"],"An eligible assessed planning option is required")
        output={k:_amount(option[k],k) for k in ("additional_floor_m2","demolished_m2","gross_floor_m2",
                                                  "coverage_m2")}
        evidence.update(option=key,buildings=[b["id"] for b in option["buildings"]])
    else:
        project=report.get("project",{})
        require(project.get("design_id") in report.get("designs",{}),"A verified project snapshot is required")
        from .estimate import estimate
        try:
            unpriced=estimate(request["project"]["snapshot"]["model"])
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            raise CivilError("Project quantities failed component reconciliation") from exc
        output={row["metric"]:_amount(row["quantity"],row["metric"]) for row in unpriced["rows"]}
        evidence.update(revision=project["revision"],model_sha256=project["model_sha256"],
                        sources={row["metric"]:row["parts"] for row in unpriced["rows"]})
    require(output and max(output.values())<=10**9,"Check measured dimensions or split the component group")
    return dict(inputs=spec,evidence=evidence,quantities={k:str(v) for k,v in output.items()})


def _cost(key,scope,task,rate,components,used):
    metric=label(task.get("metric"),"measure")
    require(metric.split("_")[-1]==rate["unit"],f"Rate unit differs from measure for {key}")
    parts=[label(p,"part") for p in sequence(task.get("parts"),"activity parts",1,1000)]
    qty=Decimal(0)
    for p in parts:
        require(p in components and metric in components[p]["quantities"],
                f"Missing {metric} on component {p}")
        require((p,metric) not in used,f"Duplicate charge for {p} {metric}")
        used.add((p,metric))
        qty+=Decimal(components[p]["quantities"][metric])
    require(0<qty<=10**9,"Supply a positive measured activity quantity")
    values={field:Decimal(str(rate[field])) for field in _COSTS}
    order=qty*(1+values["waste"])
    labour,plant=qty*values["labour_h"],qty*values["plant_h"]
    total=qty*Decimal(rate["unit_cost"])
    require(total<=10**12,"Split the estimate into smaller work packages")
    duration=qty/values["per_shift"]
    if all(components[p]["inputs"]["kind"] in ("grade","project","planning") for p in parts):
        # Georeferenced surfaces and model totals carry floating-point noise.
        # Apply the site tolerance to whole shifts only. Keep all priced quantities.
        snapped=_ratio(float(qty),float(values["per_shift"]))
        if isinstance(snapped,int):
            duration=Decimal(snapped)
    shifts=int(duration.to_integral_value(rounding=ROUND_CEILING))
    require(1<=shifts<=10000,"A work activity must have 1 to 10,000 shifts")
    return dict(activity=key,scope=scope,metric=metric,rate_id=rate["id"],trade=rate["trade"],
                unit=rate["unit"],parts=parts,quantity=float(qty),order_quantity=float(order),
                material_cost=str(order*values["material"]),labour_cost=str(labour*values["labour_rate"]),
                plant_cost=str(plant*values["plant_rate"]),labour_h=float(labour),plant_h=float(plant),
                unit_cost=rate["unit_cost"],unrounded_cost=str(total),duration=shifts)


def _allocate_rate(rows):
    """An activity can split one measured rate across different crews or dates."""
    exact=[Decimal(r["unrounded_cost"]) for r in rows]
    cents=int(round_to(sum(exact))*100)
    whole=[int((v*100).to_integral_value(rounding=ROUND_FLOOR)) for v in exact]
    extras=cents-sum(whole)
    require(0<=extras<=len(whole),"Estimate rounding mismatch")
    for i in sorted(range(len(rows)),key=lambda i:whole[i]-exact[i]*100)[:extras]:
        whole[i]+=1
    for row,price in zip(rows,whole):
        row.update(cost_cents=price,cost=price/100)
    return cents


def _price(rows):
    """Round each rate line before adding. Only split residual cents within its activities."""
    total=sum(Decimal(r["unrounded_cost"]) for r in rows)
    require(total<=10**12,"Split the development into smaller packages")
    groups=defaultdict(list)
    for row in rows:
        groups[row["rate_id"]].append(row)
    cents=sum(_allocate_rate(group) for group in groups.values())
    trade=defaultdict(int)
    for row in rows:
        trade[row["trade"]]+=row["cost_cents"]
    require(sum(trade.values())==cents,"Trade costs do not reconcile")
    return dict(total=cents/100,total_cents=cents,unrounded_total=str(total),
                trade_cents=dict(sorted(trade.items())))


def _programme(tasks,calendar):
    from .programme import schedule
    try:
        actual=schedule(tasks,calendar)
        # Give each task exclusive use of its crew during a second pass.
        # Preserve the relevant crew calendar even when the crew name changes.
        crew_days=calendar.get("crew_holidays",{})
        reference=schedule([t|dict(crew=t["id"]) for t in tasks],calendar|dict(
            crew_holidays={t["id"]:crew_days.get(t["crew"],[]) for t in tasks}))
    except (ValueError,OverflowError,TypeError) as exc:
        raise CivilError(f"Cannot schedule activities. {exc}") from exc
    used=set()
    dated={}
    for task in actual:
        for day in task["shifts"]:
            slot=task["crew"],day
            require(slot not in used,"Crew booked twice on the same shift")
            used.add(slot)
        for key in task["links"]:
            require(dated[key]["end"]<task["start"],"Activity starts before a predecessor finishes")
        task["crew_links"]=sorted(set(task["links"])-set(task["after"]))
        dated[task["id"]]=task
    for t in reference:
        scheduled=dated[t["id"]]
        scheduled["logic_start"]=t["start"]
        scheduled["delay_days"]=(_date(scheduled["start"])-_date(t["start"])).days
        require(scheduled["delay_days"]>=0,"Resource schedule precedes its logic-only date")
    end=max(t["end"] for t in actual)
    baseline=max(t["end"] for t in reference)
    return dict(dated=True,calendar=calendar,tasks=actual,finish=end,logic_finish=baseline,
                crew_delay_calendar_days=(_date(end)-_date(baseline)).days,
                first_shift=min(t["start"] for t in actual),crew_shifts=len(used),
                elapsed_calendar_days=(_date(end)-_date(calendar["start"])).days+1,
                zero_float_ids=[t["id"] for t in actual if t["critical"]])


def _option(spec,book,scope,calendar,report,request):
    mapping(spec,"scheme","id source parts activities")
    source=label(spec.get("source"),"scheme source")
    parts={}
    linked=set()
    for key,p in named(spec.get("parts"),"scheme components",1000):
        part=_measure(p,report,request)
        if p["kind"] in ("grade","planning","project"):
            ref=(p["kind"],p.get("option",p.get("design")))
            require(ref not in linked,"A linked quantity source appears twice in this scheme")
            linked.add(ref)
        parts[key]=part
    seen,used=set(),set()
    tasks,rows=[],[]
    for key,t in named(spec.get("activities"),"scheme activities",500):
        common="id title after "
        title=label(t.get("title"),"activity title",180)
        after=[label(v,"predecessor",100) for v in sequence(t.get("after"),"predecessors",0,500)]
        task=dict(id=key,title=title,after=after)
        if "hold_shifts" in t:
            mapping(t,"hold",common+"hold_shifts crew source")
            task.update(crew=label(t.get("crew"),"hold crew"),duration=count(t["hold_shifts"],"hold",1,10000),
                        source=label(t.get("source"),"hold source"),parts=[],hold=True)
        else:
            mapping(t,"measured activity",common+"scope rate metric parts")
            group=label(t.get("scope"),"scope item")
            require(group in scope,"Measured work falls outside the shared scope")
            rate_id=label(t.get("rate"),"rate ID")
            require(rate_id in book,f"Missing rate {rate_id}")
            rate=book[rate_id]
            row=_cost(key,group,t,rate,parts,used)
            rows.append(row)
            seen.add(group)
            task.update(crew=rate["crew"],duration=row["duration"],parts=row["parts"],
                        metric=row["metric"],quantity=row["quantity"],hold=False)
        tasks.append(task)
    require(seen==scope,f"Missing shared scope items {sorted(scope-seen)}")
    require({key for key,_ in used}==parts.keys(),"Every listed component needs a measured activity")
    require(sum(t["duration"] for t in tasks)<=50000,"Reduce aggregate crew shifts")
    return dict(id=spec["id"],source=source,parts=parts,lines=rows,programme=_programme(tasks,calendar),
                **_price(rows))


def _difference(option,baseline):
    a,b=option["programme"],baseline["programme"]
    trades=sorted(set(option["trade_cents"])|set(baseline["trade_cents"]))
    by_trade={k:option["trade_cents"].get(k,0)-baseline["trade_cents"].get(k,0) for k in trades}
    delta=option["total_cents"]-baseline["total_cents"]
    require(sum(by_trade.values())==delta,"Cost difference does not reconcile by trade")
    def by_rate(item):
        amounts=defaultdict(int)
        quantities=defaultdict(Decimal)
        for row in item["lines"]:
            k=row["rate_id"]
            amounts[k]+=row["cost_cents"]
            quantities[k]+=Decimal(str(row["quantity"]))
        return amounts,quantities
    costs,qty=by_rate(option)
    prior,original=by_rate(baseline)
    changes=[dict(rate_id=k,quantity=float(qty[k]-original[k]),cents=costs[k]-prior[k])
             for k in sorted(set(costs)|set(prior))]
    require(sum(row["cents"] for row in changes)==delta,"Cost difference does not reconcile by rate")
    return dict(baseline=baseline["id"],cost=delta/100,cents=delta,trade_cents=by_trade,rates=changes,
                crew_shifts=a["crew_shifts"]-b["crew_shifts"],
                finish_calendar_days=(_date(a["finish"])-_date(b["finish"])).days)


def schemes(spec,report,request):
    mapping(spec,"schemes","source currency as_of scope exclusions calendar rates baseline options")
    try:
        from .programme import schedule  # noqa: F401
    except ImportError as exc:
        raise CivilError("Install the Python requirements for the local project schedule and estimate tools") from exc
    currency=spec.get("currency")
    require(currency in ("AUD","NZD"),"Supply NZD or AUD")
    date=_date(spec.get("as_of")).isoformat()
    source=label(spec.get("source"),"common price basis")
    scope=[label(k,"scope item",100) for k in sequence(spec.get("scope"),"work scope",1,100)]
    exclude=[label(k,"exclusion",300) for k in sequence(spec.get("exclusions"),"exclusions",1,100)]
    require(len(set(scope+exclude))==len(scope+exclude),"Duplicate or conflicting scope entries")
    calendar=_calendar(spec.get("calendar"))
    baseline=label(spec.get("baseline"),"baseline option",100)
    inputs=list(named(spec.get("options"),"options",20))
    require(len(inputs)>=2 and baseline in {k for k,_ in inputs},"Supply a baseline and another option")
    errors=[]
    options={}
    with localcontext() as context:
        context.prec=80
        book=_rates(spec.get("rates"),currency,date)
        for key,item in inputs:
            try:
                options[key]=_option(item,book,set(scope),calendar,report,request)
            except CivilError as exc:
                errors.append(dict(id=key,reason=str(exc)))
        if baseline in options:
            for item in options.values():
                item["difference"]=_difference(item,options[baseline])
    return dict(source=source,currency=currency,as_of=date,scope=scope,exclusions=exclude,
                calendar=calendar,rates=book,baseline=baseline,options=options,errors=errors,
                review_required=True,issue_allowed=False,
                assumptions=["Declared rates only. Waste applies to the material quantity.",
                             "Round each rate to cents after measuring all its work. Largest remainders split the cents among activities.",
                             "Whole crew shifts use measured quantity and the supplied daily productivity.",
                             "One activity per named crew per working day. Ready tasks use ID order.",
                             "Crew links fix one sequence. Float applies to that sequence only.",
                             "Durations, holds, exclusions and component fit require independent review.",
                             "No implied structural equivalence, tender price, tax or programme approval."])
