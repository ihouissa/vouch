"""Exact assignment of whole temporary components from interchangeable lots."""
from collections import deque
from dataclasses import dataclass
from math import isfinite

from ._stock_common import _keys,_text,_microns

MAX_PARTS = 1000
ROLES = frozenset({"stud","rail","prop","inclined_prop","standard","ledger","transom","deck","guard","toe","brace"})


def _names(names):
    if not isinstance(names,list) or not 1<=len(names)<=256:
        raise ValueError("List the eligible lots or part roles")
    keys = sorted(_text(k) for k in names)
    if len(keys)!=len(set(keys)):
        raise ValueError("Duplicate lot or role in eligibility selection")
    return keys


def _pair(values):
    if not isinstance(values,list) or len(values)!=2:
        raise ValueError("Supply both section dimensions or both ends of the length range")
    return tuple(_microns(v)/1000 for v in values)


def inventory(stock):
    if not isinstance(stock,list) or not 1<=len(stock)<=256:
        raise ValueError("Select one to 256 whole component lots with explicit counts")
    result = {}
    for row in stock:
        _keys(row,"id","source","count","material","section_mm","length_range_mm","roles")
        key = _text(row["id"])
        if key in result or len(key)>255:
            raise ValueError("Supply unique stock IDs up to 255 characters")
        low,high = _pair(row["length_range_mm"])
        roles = _names(row["roles"])
        count = row["count"]
        if (low>high or type(count) is not int or not 0<=count<=1_000_000 or not set(roles)<=ROLES):
            raise ValueError(f"{key}: check stock roles, available count and length range")
        result[key] = dict(id=key,source=_text(row["source"]),material=_text(row["material"]),
                           section_mm=list(_pair(row["section_mm"])),length_range_mm=[low,high],
                           roles=roles,count=count)
    return {k:result[k] for k in sorted(result)}


@dataclass(frozen=True)
class Requirement:
    role: str
    material: str
    width: float
    depth: float
    allowed: tuple
    source: str

    @classmethod
    def read(cls,role,row,lots):
        _keys(row,"material","section_mm","allowed","source")
        options = _names(row["allowed"])
        if role not in ROLES or not set(options)<=lots.keys():
            raise ValueError("Unknown role or stock lot in the supplied eligibility rules")
        return cls(role,_text(row["material"]),*_pair(row["section_mm"]),tuple(options),_text(row["source"]))

    def record(self,key,length,lots):
        if not isfinite(length) or not .001<=length<=100000:
            raise ValueError(f"{key}: requested part length must be between 0.001 and 100000 mm")
        eligible,excluded = [],{}
        for choice in self.allowed:
            item = lots[choice]
            low,high = item["length_range_mm"]
            reasons = []
            if self.role not in item["roles"]:
                reasons.append("role")
            if item["material"]!=self.material:
                reasons.append("material")
            if item["section_mm"]!=[self.width,self.depth]:
                reasons.append("section")
            if length<low-1.e-9 or length>high+1.e-9:
                reasons.append("length")
            if reasons:
                excluded[choice] = reasons
            else:
                eligible.append(choice)
        return dict(id=key,role=self.role,source=self.source,material=self.material,
                    section_mm=[self.width,self.depth],length_mm=length,
                    allowed_lots=list(self.allowed),eligible_lots=eligible,ineligible_lots=excluded)


def _path(roots,eligible,capacities,owners):
    # Breadth-first alternating paths. Store a lot once regardless of its
    # capacity. At a full lot any one of its owners could be reassigned.
    queue = deque(roots)
    demands = set(roots)
    predecessor = {}
    while queue:
        key = queue.popleft()
        for lot in eligible[key]:
            if lot in predecessor:
                continue
            predecessor[lot] = key
            if len(owners[lot])<capacities[lot]:
                return lot,predecessor,demands
            for current in sorted(owners[lot]):
                if current not in demands:
                    queue.append(current)
                    demands.add(current)
    return None,predecessor,demands


def match(eligible,capacities):
    """Maximum cardinality matching with a checkable capacity deficit witness."""
    assigned = {}
    owners = {k:set() for k in capacities}
    for key in sorted(eligible,key=lambda k:(len(eligible[k]),k)):
        lot,previous,_ = _path([key],eligible,capacities,owners)
        while lot is not None:
            part = previous[lot]
            old = assigned.get(part)
            if old is not None:
                owners[old].remove(part)
            owners[lot].add(part)
            assigned[part] = lot
            lot = old
    missing = sorted(eligible.keys()-assigned.keys())
    if not missing:
        return assigned,None
    # Reach all equivalent positions and full lots from all unmatched
    # requests. No other permissible assignment can exceed this supply.
    end,available,required = _path(missing,eligible,capacities,owners)
    count = sum(capacities[k] for k in available)
    if end is not None or len(required)-count!=len(missing):
        raise ValueError("Could not establish the whole component stock deficit")
    return assigned,dict(required_ids=sorted(required),eligible_lots=sorted(available),
                         demand=len(required),supply=count,deficit=len(missing))


def allocate(parts,lots):
    """Retain every requested part, including those for which no lot fits."""
    options = {p["id"]:p["eligible_lots"] for p in parts}
    if len(parts)!=len(options) or not 1<=len(parts)<=MAX_PARTS:
        raise ValueError("Select one to 1,000 unique whole component positions")
    count = {k:row["count"] for k,row in lots.items()}
    assigned,witness = match(options,count)
    used = {k:0 for k in lots}
    for item in sorted(parts,key=lambda r:r["id"]):
        key = assigned.get(item["id"])
        if key is not None:
            used[key] += 1
        item.update(lot=key,serial=used.get(key),allocated=key is not None)
    summary = [dict(row,allocated=used[k],remaining=count[k]-used[k]) for k,row in lots.items()]
    return dict(inventory=summary,unallocated=sorted(options.keys()-assigned.keys()),capacity_check=witness)
