"""Trade schedules, option workbooks and parsed draft programme exchanges."""
from __future__ import annotations

from .schedule_checks import check_project_xml, check_xer
from .civil_options import COLUMNS


def _tables(study):
    summary=[["Option","Currency","Price date","Total","Baseline","Cost change","Start","Finish",
              "Finish shift (calendar days)","Crew shifts","Crew delay days","Source"]]
    bill=[["Option","Activity","Scope","Trade","Rate ID","Measure","Unit","Measured","Order","Unit cost",
           "Labour hours","Plant hours","Material","Labour","Plant","Unrounded line","Cost","Parts"]]
    sources=[["Option","Component","Kind","Measure","Quantity","Source","Inputs","Evidence"]]
    tasks=[["Option","ID","Activity","Crew","Start","Finish","Shifts","Float","Logic start","Delay days",
            "Critical","Predecessors","Added crew links","Parts","Hold source"]]
    rates=[[key for key in COLUMNS]+["unit_cost"]]
    trades=[["Option","Trade","Cost","Baseline","Change"]]
    changes=[["Option","Rate ID","Unit","Quantity change","Cost change"]]
    basis=[["Field","Value"],["Basis",study["source"]],["Currency",study["currency"]],
           ["Price date",study["as_of"]],["Calendar",str(study["calendar"])]]
    basis.extend(["Included",item] for item in study["scope"])
    basis.extend(["Excluded",item] for item in study["exclusions"])
    basis.extend(["Assumption",item] for item in study["assumptions"])
    basis.extend(["Issue "+e["id"],e["reason"]] for e in study["errors"])
    for r in study["rates"].values():
        rates.append([r[k] for k in COLUMNS]+[r["unit_cost"]])
    for key,option in study["options"].items():
        p=option["programme"]
        delta=option.get("difference",{})
        summary.append([key,study["currency"],study["as_of"],option["total"],study["baseline"],
                        delta.get("cost"),p["first_shift"],p["finish"],delta.get("finish_calendar_days"),
                        p["crew_shifts"],p["crew_delay_calendar_days"],option["source"]])
        for row in option["lines"]:
            bill.append([key]+[row[k] for k in ("activity","scope","trade","rate_id","metric","unit","quantity",
                                                "order_quantity","unit_cost","labour_h","plant_h","material_cost",
                                                "labour_cost","plant_cost","unrounded_cost","cost")]+
                        [", ".join(row["parts"])])
        for name,d in option["parts"].items():
            for metric,quantity in d["quantities"].items():
                source=d["inputs"]
                sources.append([key,name,source["kind"],metric,float(quantity),source["source"],
                                _compact(source),_compact(d["evidence"])])
        for task in p["tasks"]:
            tasks.append([key]+[task[k] for k in ("id","title","crew","start","end","duration","float_days",
                                                  "logic_start","delay_days","critical")]+
                         [", ".join(task[k]) for k in ("after","crew_links","parts")]+[task.get("source")])
        for trade in sorted(set(option["trade_cents"])|set(delta.get("trade_cents",{}))):
            amount=option["trade_cents"].get(trade,0)/100
            diff=delta.get("trade_cents",{}).get(trade)
            trades.append([key,trade,amount,study["baseline"],None if diff is None else diff/100])
        for change in delta.get("rates",[]):
            changes.append([key,change["rate_id"],study["rates"][change["rate_id"]]["unit"],
                            change["quantity"],change["cents"]/100])
    return dict(Schemes=summary,Bill=bill,TradeDelta=trades,RateDelta=changes,Components=sources,
                Programme=tasks,Rates=rates,Basis=basis)


def _compact(value):
    text=str(value)
    return text if len(text)<=8000 else "See report.json for the complete source record."


def scheme_files(study):
    from .reports import tabular_files
    from .schedule_files import project_xml,xer
    files={}
    for key,data in tabular_files(_tables(study)).items():
        file={"schedules.xlsx":"schemes.xlsx","schemes.csv":"schemes-summary.csv"}.get(key,"schemes-"+key)
        files[file]=data
    entries={}
    errors=[]
    for i,(name,option) in enumerate(study["options"].items(),1):
        key=f"scheme-{i:03d}"
        plan=option["programme"]
        xml=project_xml(plan)
        checks=check_project_xml(xml,plan)
        files[key+".xml"]=xml
        entries[key]=dict(id=name,project_xml=checks)
        try:
            raw=xer(plan)
            # The shared schedule writer defaults to NZD. Keep its dated
            # task subset and set the common scenario currency in ERMHDR.
            first,tail=raw.split(b"\r\n",1)
            body=first.rsplit(b"\t",1)[0]+b"\t"+study["currency"].encode("ascii")+b"\r\n"+tail
            entries[key]["xer"]=check_xer(body,plan,study["currency"])
            files[key+".xer"]=body
        except UnicodeEncodeError:
            errors.append(dict(id=name,reason="XER requires CP1252 task names. The XML keeps full text."))
    return files,dict(options=entries,external_import=False,
                      limitations="Draft schedule exchanges. XER omits calendar exceptions, resources and costs."),errors
