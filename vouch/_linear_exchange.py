"""Unissued straight-stock schedules for constant steel sections and bar centrelines."""
from collections import Counter,defaultdict
from hashlib import sha256
from math import ceil,fsum,isclose

from ._exchange_geometry import number,solids
from ._ifc43 import SCHEMA
from ._ifc_bars import _bar_fields
from ._ifc_civil import _json
from ._ifc_types import material_state,type_bindings
from ._section_profiles import _dimensions
from ._stock_allocation import Stick,allocate
from ._stock_common import _csv,_hash,_keys,_microns,_text


def _section(values):
    if not isinstance(values,dict):
        raise ValueError("Supply a cross-section for each stock item")
    shape = values.get("shape")
    if shape=="rebar":
        if set(values)-{"shape","diameter_mm","grade","surface"}:
            raise ValueError("Reinforcement stock needs diameter and explicit grade or surface where known")
        diameter = _microns(values.get("diameter_mm"))/1000
        attrs = {k:_text(v) for k,v in values.items() if k in ("grade","surface")}
        _bar_fields(attrs,SCHEMA)
        return dict(shape=shape,diameter_mm=diameter,**attrs)
    if shape not in ("rhs","chs","channel","angle","i","tee"):
        raise ValueError("Expected a supported sharp section, circular hollow section or reinforcing bar")
    fields = ["wall_thickness_mm"] if shape in ("angle","rhs","chs") else ["web_thickness_mm","flange_thickness_mm"]
    _keys(values,"shape","width_mm","depth_mm",*fields,*(["name"] if "name" in values else []))
    result = {k:_microns(values[k])/1000 for k in ["width_mm","depth_mm",*fields]}
    if "name" in values:
        result["name"] = _text(values["name"])
    profile = dict(shape=shape,**{k[:-1]:result[k]/1000 for k in fields})
    _dimensions(profile,result["width_mm"]/1000,result["depth_mm"]/1000)
    return dict(shape=shape,**result)


def _read_profile(body):
    element = body.element
    if element["type"]=="rebar":
        if body.shape=="circle":
            length,diameter = body.size[2],body.size[0]
        elif body.shape=="swept_disk":
            length,diameter = body.length,2*body.radius
        else:
            raise ValueError("A reinforcing bar needs a round section or full swept disk path")
        props = element.get("ifc_rebar",{})
        _bar_fields(props,SCHEMA)
        attrs = {k:props[k] for k in ("grade","surface") if k in props}
        return _section(dict(shape="rebar",diameter_mm=diameter*1000,**attrs)),length
    if body.shape!="section" or element["type"] not in ("beam","column","rafter","member","brace","purlin","pile"):
        raise ValueError("Stock checks require an explicit constant member section or a reinforcing bar")
    section = element["section_profile"]
    if "unconfirmed" in section:
        raise ValueError("Confirm all cross-section edge details before a stock trial")
    values = {k+"m" if k.endswith("_m") else k:(v*1000 if k.endswith("_m") else v)
              for k,v in section.items()}
    return _section(dict(width_mm=body.size[0]*1000,depth_mm=body.size[1]*1000,**values)),body.size[2]


def _tag(material,section):
    return _hash(dict(material=material,section=section))


def _demand(model,ids,step,kerf):
    if not isinstance(ids,list) or not 1<=len(ids)<=2000:
        raise ValueError("Select from 1 to 2000 member or bar IDs")
    bodies = solids(model)
    type_bindings(model,bodies)
    candidates = {b.id:b for b in bodies if b.shape=="section" or b.element["type"]=="rebar"}
    parts,needs = {},defaultdict(dict)
    for uid in ids:
        if _text(uid) in parts or uid not in candidates:
            raise ValueError("Repeated or unsupported stock member")
        body = candidates[uid]
        e = body.element
        if "material_layers" in e:
            raise ValueError("Layered stock is unsupported")
        material,mode = material_state(model,e)
        material = _text(material)
        profile,length = _read_profile(body)
        if not isclose(body.area*length,body.volume,rel_tol=1e-9):
            raise ValueError(f"{uid}: inconsistent member length and volume")
        if not isinstance(e.get("quantities",{}),dict):
            raise ValueError("Expected named member quantities")
        if e["type"]=="rebar" and "reinforcement_m" in e.get("quantities",{}):
            declared = number(e["quantities"]["reinforcement_m"])
            if not isclose(declared,length,rel_tol=1e-9,abs_tol=1e-9):
                raise ValueError(f"{uid}: length quantity differs from the bar centreline")
        tag = _tag(material,profile)
        raw = length*1e6
        # Remove sub-picometre float noise around an exact integer. All other
        # fractional stock increments round upwards without editing the model.
        um = round(raw) if abs(round(raw)-raw)<=1e-6 else raw
        reserved = step*ceil(um/step)
        needs[tag][uid] = reserved+kerf
        parts[uid] = dict(id=uid,type=e["type"],ifc_guid=e.get("ifc_guid"),assembly=e.get("parent"),
                         sources=e.get("sources",[]),material=material,material_from=mode,section=profile,
                         specification=tag,net_area_m2=body.area,net_volume_m3=body.volume,model_length_m=length,
                         length_basis="centreline" if e["type"]=="rebar" else "local Z",
                         rounded_mm=reserved/1000,addition_mm=max(0.,(reserved-raw)/1000),kerf_mm=kerf/1000)
    return parts,needs,sorted(candidates.keys()-parts.keys())


