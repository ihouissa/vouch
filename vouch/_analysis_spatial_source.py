"""Resolve one mechanical case and split members without moving its actions."""
from __future__ import annotations

from .analysis import AnalysisError
from ._analysis_loads import _keys, _label, fingerprint


def source_basis(study,combination,*,purpose):
    from .analysis_studies import run_study

    _keys(study,("operation","input","revision","source"))
    op=study["operation"]
    if op not in ("space_frame","profile_frame","warehouse_space","spatial_cases"):
        raise AnalysisError("Select a linear spatial source for "+purpose+" actions")
    _label(combination,"mechanical combination")
    source=run_study(study)["result"]
    data=study["input"]
    if op in ("space_frame","profile_frame"):
        if combination!="static":
            raise AnalysisError("Use static for a single spatial study")
        physical=source["basis"] if op=="profile_frame" else data
        members=physical["members"]
        nodes=physical["nodes"]
        segments={key:{key:[0.,1.]} for key in members}
        line=(data["uniform"] if op=="profile_frame"
              else {key:m["uniform"] for key,m in members.items() if "uniform" in m})
        loads=dict(nodal=data["loads"],uniform=line)
        supports,boundary=data["supports"],data.get("boundary")
        factors=None
        mechanical=source
    else:
        if combination not in source["combinations"]:
            raise AnalysisError("Select a mechanical combination in the source")
        selected=source["combinations"][combination]
        mechanical=selected["results"]
        factors=selected["factors"]
        loads=selected["loads"]
        physical=source["basis"]["model"] if op=="warehouse_space" else source["basis"]
        members,supports=physical["members"],physical["supports"]
        boundary=physical.get("boundary")
        nodes,segments=source["nodes"],source["segments"]
    if any(k.startswith("@"+purpose+"/") for k in (*nodes,*mechanical["members"])):
        raise AnalysisError("Reserve @"+purpose+"/ for new subdivisions")
    clean={key:{k:v for k,v in item.items() if k!="uniform"} for key,item in members.items()}
    info=dict(operation=op,revision=study["revision"],combination=combination,factors=factors,
              study_sha256=fingerprint(study),nodes=nodes,members=clean,segments=segments,
              supports=supports,boundary=boundary,mechanical_loads=loads,
              mechanical_sha256=fingerprint(mechanical),warnings=source.get("warnings",[]),
              review_required=True,issue_allowed=False)
    info["basis_sha256"]=fingerprint(dict(schema="spatial-"+purpose+"-v1",**info))
    return info,mechanical


def split_source(basis,mechanical,extra,*,purpose):
    nodes=dict(basis["nodes"])
    pieces,sources,segments,locations={},{},{},{}
    source_lines=basis["mechanical_loads"]["uniform"]
    for index,(key,member) in enumerate(sorted(basis["members"].items())):
        segments[key]={}
        bounds=basis["segments"][key]
        endpoints={}
        for uid,(a,b) in bounds.items():
            part=mechanical["members"][uid]
            endpoints[a]=part["start"]
            endpoints[b]=part["end"]
        cuts=sorted(set(endpoints)|extra[key])
        for i,t in enumerate(cuts[1:-1]):
            if t not in endpoints:
                node=f"@{purpose}/node/{index}/{i}"
                left,right=nodes[member["start"]],nodes[member["end"]]
                nodes[node]=[(1.-t)*x+t*y for x,y in zip(left,right)]
                endpoints[t]=node
            locations[key,t]=endpoints[t]
        for i,(a,b) in enumerate(zip(cuts,cuts[1:])):
            original=next(k for k,(lo,hi) in bounds.items() if lo<=a<b<=hi)
            uid=original if list(bounds[original])==[a,b] else f"@{purpose}/member/{index}/{i}"
            piece=dict(member,start=endpoints[a],end=endpoints[b])
            if member["kind"]=="frame":
                left,right=member["joints"]
                piece.update(joints=[left if a==0. else "rigid",right if b==1. else "rigid"])
                if original in source_lines:
                    piece["uniform"]=source_lines[original]
            pieces[uid]=piece
            sources[uid]=original
            segments[key][uid]=[a,b]
        if len(pieces)>384 or len(nodes)>160:
            raise AnalysisError("Use fewer cuts within the 160 node and 384 element limits")
    return nodes,pieces,sources,segments,locations


def response_difference(baseline,results):
    """Compare only coordinates present in the selected mechanical case."""
    measures={}
    for key in ("displacements","reactions"):
        deltas={uid:[None if x is None else x-y for x,y in zip(results[key][uid],reference)]
                for uid,reference in baseline[key].items()}
        measures[key]=deltas
    return measures
