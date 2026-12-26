"""Project a real footing bar layout into trial column base hardware geometry."""
from __future__ import annotations

from copy import deepcopy
from itertools import product
import math

from .analysis import AnalysisError,_number,np
from ._analysis_loads import _keys,_label
from ._analysis_end_plate import _criteria
from ._analysis_rebar import straight_reinforcement
from ._exchange_geometry import solid


def validate(definition):
    _keys(definition,("source","plate","anchor","assumption","tension_stiffness_N_m","contact_stiffness_Pa_m",
                      "link_connections","shear_model","search"),("limits",))
    _label(definition["source"],"base plate trial")
    _criteria(definition.get("limits"))
    if (definition["assumption"]!="rigid_unpreloaded_no_friction" or definition["link_connections"]!="unresolved"
            or definition["shear_model"]!="equal_bolt_stiffness"):
        raise AnalysisError("Use a rigid unpreloaded plate, equal shear springs and unresolved link connections")
    for key in ("tension_stiffness_N_m","contact_stiffness_Pa_m"):
        _number(definition[key],key,positive=True)
    a,p=definition["anchor"],definition["plate"]
    _keys(a,("material","density_kg_m3","diameter_m","hole_m","embedment_m","projection_m","head_outer_m",
             "head_height_m","collar_outer_m","collar_inner_m","collar_height_m"))
    _keys(p,("material","density_kg_m3","thickness_m"))
    for record in (a,p):
        _label(record["material"],"base plate or anchor material")
        for key,value in record.items():
            if key!="material":
                _number(value,key,positive=True)
    if not (a["diameter_m"]<a["collar_inner_m"]<=a["hole_m"]<a["collar_outer_m"]
            and a["head_outer_m"]>a["diameter_m"] and a["embedment_m"]>a["head_height_m"]
            and a["projection_m"]>=a["collar_height_m"]):
        raise AnalysisError("Check rod, plate hole, collar, head, embedment and projection dimensions")
    grid=definition["search"]
    _keys(grid,("x_offsets_m","y_offsets_m","minimum_clear_m"))
    _number(grid["minimum_clear_m"],"minimum geometric margin",positive=True)
    for name in ("x_offsets_m","y_offsets_m"):
        values=grid[name]
        if not isinstance(values,list) or not 1<=len(values)<=64:
            raise AnalysisError("Give one to 64 distinct offsets per base plate axis")
        for v in values:
            _number(v,"anchor offset",positive=True)
        if values!=sorted(set(values)):
            raise AnalysisError("The anchor offset grid must be strictly increasing")


def _column(frame,model,key,pad):
    prefix=pad["physical"]["id"].removesuffix("-footing")+"-column"
    ids=[prefix+"-"+side for side in ("inside","outside","web")]
    if any(uid not in model for uid in ids):
        raise AnalysisError("Provide a fitted three-part I column at "+key)
    xyz=np.asarray(frame["nodes"][key])
    area=[]
    for uid in ids:
        item=model[uid]
        if item["type"]!="plate" or math.dist(item["axes"][1],[0.,0.,1.])>1.e-10:
            raise AnalysisError("Use vertical split column parts")
        if abs(item["origin"][2]-xyz[2])>1.e-8:
            raise AnalysisError("The fitted column bottom differs from its support")
        for x,z in product((0.,item["size"][0]),(0.,item["size"][2])):
            area.append(np.asarray(item["origin"])+np.array([x,0.,z])@item["axes"])
    Q=np.asarray(pad["physical"]["axes"])
    p=pad["column_centre_m"]
    centre=pad["physical"]["origin"]+np.asarray(p)@Q
    if math.dist(xyz,centre)>1.e-7:
        raise AnalysisError("The base patch and physical column centres differ at "+key)
    width,height=pad["column_patch_m"]
    column=(np.asarray(area)-centre)@Q.T
    if max(abs(column[:,0]))>width/2.+1.e-9 or max(abs(column[:,1]))>height/2.+1.e-9:
        raise AnalysisError("The column base extends beyond its declared plate at "+key)
    return ids,np.min(area,axis=0),np.max(area,axis=0),centre


