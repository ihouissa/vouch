"""Additional BCF check for reviewed one-to-many component replacements."""
from collections import defaultdict
from math import fsum

from ._exchange_geometry import solids


def _families(data,before,after,old_ids,new_ids,report):
    if (not isinstance(data,dict)
            or data.keys()!={"source","baseline_ifc_sha256","current_ifc_sha256","members"}):
        raise ValueError("Supply the split source, both checked IFC digests and a member map")
    source = data["source"]
    if not isinstance(source,str) or not source.isprintable() or not source.strip() or len(source)>512:
        raise ValueError("A reviewed split map needs a source")
    if any(data[k]!=report[k] for k in ("baseline_ifc_sha256","current_ifc_sha256")):
        raise ValueError("The split map must match both IFC digests from the audit")
    if ("focus" in report["options"] or report["options"]["cross_source_only"] or report["options"]["include_spaces"]
            or report["excluded_pairs"] or report["retired_exclusions"]):
        raise ValueError("Split review requires checks of all physical pairs without exclusions")
    members = data["members"]
    if not isinstance(members,dict) or not members or not all(isinstance(k,str) for k in members):
        raise ValueError("Supply a set of prior IDs and all their replacements")
    old = {b.id:b for b in solids(before)}
    new = {b.id:b for b in solids(after)}
    parents = defaultdict(set)
    for body in new.values():
        if isinstance(body.element.get("parent"),str):
            parents[body.element["parent"]].add(body.id)
    prior_guids = set(old_ids.values())
    present_guids = set(new_ids.values())
    records = []
    index = {}
    for parent in sorted(members):
        group = members[parent]
        if (parent not in old or parent in new or old_ids[parent] in present_guids
                or old[parent].element["type"]=="space"):
            raise ValueError(f"{parent}: expected a removed physical parent")
        if (not isinstance(group,list) or len(group)<2 or not all(isinstance(i,str) for i in group)
                or len(group)!=len(set(group)) or set(group)!=parents[parent]):
            raise ValueError(f"{parent}: supply every distinct child of the prior member")
        for key in group:
            if (key in index or key in old or new_ids[key] in prior_guids or new[key].element["type"]=="space"):
                raise ValueError(f"{key}: a split child must be a new physical product")
            index[key] = parent
        volume = fsum(new[key].volume for key in group)
        records.append(dict(parent=parent,prior_guid=old_ids[parent],
                            children=[dict(id=k,guid=new_ids[k]) for k in sorted(group)],
                            prior_volume_m3=old[parent].volume,current_volume_m3=volume,
                            volume_change_m3=volume-old[parent].volume))
    return records,index


def split_review(data,before,after,old_ids,new_ids,report,current):
    """Group the observed contacts without creating a Cartesian product of child IDs."""
    records,index = _families(data,before,after,old_ids,new_ids,report)
    prior_name = {guid:key for key,guid in old_ids.items()}
    omitted = set(current["omitted_spaces"])
    for key,guid in new_ids.items():
        if guid in prior_name and key not in omitted:
            index[key] = prior_name[guid]
    available = set(index.values())
    groups = defaultdict(list)
    extra = []
    for row in current["issues"]:
        components = [index.get(key) for key in row["elements"]]
        item = dict(issue_id=row["id"],elements=row["elements"],prior_elements=components,
                    kind=row["kind"],depth_m=row["depth_m"],gap_m=row["gap_m"],
                    mesh_uncertainty_m=row["mesh_uncertainty_m"])
        if None in components or components[0]==components[1]:
            extra.append(item)
        else:
            groups[tuple(sorted(components))].append(item)
    counts = dict(detected=0,not_detected=0,missing_products=0)
    topics = []
    for topic in report["topics"]:
        pair = topic["prior_elements"]
        actual = groups.pop(tuple(sorted(pair)),[])
        if actual:
            state = "detected"
        elif set(pair)<=available:
            state = "not_detected"
        else:
            state = "missing_products"
        counts[state] += 1
        topics.append(dict(topic=topic["topic"],prior_elements=pair,check=state,contacts=actual))
    extra.extend(item for group in groups.values() for item in group)
    return dict(source=data["source"],counts=counts,reviewed_splits=records,topics=topics,
                unmatched_contacts=extra,physical_contacts=len(current["issues"]),issue_allowed=False,
                scope="Explicit parent changes. The original BCF selections and workflow states remain separate.")
