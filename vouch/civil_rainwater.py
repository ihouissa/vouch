"""Daily non-potable rainwater storage studies with two within-day assumptions."""
from __future__ import annotations

import csv
from decimal import Decimal, localcontext
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re

from .civil_geometry import CivilError, count, label, mapping, number, require, sequence
from .civil_site import _date

_MODES=("deferred","same_day")
_MAX_DAYS=40000


def _csv(meta,directory):
    mapping(meta,"rainfall file","file")
    path=Path(label(meta["file"],"rainfall file"))
    require(len(path.parts)==1 and path.name not in (".","..") and not path.is_absolute(),
            "Keep the station CSV beside the study")
    source=directory/path
    require(source.is_file() and not source.is_symlink() and 0<source.stat().st_size<=2*1024**2,
            "Supply a local station CSV up to 2 MiB")
    data=source.read_bytes()
    reader=csv.reader(StringIO(data.decode("utf-8-sig")),strict=True)
    require(next(reader,None)==["date","rain_mm","source_code"],"Check the date,rain_mm,source_code header")
    rows=[]
    for i,fields in enumerate(reader,2):
        require(len(fields)==3 and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4})?",fields[1])
                and re.fullmatch(r"[0-9]{1,3}",fields[2]),f"Invalid rainfall on line {i}")
        rows.append(dict(date=fields[0],rain_mm=float(fields[1]),source_code=int(fields[2])))
        require(len(rows)<=_MAX_DAYS,"Crop the daily record")
    return rows,dict(file=path.name,bytes=len(data),sha256=sha256(data).hexdigest(),rows=len(rows))


def load_daily(request,directory,*,partial=False):
    """Read a bounded station extract. There are no network or live gauge calls."""
    spec=request.get("rainwater") if isinstance(request,dict) else None
    data=spec.get("observations") if isinstance(spec,dict) else None
    if not isinstance(data,dict) or "file" not in data:
        return request,None
    try:
        rows,source=_csv(data,directory)
    except (OSError,csv.Error,UnicodeError,CivilError) as exc:
        message=str(exc) if isinstance(exc,CivilError) else "Unreadable UTF-8 station extract"
        if not partial:
            raise CivilError(message) from exc
        rows=source=dict(unavailable=message)
    return request|dict(rainwater=spec|dict(observations=rows)),source


def _amount(value,name,limit):
    number(value,name,0,limit)
    result=Decimal(str(value))
    require(result==0 or result>=Decimal("1e-9"),f"Check scale for {name}")
    return result


def _roof(spec,report):
    mapping(spec,"roof","source area_m2 planning_option project_slab daily_loss_mm coefficient")
    source=label(spec.get("source"),"roof area source")
    basis=[key for key in ("area_m2","planning_option","project_slab") if key in spec]
    require(len(basis)==1,"Select one horizontal roof area basis")
    basis=basis[0]
    evidence={}
    if basis=="planning_option":
        key=label(spec[basis],"planning option")
        option=next((r for r in report.get("planning",{}).get("options",[]) if r["id"]==key),None)
        require(option and option["within_supplied_limits"],"Select an eligible planning option")
        size=option["coverage_m2"]
        evidence=dict(option=key,buildings=[b["id"] for b in option["buildings"]])
    elif basis=="project_slab":
        key=label(spec[basis],"project slab")
        project=report.get("project")
        require(project and project["slab_id"]==key,"A verified project slab must supply this roof proxy")
        size=project["local_area_m2"]
        evidence=dict(slab_id=key,revision=project["revision"],model_sha256=project["model_sha256"])
    else:
        size=spec[basis]
    area=_amount(size,"roof area",1e7)
    coefficient=_amount(spec.get("coefficient"),"roof coefficient",1)
    require(area>0 and coefficient>0,"Require a nonzero roof contribution")
    loss=_amount(spec.get("daily_loss_mm"),"daily loss",1000)
    return (area,coefficient,loss,dict(source=source,basis=basis,evidence=evidence,
            area_m2=float(area),coefficient=float(coefficient),daily_loss_mm=float(loss)))