def _inventory(data,limit):
    if not isinstance(data,list) or len(data)>500:
        raise ValueError("Give a list of up to 500 stock lengths")
    groups,rows = defaultdict(list),{}
    total = 0
    for entry in data:
        _keys(entry,"id","source","material","section","length_mm","start_trim_mm","end_trim_mm","count")
        key = _text(entry["id"])
        _text(entry["source"])
        count = entry["count"]
        if key in rows or type(count) is not int or count<=0 or total+count>500:
            raise ValueError("Use unique stock IDs and up to 500 stock lengths")
        total += count
        length = _microns(entry["length_mm"])
        first,last = (_microns(entry[k+"_trim_mm"],allow_zero=True) for k in ("start","end"))
        if first+last>=length or length>limit:
            raise ValueError("Stock exceeds the stated limit or has no usable length after end trims")
        section = _section(entry["section"])
        tag = _tag(_text(entry["material"]),section)
        rows[key] = dict(entry,specification=tag,section=section)
        groups[tag].extend(Stick(key,i+1,length,first,last) for i in range(count))
    return rows,groups


def _ledger(stick,keys,stock,parts,kerf,reuse):
    cursor = stick.start
    for i,uid in enumerate(keys,1):
        part = parts[uid]
        length = _microns(part["rounded_mm"])
        if part["specification"]!=stock["specification"]:
            raise ValueError("Allocated stock changed the selected material or section")
        part["placement"] = dict(stock_id=stick.id,serial=stick.serial,position=i,
                                 start_mm=cursor/1000,end_mm=(cursor+length)/1000,
                                 after_kerf_mm=(cursor+length+kerf)/1000)
        cursor += length+kerf
    remaining = stick.length-stick.end-cursor
    nominal = fsum(parts[key]["model_length_m"]*1000 for key in keys)
    additional = fsum(parts[key]["addition_mm"] for key in keys)
    check = nominal+additional+(len(keys)*kerf+remaining+stick.start+stick.end)/1000
    if remaining<0 or not isclose(check,stick.length/1000,abs_tol=1e-8,rel_tol=1e-12):
        raise ValueError("Stock balance changed under the selected allowance rules")
    return dict(id=stick.id,serial=stick.serial,parts=keys,material=stock["material"],section=stock["section"],
                source=stock["source"],length_mm=stick.length/1000,start_trim_mm=stick.start/1000,
                end_trim_mm=stick.end/1000,model_mm=nominal,rounding_mm=additional,
                kerf_mm=len(keys)*kerf/1000,remainder_start_mm=cursor/1000,remainder_mm=remaining/1000,
                candidate_for_reuse=remaining>0 and remaining>=reuse)


def _cut_line(item):
    p = item.get("placement",{})
    return [item["id"],item["type"],item["ifc_guid"],item["assembly"],item["material"],item["section"]["shape"],
            item["specification"],item["length_basis"],item["model_length_m"],item["rounded_mm"],item["kerf_mm"],
            p.get("stock_id"),p.get("serial"),p.get("position"),p.get("start_mm"),p.get("end_mm"),
            p.get("after_kerf_mm"),item.get("unplaced"),"Review only"]


