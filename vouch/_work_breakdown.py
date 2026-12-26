"""A bounded, ordered installation work breakdown. Only leaf activities consume shifts."""
from datetime import date

from ._stock_common import _csv,_keys
from ._work_cost_data import label


def breakdown(rows,activities):
    """One explicit summary task tree. Preserve sibling order independently of sequence."""
    if not isinstance(rows,list) or not 1<=len(rows)<=512:
        raise ValueError("Supply one to 512 work packages")
    tasks = {t["id"]:t for t in activities}
    packages,parents = {},{}
    for row in rows:
        _keys(row,"id","title","children")
        name,title = label(row["id"]),label(row["title"])
        if name in packages or name in tasks:
            raise ValueError(f"{name}: repeated package or activity ID")
        keys = row["children"]
        if not isinstance(keys,list) or not 1<=len(keys)<=1023:
            raise ValueError(f"{name}: supply an ordered list of package children")
        for key in keys:
            child = label(key)
            if child in parents:
                raise ValueError(f"{child}: repeated work package assignment")
            parents[child] = name
        packages[name] = dict(id=name,title=title,children=list(keys))
    roots = packages.keys()-parents.keys()
    if len(roots)!=1 or parents.keys()!=(packages.keys()|tasks.keys())-roots:
        raise ValueError("Expected one work package root and one assignment per activity")
    root = roots.pop()
    order,paths,leaves = [],{},{}
    def walk(key,path):
        if key in paths or len(path)>24:
            raise ValueError("Repeated or excessive work package depth")
        paths[key] = [*path,key]
        if key in tasks:
            return [key]
        order.append(key)
        items = [leaf for child in packages[key]["children"] for leaf in walk(child,paths[key])]
        leaves[key] = items
        return items
    walk(root,[])
    if len(paths)!=len(packages)+len(tasks):
        raise ValueError("Disconnected work package cycle")

    # Count each boundary dependency once per affected ancestor. Do not
    # create summary dependencies that could change leaf scheduling.
    crossing = {k:dict(incoming=0,outgoing=0,internal=0) for k in packages}
    links = []
    for key,row in tasks.items():
        for prior in row["links"]:
            a,b = paths[prior][:-1],paths[key][:-1]
            shared = set(a)&set(b)
            common = next(k for k in reversed(a) if k in shared)
            for uid in shared:
                crossing[uid]["internal"] += 1
            for uid in set(a)-shared:
                crossing[uid]["outgoing"] += 1
            for uid in set(b)-shared:
                crossing[uid]["incoming"] += 1
            links.append(dict(prior=prior,activity=key,from_package=parents[prior],to_package=parents[key],
                              common_package=common,reason="predecessor" if prior in row["after"] else "shared crew"))

    summaries = {}
    for key in order:
        work = [tasks[k] for k in leaves[key]]
        start,end = min(t["start"] for t in work),max(t["end"] for t in work)
        days = (date.fromisoformat(end)-date.fromisoformat(start)).days+1
        crew_days = sum(t["duration"] for t in work)
        summaries[key] = dict(**packages[key],parent=parents.get(key),depth=len(paths[key]),
            start=start,end=end,calendar_days=days,elapsed_hours=24*(days-1)+9,
            active_days=len({d for t in work for d in t["shifts"]}),crew_shifts=crew_days,
            crews=sorted({t["crew"] for t in work}),zones=sorted({t["zone"] for t in work}),
            activities=leaves[key],critical_activities=[t["id"] for t in work if t["critical"]],
            targets=sum(len(t["targets"]) for t in work),products=sum(len(t["parts"]) for t in work),
            **crossing[key])
    spec = [packages[key] for key in order]
    return spec,dict(root=root,summaries=summaries,paths={k:p[:-1] for k,p in paths.items() if k in tasks},
                     dependencies=links)


def at_date(programme,day):
    """Scheduled visibility at the end of a project date. No observed completion data."""
    tasks = {row["id"]:row for row in programme["tasks"]}
    result = {}
    for key,row in programme["breakdown"]["summaries"].items():
        work = [tasks[k] for k in row["activities"]]
        done = [t for t in work if t["end"]<=day]
        state = "before_start" if day<row["start"] else "all_visible" if row["end"]<=day else "in_progress"
        result[key] = dict(state=state,activities_ended=len(done),activities=len(work),
                           visible_products=sum(len(t["parts"]) for t in done),products=row["products"],
                           elapsed_shifts=sum(d<=day for t in work for d in t["shifts"]),crew_shifts=row["crew_shifts"])
    return result


def tables(outline):
    names = ("id","title","parent","depth","start","end","calendar_days","elapsed_hours","active_days",
             "crew_shifts","targets","products","incoming","outgoing","internal")
    fields = ("prior","activity","from_package","to_package","common_package","reason")
    entries = outline["summaries"].values()
    return {
        "work-packages.csv":_csv([*names,"activities","critical_activities"],
            ([*(p[k] for k in names),len(p["activities"]),len(p["critical_activities"])] for p in entries)),
        "work-children.csv":_csv(("parent","position","child","kind"),
            ([p["id"],i,key,"package" if key in outline["summaries"] else "activity"]
             for p in entries for i,key in enumerate(p["children"],1))),
        "work-dependencies.csv":_csv(fields,([row[k] for k in fields] for row in outline["dependencies"])),
    }