def _gap(points,bottom,top,radius,bars):
    """Distance from a vertical capsule to each horizontal reinforcement capsule."""
    lo,hi,r=bars
    start=np.column_stack([points,np.full(len(points),bottom)])
    end=np.column_stack([points,np.full(len(points),top)])
    difference=np.maximum(start[:,None]-hi,lo-end[:,None])
    return np.min(np.linalg.norm(np.maximum(0.,difference),axis=2)-r-radius,axis=1)


def _screen(definition,pad,geo,lo,hi,centre):
    a=definition["anchor"]
    grid=definition["search"]
    Q=np.asarray(pad["physical"]["axes"])
    L,W,H=pad["physical"]["size"]
    cx,cy,_=pad["column_centre_m"]
    width,height=pad["column_patch_m"]
    bars=list(geo["bars"].values())
    points=(np.array([b["start_m"] for b in bars]),np.array([b["end_m"] for b in bars]),
            np.array([b["diameter_m"]*.5 for b in bars]))
    trials=np.array(list(product(grid["x_offsets_m"],grid["y_offsets_m"])))
    if len(trials)*len(bars)>450000:
        raise AnalysisError("Reduce the candidate grid or bar count for the base clearance trial")
    pairs=(trials[:,None,:]*np.array([[-1.,-1.],[1.,-1.],[-1.,1.],[1.,1.]])).reshape(-1,2)
    collar=a["collar_outer_m"]/2.
    head=a["head_outer_m"]/2.
    outer=max(collar,head)
    shaft=a["diameter_m"]/2.
    coords=pairs+[cx,cy]
    world=centre[:2]+pairs@Q[:2,:2]
    bottom=H-a["embedment_m"]
    joint=bottom+a["head_height_m"]
    gap=np.maximum(world-hi[:2],lo[:2]-world)
    available={
        "column":np.linalg.norm(np.maximum(0.,gap),axis=1)-collar,
        "plate_edge":np.min([width/2.,height/2.]-abs(pairs),axis=1)-collar,
        "other_anchor":np.minimum(abs(pairs[:,0]),abs(pairs[:,1]))*2.-2.*outer,
        "head_to_host":np.minimum(bottom,np.min(np.minimum(coords,[L,W]-coords),axis=1)-head),
        "shaft_to_bar":_gap(coords,joint,H,shaft,points),
        "head_to_bar":_gap(coords,bottom,joint,head,points),
    }
    margins={k:v.reshape(-1,4).min(axis=1) for k,v in available.items()}
    weakest=np.min(list(margins.values()),axis=0)
    # Resolve subnanometre numerical ties by the larger offset radius,
    # then the larger X and Y offsets. The unrounded margin controls acceptance.
    valid=np.flatnonzero(weakest>=grid["minimum_clear_m"]-1.e-12)
    indices=valid if len(valid) else np.arange(len(trials))
    best=max(indices,key=lambda j:(round(float(weakest[j]),10),round(float(trials[j]@trials[j]),12),*trials[j]))
    return dict(checked=len(trials),feasible=len(valid),offsets_m=trials[best].tolist(),
                margin_m=float(weakest[best]),clearances_m={k:float(v[best]) for k,v in margins.items()},
                xy_m=pairs[4*best:4*best+4].tolist())


def layouts(definition,frame,struct,pads,plans):
    models={blob["id"]:blob for blob in struct["elements"]}
    cache={}
    records={}
    for key,pad in pads.items():
        host=pad["physical"]
        ids,lo,hi,centre=_column(frame,models,key,pad)
        bars=straight_reinforcement(**plans[key]["job"]["input"])
        # Translation does not alter any geometry in the plate plane.
        slot=(pad["type"],tuple(np.ravel(host["axes"])),tuple(pad["column_patch_m"]),
              tuple(pad["column_centre_m"]),tuple(lo-centre),tuple(hi-centre))
        if slot not in cache:
            cache[slot]=_screen(definition,pad,bars,lo,hi,centre)
        record=deepcopy(cache[slot])
        record.update(column_parts=ids,footing_id=host["id"],plate_id=host["id"].removesuffix("-footing")+"-base",
                      origin_m=centre.tolist(),axes=host["axes"],size_m=pad["column_patch_m"])
        records[key]=record
    return records