def linear_files(model,specification):
    """Allocate selected profiles and developed bar lengths on declared stock."""
    _keys(specification,"source","ids","kerf_mm","increment_mm","reuse_min_mm","max_stock_mm","stock")
    source = _text(specification["source"])
    kerf = _microns(specification["kerf_mm"],allow_zero=True)
    step = _microns(specification["increment_mm"])
    reuse = _microns(specification["reuse_min_mm"],allow_zero=True)
    limit = _microns(specification["max_stock_mm"])
    rows,available = _inventory(specification["stock"],limit)
    parts,needs,excluded = _demand(model,specification["ids"],step,kerf)

    by_stick = defaultdict(list)
    searches = []
    unplaced = []
    remaining = 120000
    for tag,requests in sorted(needs.items()):
        stock = available[tag]
        chosen,report = allocate(requests,stock,reuse,limit=min(remaining,60000))
        remaining -= report["visited"]
        searches.append(dict(specification=tag,**report))
        for uid,stick in chosen.items():
            by_stick[stick].append(uid)
        for uid in requests.keys()-chosen.keys():
            if not stock:
                reason = "No exact stock section and material"
            elif requests[uid]>max(s.capacity for s in stock):
                reason = "Exceeds every matching usable length including cut allowance"
            elif report["search_complete"]:
                reason = "Unplaced in the best allocation on the supplied stock"
            else:
                reason = "Unplaced at the search limit"
            unplaced.append(uid)
            parts[uid]["unplaced"] = reason

    opened = []
    for stick in sorted(by_stick,key=lambda b:(b.id,b.serial)):
        keys = sorted(by_stick[stick],key=lambda uid:(-parts[uid]["rounded_mm"],uid))
        opened.append(_ledger(stick,keys,rows[stick.id],parts,kerf,reuse))
    counts = Counter(b["id"] for b in opened)
    stock_rows = [dict(row,allocated=counts[key],unused=row["count"]-counts[key]) for key,row in sorted(rows.items())]
    if any(r["unused"]<0 for r in stock_rows) or sum(len(b["parts"]) for b in opened)+len(unplaced)!=len(parts):
        raise ValueError("Inconsistent stock or item count")

    metrics = ("length_mm","start_trim_mm","end_trim_mm","model_mm","rounding_mm","kerf_mm","remainder_mm")
    totals = {k:fsum(b[k] for b in opened) for k in metrics}
    totals.update(reusable_mm=fsum(b["remainder_mm"] for b in opened if b["candidate_for_reuse"]),
                  below_reuse_threshold_mm=fsum(b["remainder_mm"] for b in opened if not b["candidate_for_reuse"]),
                  selected_model_length_m=fsum(p["model_length_m"] for p in parts.values()),
                  selected_volume_m3=fsum(p["net_volume_m3"] for p in parts.values()))
    if not isclose(totals["length_mm"],fsum(totals[k] for k in metrics[1:]),rel_tol=1e-12,abs_tol=1e-7):
        raise ValueError("The complete stock balance does not reconcile")
    items = [parts[k] for k in sorted(parts)]
    complete = not unplaced
    report = dict(project_id=model.get("project_id"),source=source,source_sha256=model.get("source_sha256"),
                  model_sha256=_hash(model),specification_sha256=_hash(specification),
                  complete_selection=complete,unplaced=sorted(unplaced),unselected_candidates=excluded,
                  search_complete=all(s["search_complete"] for s in searches),searches=searches,
                  kerf_mm=kerf/1000,increment_mm=step/1000,reuse_min_mm=reuse/1000,max_stock_mm=limit/1000,
                  stock=stock_rows,pieces=items,opened=opened,totals=totals,review_required=True,issue_allowed=False,
                  scope="Review only. One saw allowance per piece including the last. End trims include their own losses. "
                        "No lap, bend deduction, welding, end connection or cutting process assumptions. "
                        "Verify grade, surface, condition and all stock records before any use.")
    fields = ["id","type","ifc_guid","assembly","material","shape","specification","length_basis","model_length_m",
              "rounded_mm","kerf_mm","stock_id","serial","position","start_mm","end_mm","after_kerf_mm","unplaced","status"]
    files = {"allocation.json":_json(report),"linear-cuts.csv":_csv(fields,map(_cut_line,items))}
    fields = ["id","serial","source","material",*metrics,"remainder_start_mm","candidate_for_reuse"]
    files["linear-stock.csv"] = _csv([*fields,"status"],([*(bar[k] for k in fields),"Review only"] for bar in opened))
    if complete:
        candidates = [dict(stock_id=b["id"],serial=b["serial"],start_mm=b["remainder_start_mm"],
                           length_mm=b["remainder_mm"],material=b["material"],section=b["section"])
                      for b in opened if b["candidate_for_reuse"]]
        files["offcuts.json"] = _json(dict(allocation_sha256=sha256(files["allocation.json"]).hexdigest(),candidates=candidates,
             review_required=True,issue_allowed=False,scope="Proposed remaining lengths. No confirmed physical stock."))
    return files