def _series(rows,demand,area,coefficient,loss):
    if isinstance(rows,dict) and "unavailable" in rows:
        raise CivilError(label(rows["unavailable"],"station error"))
    mapping(demand,"water demand","source by_weekday_l exceptions")
    label(demand.get("source"),"demand source")
    pattern=[_amount(v,"daily demand",1e8)
             for v in sequence(demand.get("by_weekday_l"),"weekday demand",7,7)]
    dates={}
    for item in sequence(demand.get("exceptions",[]),"demand exceptions",0,_MAX_DAYS):
        mapping(item,"demand exception","date litres source")
        day=_date(item.get("date"))
        label(item.get("source"),"override source")
        require(day not in dates,"Repeated demand exception")
        dates[day]=_amount(item.get("litres"),"demand",1e8)
    data=[]
    prior=None
    for row in sequence(rows,"daily station readings",1,_MAX_DAYS):
        mapping(row,"observation","date rain_mm source_code")
        day=_date(row.get("date"))
        require(prior is None or (day-prior).days==1,
                f"Supply consecutive daily readings in ascending order at {day.isoformat()}")
        prior=day
        code=count(row.get("source_code"),"rainfall source code",0,999)
        require(code==0,f"Use observed SILO rainfall code 0 at {day.isoformat()}")
        depth=_amount(row.get("rain_mm"),"daily rain",3000)
        actual=dates.pop(day,pattern[day.weekday()])
        capture=max(Decimal(0),depth-loss)*area*coefficient
        data.append((day.isoformat(),depth,actual,capture))
    require(not dates,"Demand exception outside the observation window")
    require(any(row[2] for row in data),"Declare some demand within the observation window")
    return data


def _balance(data,initial,capacity,mode,targets,trace=False):
    supply=overflow=required=received=Decimal(0)
    level=Decimal(initial)
    full=days=sequence_length=longest=spills=0
    peak=level
    log=[]
    for date,depth,need,inflow in data:
        opening=level
        available=opening+inflow
        if mode=="deferred":
            delivered=min(need,opening)
            retained=min(available,capacity)
            spill=available-retained
            level=retained-delivered
        else:
            delivered=min(need,available)
            level=min(available-delivered,capacity)
            spill=available-delivered-level
        require(0<=level<=capacity and spill>=0 and opening+inflow==level+spill+delivered,
                "Daily roof water did not reconcile")
        required+=need
        received+=inflow
        supply+=delivered
        overflow+=spill
        days+=need>0
        full+=need>0 and delivered==need
        spills+=spill>0
        sequence_length=sequence_length+1 if delivered<need else 0
        longest=max(longest,sequence_length)
        peak=max(peak,level)
        if trace:
            log.append(dict(date=date,rain_mm=float(depth),opening_l=float(opening),inflow_l=float(inflow),
                            demand_l=float(need),supply_l=float(delivered),unmet_l=float(need-delivered),
                            overflow_l=float(spill),closing_l=float(level)))
    residual=initial+received-level-supply-overflow
    require(residual==0,"Tank balance mismatch")
    outcome=dict(capacity_l=capacity,opening_l=initial,closing_l=float(level),
                 inflow_l=float(received),demand_l=float(required),
                 supply_l=float(supply),unmet_l=float(required-supply),overflow_l=float(overflow),
                 peak_end_storage_l=float(peak),overflow_days=spills,full_days=full,demand_days=days,
                 longest_shortfall_days=longest,supply_fraction=float(supply/required),
                 full_days_fraction=full/days,volume_residual_l=float(residual))
    if targets:
        outcome["within_targets"]=supply>=targets[0]*required and full>=targets[1]*days
    if trace:
        outcome["daily"]=log
    return outcome


def _goals(spec,initial):
    mapping(spec,"capacity search","minimum_l maximum_l step_l volume_fraction full_days_fraction source")
    targets=(_amount(spec.get("volume_fraction"),"volume fraction",1),
             _amount(spec.get("full_days_fraction"),"full days fraction",1))
    require(max(targets)>0,"Specify a nonzero target")
    label(spec.get("source"),"target source")
    low=count(spec.get("minimum_l"),"minimum capacity",max(initial,1),10**9)
    high=count(spec.get("maximum_l"),"maximum capacity",low,10**9)
    step=count(spec.get("step_l"),"capacity increment",1,10**9)
    require((high-low)%step==0,"The maximum must lie on the capacity grid")
    return targets