def _hardware(record,definition):
    """Local Z points up. The plate underside coincides with the support plane."""
    base=record["plate_id"]
    host=record["footing_id"]
    origin,Q=np.asarray(record["origin_m"]),np.asarray(record["axes"])
    w,h=record["size_m"]
    plate,anchor=definition["plate"],definition["anchor"]
    t=plate["thickness_m"]
    d,hole=anchor["diameter_m"],anchor["hole_m"]
    embed,projection=anchor["embedment_m"],anchor["projection_m"]
    head,depth=anchor["head_outer_m"],anchor["head_height_m"]
    ring,rise=anchor["collar_outer_m"],anchor["collar_height_m"]
    source=definition["source"]
    def part(uid,role,x,y,z,size,material,**extras):
        return dict(id=uid,type=role,material=material,origin=(origin+np.array([x,y,z])@Q).tolist(),
                    axes=Q.tolist(),size=size,sources=[source],**extras)
    product=part(base,"plate",-w/2.,-h/2.,0.,[w,h,t],plate["material"],openings=[])
    items=[product]
    connections=[]
    excluded=[]
    for index,(x,y) in enumerate(record["xy_m"],1):
        shaft=base+f"-rod-{index:02}"
        product["openings"].append(dict(id=shaft+"-bore",origin=[x+(w-hole)/2.,y+(h-hole)/2.],size=[hole,hole],
                                        cylinder=True,filling=shaft,sources=[source]))
        rod=part(shaft,"bolt",x-d/2.,y-d/2.,depth-embed,
                 [d,d,embed-depth+t+projection],anchor["material"],cylinder=True)
        tip=part(shaft+"-head","anchor-head",x-head/2.,y-head/2.,-embed,
                 [head,head,depth],anchor["material"],cylinder=True)
        washer=part(shaft+"-collar","washer",x-ring/2.,y-ring/2.,t,
                    [ring,ring,rise],anchor["material"],
                    section_profile=dict(shape="chs",wall_thickness_m=(ring-anchor["collar_inner_m"])/2.))
        items.extend((rod,tip,washer))
        excluded.extend(((shaft,host),(tip["id"],host)))
        for tag,other in (("seat",base),("end",tip["id"]),("ring",washer["id"])):
            connections.append({"id":shaft+"-"+tag,"from":shaft,"to":other,"source":source})
    return items,connections,excluded


def _trim_columns(parts,record,definition,density):
    source=definition["source"]
    t=definition["plate"]["thickness_m"]
    changes={}
    for uid in record["column_parts"]:
        part=parts[uid]
        initial=solid(part)
        if t>=part["size"][1]:
            raise AnalysisError("The plate height consumes a column component")
        part["size"][1]-=t
        part["origin"][2]+=t
        for hole in part.get("openings",[]):
            hole["origin"][1]-=t
            if hole["origin"][1]<=0.:
                raise AnalysisError("The base plate trim reaches a knee opening")
        part["sources"].append(source)
        final=solid(part)
        removed=initial.volume-final.volume
        if not math.isclose(removed,part["size"][0]*part["size"][2]*t,rel_tol=1.e-8,abs_tol=1.e-12):
            raise AnalysisError("The trimmed column has inconsistent net steel volume")
        changes[uid]=dict(trim_m=t,removed_m3=removed,removed_kg=removed*density)
    return changes