def _minimum(spec,calculate):
    """Search discrete capacities. Adjacent observations witness the boundary.

    At equal initial volume and capacity difference c, closing volume differs
    by d with 0 <= d <= c by induction. Capping two available totals changes
    their difference to a value between d and c. Under deferred withdrawals
    the extra demand served is at most d. Immediate withdrawals also preserve
    both bounds. Total supply and full demand days are therefore monotone.
    """
    low,high,step=(spec[k] for k in ("minimum_l","maximum_l","step_l"))
    count=(high-low)//step+1
    seen={}
    def at(i):
        if i not in seen:
            seen[i]=calculate(low+i*step)
        return seen[i]
    left,right=0,count
    while left<right:
        mid=(left+right)//2
        if at(mid)["within_targets"]:
            right=mid
        else:
            left=mid+1
    first=at(left) if left<count else None
    prior=at(left-1) if left else None
    require((first is None or first["within_targets"]) and (not prior or not prior["within_targets"]),
            "Capacity boundary check failed")
    return dict(targets=spec,grid_size=count,checked_capacities_l=sorted(low+i*step for i in seen),
                first_match=first,preceding_failure=prior,met_on_grid=bool(first))


def rainwater(spec,report):
    mapping(spec,"rainwater","station source observations roof demand opening_l capacities_l selected_l search")
    source=label(spec.get("source"),"daily rainfall source")
    station=label(spec.get("station"),"station",160)
    opening=count(spec.get("opening_l"),"initial litres",0,10**9)
    capacities=[count(c,"tank litres",max(1,opening),10**9)
                for c in sequence(spec.get("capacities_l"),"tank options",1,32)]
    require(len(set(capacities))==len(capacities),"Duplicate tank capacity")
    selected=count(spec.get("selected_l"),"selected capacity",1,10**9)
    require(selected in capacities,"Select a listed tank for daily reports")
    with localcontext() as context:
        context.prec=100
        area,coefficient,loss,roof=_roof(spec.get("roof"),report)
        data=_series(spec.get("observations"),spec.get("demand"),area,coefficient,loss)
        depth=sum(row[1] for row in data)
        wet=sum(1 for row in data if row[1]>0)
        gross=depth*area
        retained=sum(row[3] for row in data)
        first_loss=sum(min(row[1],loss)*area for row in data)
        other_loss=gross-first_loss-retained
        require(other_loss>=0,"Negative collection loss")
        options={}
        goals=_goals(spec["search"],opening) if "search" in spec else None
        for mode in _MODES:
            def calc(capacity):
                return _balance(data,opening,capacity,mode,goals)
            detail=_balance(data,opening,selected,mode,goals,True)
            result=dict(options=[calc(c) for c in sorted(capacities)],selected=detail)
            if goals:
                result["search"]=_minimum(spec["search"],calc)
            options[mode]=result
    return dict(station=station,source=source,first_date=data[0][0],last_date=data[-1][0],
                days=len(data),rain_days=wet,rain_mm=float(depth),roof=roof,demand=spec["demand"],
                gross_roof_l=float(gross),daily_loss_l=float(first_loss),other_loss_l=float(other_loss),
                collected_l=float(retained),selected_l=selected,modes=options,
                review_required=True,issue_allowed=False,
                assumptions=[
                    "Daily observed rainfall only. Gaps and patched station records are rejected.",
                    "A daily rain loss precedes the roof coefficient. One mm over one square metre gives one litre.",
                    "Deferred supply uses opening storage only. Excess water spills before the withdrawal.",
                    "Same-day supply draws on opening storage and today's collection before any spill.",
                    "Full service counts only positive-demand days. A day without demand breaks a shortfall run.",
                    "Capacities are usable litres. No leakage, pumping constraints or backup supply are included.",
                    "Coverage and slab areas are horizontal proxies. Verify actual connected roof drainage.",
                    "The sample cannot establish peak drainage flow, climate reliability or water quality."])


def rainwater_files(result):
    """Write machine-readable daily events and the capacity comparison."""
    daily=StringIO()
    rows=StringIO()
    measures=list(result["modes"]["deferred"]["options"][0])
    detail=list(result["modes"]["deferred"]["selected"]["daily"][0])
    writer=csv.writer(rows,lineterminator="\n")
    records=csv.writer(daily,lineterminator="\n")
    writer.writerow(["mode","role",*measures])
    records.writerow(["mode","capacity_l",*detail])
    for name,mode in result["modes"].items():
        for item in mode["options"]:
            writer.writerow([name,"option",*(item[key] for key in measures)])
        if "search" in mode:
            for tag in ("first_match","preceding_failure"):
                point=mode["search"][tag]
                if point:
                    writer.writerow([name,tag,*(point[key] for key in measures)])
        for entry in mode["selected"]["daily"]:
            records.writerow([name,result["selected_l"],*(entry[key] for key in detail)])
    return {"tank-balance.csv":daily.getvalue().encode(),"tank-options.csv":rows.getvalue().encode()}