def _trim_links(parts,solved,earlier,definition):
    """Reserve vertical clearance even if a rod projects beneath a diagonal."""
    a=definition["anchor"]
    z=definition["plate"]["thickness_m"]+a["projection_m"]
    gap=max(earlier["clearance_m"],definition["search"]["minimum_clear_m"])
    step=earlier["increment_m"]
    changes={}
    for uid,link in solved["links"].items():
        ends=[i for i,k in enumerate(("start_joint_m","end_joint_m")) if abs(link[k][2])<1.e-8]
        if not ends:
            continue
        part=parts[uid]
        before=solid(part)
        minimum=min(v[2] for v in before.vertices())
        if minimum>=z+gap:
            continue
        axis=np.asarray(part["axes"][2])
        if len(ends)!=1 or abs(axis[2])<1.e-8:
            raise AnalysisError("The base clearance trial requires a rising or falling diagonal")
        start=ends[0]==0
        side="start" if start else "end"
        if (axis[2]>0.)!=start:
            raise AnalysisError("A supported brace end differs from its fitted physical axis")
        count=math.ceil((z+gap-minimum+1.e-9)/(abs(axis[2])*step))
        extra=count*step
        resulting_cut=link[side+"_m"]+extra
        fraction=(part["size"][2]-extra)/link["original_length_m"]
        if resulting_cut>earlier["maximum_end_m"]+1.e-11 or fraction<earlier["minimum_retained_fraction"]-1.e-11:
            raise AnalysisError("A diagonal exceeds the original end or retained-length bound at "+uid)
        if start:
            part["origin"]=(np.asarray(part["origin"])+extra*axis).tolist()
        part["size"][2]-=extra
        part["sources"].append(definition["source"])
        after=solid(part)
        margin=min(v[2] for v in after.vertices())-z
        if margin<gap or margin-abs(axis[2])*step>gap+2.e-9:
            raise AnalysisError("The diagonal clearance or minimum increment check failed")
        changes[uid]=dict(side=side,additional_steps=count,additional_m=extra,cumulative_cut_m=resulting_cut,
                          retained_fraction=fraction,net_length_m=part["size"][2],upper_envelope_m=z,
                          vertical_gap_m=margin,previous_gap_m=minimum-z,removed_m3=before.volume-after.volume,
                          removed_kg=(before.volume-after.volume)*link["density_kg_m3"],connection_status="unresolved")
    return changes


def assemble(records,definition,space,steel,pads,earlier):
    from .exchange import clashes
    model=deepcopy(steel["detail_model"])
    if model["project_id"]!=pads["detail_model"]["project_id"]:
        raise AnalysisError("The pad and steel geometry belong to different projects")
    model["elements"].extend(deepcopy(pads["detail_model"]["elements"]))
    items={p["id"]:p for p in model["elements"]}
    if len(items)!=len(model["elements"]):
        raise AnalysisError("Duplicate physical IDs across the frame and foundation")
    profiles=space["input"]["profiles"]
    density={uid:profiles["materials"][group["material"]]["density_kg_m3"]
             for group in profiles["groups"].values() for uid in group["members"]}
    bars=[(obj["id"],obj["parent"]) for obj in model["elements"] if obj["type"]=="rebar"]
    anchors=[]
    cuts={}
    volumes={"plate":[],"bolt":[],"washer":[],"anchor-head":[]}
    for key,record in records.items():
        uid=record["footing_id"].removesuffix("-footing")+"-column"
        cuts.update(_trim_columns(items,record,definition,density[uid]))
        hardware,links,excluded=_hardware(record,definition)
        for item in hardware:
            volumes[item["type"]].append(solid(item).volume)
        model["elements"].extend(hardware)
        model["connections"].extend(links)
        anchors.extend(excluded)
    changes=_trim_links(items,steel,earlier,definition)
    check=clashes(model,exclude=bars+anchors)
    volume={name:math.fsum(numbers) for name,numbers in volumes.items()}
    mass={name:value*definition["plate" if name=="plate" else "anchor"]["density_kg_m3"] for name,value in volume.items()}
    removed=math.fsum(change["removed_kg"] for change in [*cuts.values(),*changes.values()])
    added=math.fsum(mass.values())
    totals=dict(base_quantity=len(records),shaft_quantity=len(anchors)//2,part_count=len(model["elements"]),
                base_volumes_m3=volume,base_mass_kg=mass,steel_removed_kg=removed,steel_added_kg=added,
                steel_change_kg=added-removed,hosted_bar_pairs=len(bars),embedded_steel_pairs=len(anchors),
                unresolved_brace_ends=steel["totals"]["connection_ends"])
    return model,cuts,changes,check,totals
