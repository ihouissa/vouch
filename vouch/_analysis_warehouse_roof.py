"""Pressure-conforming warehouse roof trial with explicit shared rafter movements."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import math

from .analysis import AnalysisError,_number,_vector
from ._analysis_folded import folded_shell_basis,_external
from ._analysis_loads import _case_loads,_keys,_label,_mix,fingerprint,partition
from ._analysis_modes import numerical
from ._analysis_shell_frame import shell_frame_basis,_elastic
from ._analysis_warehouse3d import _balance,_resultant,_sum,_RESULTANTS


_FACES={"south_roof":"roof-south","north_roof":"roof-north"}
_SHEETS=tuple(_FACES.values())
_COORDINATES="inside_faces_as_trial_midsurfaces"


def _source(study,definition):
    from .analysis_studies import run_study

    _keys(study,("source","revision","operation","input"))
    if study["operation"]!="warehouse_space":
        raise AnalysisError("Use a complete warehouse_space request")
    data=run_study(study)["result"]
    if study["revision"]!=study["input"]["context"]["revision"]:
        raise AnalysisError("The warehouse action revision must match the roof source")
    _keys(definition,("source","coordinates","sections","connections","ridge","weight","divisions"))
    _label(definition["source"],"roof trial source")
    if definition["coordinates"]!=_COORDINATES:
        raise AnalysisError("Confirm "+_COORDINATES+" for the roof analysis")
    _keys(definition["sections"],_SHEETS)
    for row in definition["sections"].values():
        _keys(row,("source","materials","layers","shear"))
    _keys(definition["ridge"],("source","kind"))
    _label(definition["ridge"]["source"],"ridge source")
    connection=definition["connections"]
    _keys(connection,("source","kind"),("stations","spring"))
    _label(connection["source"],"connection source")
    if connection["kind"]=="elastic_translation":
        _keys(connection,("source","kind","stations","spring"))
        _elastic(connection["spring"],"roof")
    elif connection["kind"] in ("translation","translation_and_rotation"):
        _keys(connection,("source","kind"),("stations",))
    else:
        raise AnalysisError("Select translation, translation_and_rotation or elastic_translation")
    if "stations" in connection:
        _keys(connection["stations"],_SHEETS)
        for points in connection["stations"].values():
            if not isinstance(points,list) or not 1<=len(points)<=128:
                raise AnalysisError("Provide one to 128 tie positions on each slope")
            values=_vector(points,len(points),"rafter positions")
            if values[0]<0. or values[-1]>1. or any(b-a<1.e-10 for a,b in zip(values,values[1:])):
                raise AnalysisError("Use distinct increasing rafter fractions from zero to one")
    if definition["ridge"]["kind"]!="continuous":
        raise AnalysisError("The warehouse roof trial needs a continuous ridge")
    weight=definition["weight"]
    _keys(weight,("source","kind"),("gravity_m_s2","factors"))
    _label(weight["source"],"roof dead load source")
    if weight["kind"]=="additional_layer_weight":
        _keys(weight,("source","kind","gravity_m_s2","factors"))
        _number(weight["gravity_m_s2"],"gravity",positive=True)
        _keys(weight["factors"],data["combinations"])
        for value in weight["factors"].values():
            _number(value,"roof weight factor")
    elif weight["kind"]=="supplied_pressures_only":
        _keys(weight,("source","kind"))
    else:
        raise AnalysisError("Choose additional_layer_weight or supplied_pressures_only")
    _keys(definition["divisions"],("per_bay","per_slope"))
    for value in definition["divisions"].values():
        if type(value) is not int or not 1<=value<=32:
            raise AnalysisError("Specify 1 to 32 subdivisions in both directions")
    return data


def _lines(stations,zones,divisions):
    # Retain the original frame locations. Suppress only floating-point duplicates.
    values=list(stations)
    for a,b in zip(stations,stations[1:]):
        values.extend(a+(b-a)*i/divisions for i in range(1,divisions))
    for v in sorted(set(zones)):
        if all(abs(v-u)>1.e-12 for u in values):
            values.append(v)
    return sorted(values)


def _ties(connection,name,positions):
    if "stations" not in connection:
        return list(range(len(positions)))
    result=[]
    for station in connection["stations"][name]:
        index=min(range(len(positions)),key=lambda i:abs(positions[i]-station))
        if abs(positions[index]-station)>1.e-12 or index in result:
            raise AnalysisError("Reconcile the tie stations with the panel mesh")
        result.append(index)
    return result


def _grid(study,definition,data):
    model=study["input"]["model"]
    original={p["id"]:p for p in model["elements"] if p["type"]=="roof"}
    L=model["params"]["length"]
    divisions=definition["divisions"]
    stations={uid:L-d for uid,d in data["basis"]["distance_from_east_m"].items()}
    xlim=[]
    ylim={name:[] for name in _SHEETS}
    connection=definition["connections"]
    if "stations" in connection:
        for name in _SHEETS:
            ylim[name].extend(connection["stations"][name])
    zones={}
    for name,case in data["actions"].items():
        if "member_weight" in case:
            continue
        zones[name]={}
        for tag,row in case["zones"].items():
            if row["face"] in _FACES:
                sheet=_FACES[row["face"]]
                xlim.extend((L-row["west"],L-row["east"]))
                ylim[sheet].extend((row["start"],row["end"]))
                zones[name][tag]=dict(sheet=sheet,**row)
    if not zones:
        raise AnalysisError("A shell load trial needs explicit roof pressure cases")
    x=_lines(sorted(stations.values()),xlim,divisions["per_bay"])
    panels,positions={},{}
    # Include every zone limit on the opposite slope at its reflected
    # position. A symmetric load then sees the same discretisation on both sides.
    transverse=_lines([0.,1.],ylim["roof-south"]+[1.-v for v in ylim["roof-north"]],
                      divisions["per_slope"])
    for name in _SHEETS:
        ref=original[name]
        fractions=transverse if name=="roof-south" else [1.-v for v in reversed(transverse)]
        positions[name]=fractions
        mesh=dict(x_m=x,y_m=[v*ref["size"][1] for v in fractions],openings={})
        panels[name]=dict(deepcopy(definition["sections"][name]),mesh=mesh,origin_m=ref["origin"],
                          axis_x=ref["axes"][0],axis_y=ref["axes"][1])
    joins={"ridge":dict(definition["ridge"],first="roof-south/y1",second="roof-north/y0",reverse=False)}
    basis=folded_shell_basis(panels,joins)
    supports,columns={},{}
    fixed=connection["kind"]=="translation_and_rotation"
    for anchor,value in sorted(stations.items()):
        i=x.index(value)
        columns[anchor]=i
        for name in _SHEETS:
            targets=[f"{name}/grid/x:{i}"]
            if "stations" in connection:
                targets=[f"{name}/n:{i}:{j}" for j in _ties(connection,name,positions[name])]
            for target in targets:
                supports[target]=dict(translation=[True]*3,rotation="fixed" if fixed else "free",
                                       source=connection["source"])
    return panels,joins,basis,positions,columns,supports,zones


def _zone_ledger(panels,positions,zones,basis,origin):
    ledger={}
    for case,rows in sorted(zones.items()):
        cases={}
        for tag,row in sorted(rows.items()):
            name=row["sheet"]
            panel=panels[name]
            L=panel["mesh"]["x_m"][-1]
            W=panel["mesh"]["y_m"][-1]
            area=(row["west"]-row["east"])*(row["end"]-row["start"])*W
            x=L-(row["west"]+row["east"])/2
            y=(row["start"]+row["end"])*W/2
            centre=[p+a*x+b*y for p,a,b in zip(panel["origin_m"],panel["axis_x"],panel["axis_y"])]
            traction=[0.,*row["global_Pa"]]
            action=_resultant(centre,origin,[v*area for v in traction]+[0.]*3)
            cases[tag]=dict(sheet=name,area_m2=area,centroid_m=centre,traction_Pa=traction,
                            resultant_N_Nm=action,cells=[])
        for key,cell in basis["cells"].items():
            name=cell["panel"]
            i,j=map(int,cell["local_id"].split(":")[1:])
            x=panels[name]["mesh"]["x_m"]
            a=x[-1]-(x[i]+x[i+1])/2
            b=(positions[name][j]+positions[name][j+1])/2
            found=[tag for tag,r in rows.items() if r["sheet"]==name and
                   r["east"]<a<r["west"] and r["start"]<b<r["end"]]
            if len(found)!=1:
                raise AnalysisError("Each roof cell needs one explicit pressure per case")
            cases[found[0]]["cells"].append(key)
        for tag,item in cases.items():
            cells=[basis["cells"][key] for key in item["cells"]]
            area=math.fsum(c["dx_m"]*c["dy_m"] for c in cells)
            if not cells or not math.isclose(area,item["area_m2"],rel_tol=1.e-10,abs_tol=1.e-9):
                raise AnalysisError("Lost roof zone coverage at "+case+"/"+tag)
        ledger[case]=cases
    return ledger


def _frame(data,positions,columns,basis,definition):
    """Retain wall and end forces. Substitute shell loads for simple roof spans once."""
    model=data["basis"]["model"]
    cuts=defaultdict(set)
    rafter={}
    for face,name in _FACES.items():
        for uid in columns:
            key=uid+data["basis"]["faces"][face]["element_suffix"]
            rafter[key]=(name,uid)
            cuts[key].update(positions[name][j] for j in _ties(definition["connections"],name,positions[name]))
    nodal,records={},{}
    for label,case in data["case_loads"].items():
        nodal[label]=dict(nodal=case["nodal"])
        records[label]=[]
        for parent,children in data["segments"].items():
            if parent in rafter and "member_weight" not in data["actions"][label]:
                continue
            for segment,(u,v) in children.items():
                if segment in case["uniform"]:
                    vector=case["uniform"][segment]
                    # Member weight is uniform over the full parent. Its previous
                    # pressure cuts need not coincide with the new shell mesh.
                    if parent in rafter:
                        values=[case["uniform"].get(child) for child in children]
                        if any(other!=vector for other in values):
                            raise AnalysisError("Expected a full uniform rafter weight")
                        records[label].append((parent,0.,1.,vector))
                        break
                    cuts[parent].update((u,v))
                    records[label].append((parent,u,v,vector))
    extra=sum(len(v-{0.,1.}) for v in cuts.values())
    if extra+len(model["nodes"])>160 or extra+len(model["members"])>384:
        raise AnalysisError("Reduce the number of rafter and side-wall intervals")
    nodes,parts,segments,locations=partition(model["nodes"],model["members"],cuts)
    retained=_case_loads(nodal,records,segments,locations,dimensions=6)
    pairs={}
    for member,(name,anchor) in rafter.items():
        record=model["members"][member]
        i=columns[anchor]
        for j in _ties(definition["connections"],name,positions[name]):
            t=positions[name][j]
            frame_node=record["start"] if t==0. else record["end"] if t==1. else locations[member,t]
            shell_node=basis["aliases"][f"{name}/n:{i}:{j}"]
            pair=dict(node=frame_node,source=definition["connections"]["source"])
            if "spring" in definition["connections"]:
                pair["spring"]=definition["connections"]["spring"]
            if pairs.setdefault(shell_node,pair)!=pair or math.dist(nodes[frame_node],basis["nodes"][shell_node])>1.e-8:
                raise AnalysisError("A roof tie differs from its physical rafter axis")
    return nodes,parts,segments,pairs,retained


def _basis(study,definition):
    data=_source(study,definition)
    panels,joins,shell,positions,columns,supports,zones=_grid(study,definition,data)
    origin=data["basis"]["origin_m"]
    ledger=_zone_ledger(panels,positions,zones,shell,origin)
    nodes,parts,segments,pairs,retained=_frame(data,positions,columns,shell,definition)
    source=fingerprint(study)
    digest=fingerprint(dict(schema="warehouse-roof-v1",source=source,definition=definition))
    summary=dict(basis_sha256=digest,source_sha256=source,source_revision=study["revision"],
                 project_id=data["basis"]["project_id"],source_basis_sha256=data["basis"]["basis_sha256"],
                 source_context=study["input"]["context"],zone_ledger=ledger,frame_columns=columns,
                 frame_nodes=len(nodes),shell_nodes=len(shell["nodes"]),cells=len(shell["cells"]),
                 origin_m=origin,pairs=pairs,frame_segments=segments,shell_basis_sha256=shell["basis_sha256"],
                 panels={k:dict(mesh=panels[k]["mesh"],mass_kg_m2=r["mass_kg_m2"],
                                thickness_m=r["total_thickness_m"],net_area_m2=r["net_area_m2"])
                         for k,r in shell["panels"].items()},
                 total_mass_kg=shell["total_mass_kg"],net_area_m2=shell["net_area_m2"],
                 combinations=sorted(data["combinations"]),weight=definition["weight"],
                 review_required=True,issue_allowed=False)
    return summary,(data,panels,joins,shell,supports,nodes,parts,retained)


@numerical
def warehouse_roof_basis(study,definition):
    """Identify both pressure grids and the exact corresponding rafter points."""
    return _basis(study,definition)[0]


def _prepare(study,definition,basis_sha256,combination):
    summary,prepared=_basis(study,definition)
    if basis_sha256!=summary["basis_sha256"]:
        raise AnalysisError("Stale warehouse roof basis. Review geometry, loads, connections and layer data")
    data,panels,joins,shell,supports,nodes,parts,retained=prepared
    if _label(combination,"combination") not in data["combinations"]:
        raise AnalysisError("Choose a named warehouse roof combination")
    factors=data["combinations"][combination]["factors"]
    current=_mix(retained,factors)
    for key,values in current["uniform"].items():
        parts[key]["uniform"]=values
    source="Warehouse roof model "+basis_sha256+" / "+combination
    frame=dict(operation="space_frame",revision=study["revision"],source=source,
               input=dict(nodes=nodes,members=parts,supports=data["basis"]["model"]["supports"],
                          loads=current["nodal"],stations=study["input"].get("stations",7)))
    weight=definition["weight"]
    extra=0.
    if weight["kind"]=="additional_layer_weight":
        extra=weight["gravity_m_s2"]*weight["factors"][combination]
    load={k:dict(pressure_Pa=0.,traction_Pa={},source=source,free_strain={}) for k in panels}
    gravity=[]
    for name,part in panels.items():
        record=shell["panels"][name]
        gravity_Pa=-extra*record["mass_kg_m2"]
        for cell in shell["cells"].values():
            if cell["panel"]==name:
                load[name]["traction_Pa"][cell["local_id"]]=[0.,0.,gravity_Pa]
        centre=[p+(a*part["mesh"]["x_m"][-1]+b*part["mesh"]["y_m"][-1])/2
                for p,a,b in zip(part["origin_m"],part["axis_x"],part["axis_y"])]
        gravity.append(_resultant(centre,summary["origin_m"],[0.,0.,-extra*record["total_mass_kg"],0.,0.,0.]))
    loads={}
    for case,zone in sorted(summary["zone_ledger"].items()):
        factor=factors[case]
        loads[case]=[factor*x for x in _sum([r["resultant_N_Nm"] for r in zone.values()])]
        for item in zone.values():
            for name in item["cells"]:
                cell=shell["cells"][name]
                entry=load[item["sheet"]]["traction_Pa"][cell["local_id"]]
                for i,t in enumerate(item["traction_Pa"]):
                    entry[i]+=factor*t
    trial=dict(operation="folded_shell",revision=study["revision"],source=source,
               input=dict(panels=panels,joins=joins,basis_sha256=shell["basis_sha256"],supports=supports,
                          loads=load,edge_actions={},nodal={}))
    args=dict(frame=frame,shell=trial,ties=summary["pairs"])
    digest=shell_frame_basis(**args)["basis_sha256"]
    req=dict(operation="shell_frame",source=source,revision=study["revision"],input=dict(args,basis_sha256=digest))
    return req,summary,data,loads,_sum(gravity)


@numerical
def warehouse_roof_study(study,definition,basis_sha256,combination):
    """Compile a complete shell_frame study for this one signed combination."""
    return _prepare(study,definition,basis_sha256,combination)[0]


def _transfer(summary,source,loads,gravity,combination,result):
    panel=result["shell"]
    origin=summary["origin_m"]
    external=_external(panel,origin)
    signed=_sum([*loads.values(),gravity])
    transfer=[]
    by_frame=defaultdict(list)
    # Match the analytical rafter line by its mesh column. The physical names
    # are independent of the generated split segment labels.
    columns={i:uid for uid,i in summary["frame_columns"].items()}
    for key,row in result["links"].items():
        vector=_resultant(panel["nodes"][key],origin,row["frame_action_N_Nm"])
        transfer.append(vector)
        i=int(key.split("/n:")[1].split(":")[0])
        by_frame[columns[i]].append(vector)
    simple={}
    factors=source["combinations"][combination]["factors"]
    structural=source["basis"]["model"]
    for uid,frame in sorted(source["frames"].items()):
        rows=[]
        for case in summary["zone_ledger"]:
            for tag,transfer_record in frame["transfers"][case].items():
                zone=source["actions"][case]["zones"][tag]
                if zone["face"] not in _FACES:
                    continue
                beam=structural["members"][transfer_record["physical_member"]]
                a,b=(structural["nodes"][beam[k]] for k in ("start","end"))
                t=(zone["start"]+zone["end"])/2
                p=[x+t*(y-x) for x,y in zip(a,b)]
                length=math.dist(a,b)*(zone["end"]-zone["start"])
                f=[factors[case]*length*w for w in transfer_record["global_N_m"]]
                rows.append(_resultant(p,origin,[0.,*f,0.,0.,0.]))
        simple[uid]=_sum(rows) if rows else [0.]*6
    original=[source["balance"][combination]["applied"][k] for k in _RESULTANTS]
    nodes=result["replay_study"]["input"]["nodes"]
    bases=[_resultant(nodes[k],origin,v) for k,v in result["frame"]["reactions"].items()]
    return dict(origin_m=origin,source_resultant_N_Nm=original,additional_weight_N_Nm=gravity,
                factored_roof_zones_N_Nm=loads,applied_roof_N_Nm=external,transferred_roof_N_Nm=_sum(transfer),
                simple_span_resultants_N_Nm=simple,
                frame_resultants_N_Nm={key:_sum(value) for key,value in sorted(by_frame.items())},
                base_reactions_N_Nm=_sum(bases),
                simple_span_residual=_balance([*simple.values(),gravity,[-v for v in signed]],"original roof loads"),
                coverage_residual=_balance([signed,[-v for v in external]],"roof panel zones"),
                transfer_residual=_balance(transfer+[[-v for v in external]],"roof tie loads"),
                global_residual=_balance([original,gravity,*bases],"all warehouse actions"))


@numerical
def warehouse_roof(study,definition,basis_sha256,combination):
    """Replace only the roof force path. Check all six original force and moment sums."""
    from .analysis_studies import run_study

    req,summary,source,loads,gravity=_prepare(study,definition,basis_sha256,combination)
    report=run_study(req)
    result=report["result"]
    audit=_transfer(summary,source,loads,gravity,combination,result)
    reference=source["combinations"][combination]["results"]
    comparisons={}
    for key in source["basis"]["model"]["nodes"]:
        a=reference["displacements"][key][:3]
        b=result["frame"]["displacements"][key][:3]
        comparisons[key]=dict(simple_m=a,coupled_m=b,change_m=[y-x for x,y in zip(a,b)])
    result.update(roof_basis=summary,coupled_sha256=report["input_sha256"],combination=combination,
                  transfer=audit,frame_translations=comparisons)
    if "profiles" in study["input"]:
        from ._analysis_warehouse_profiles import normal_extremes
        nodes=req["input"]["frame"]["input"]["nodes"]
        result["normal_extrema"]=normal_extremes(source["basis"],study["input"]["profiles"],nodes,
                                                  summary["frame_segments"],{combination:dict(results=result["frame"])})
        result["warnings"].extend(source["warnings"])
    result["scope"]+=" Two continuous trial laminates replace only the simple roof spans at grid points."
    result["warnings"].extend([
        "The physical roof skin supplies a plane only. The explicit trial layers supply the shell properties.",
        ("The stated bilateral springs supply relative translation. Connector resistance remains unknown."
         if "peak_slip" in result else
         "Every grid tie is a shared movement condition. Connector resistance and slip remain unknown."),
        "Check roof mesh size, discontinuous pressures and the response between rafter contact points."])
    if definition["weight"]["kind"]=="additional_layer_weight":
        result["warnings"].append("The simple-span reference excludes the additional layer weight.")
    return result


def roof_csv(request,report):
    """One physical interface force per coincident pair, including the shared ridge once."""
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale roof interface study")
    result=report["result"]
    output=StringIO(newline="")
    writer=csv.writer(output,lineterminator="\n")
    fields=(["slip_x_m","slip_y_m","slip_z_m","local_fx_N","local_fy_N","local_fz_N","spring_energy_J"]
            if "peak_slip" in result else [])
    writer.writerow(["input_sha256","source_sha256","combination","frame","frame_node","shell_node",
                     "x_m","y_m","z_m","ux_m","uy_m","uz_m",*_RESULTANTS,*fields,"review_required","issue_allowed"])
    basis=result["roof_basis"]
    columns={value:key for key,value in basis["frame_columns"].items()}
    for label,item in sorted(result["links"].items()):
        col=int(label.split("/n:")[1].split(":")[0])
        location=result["shell"]["nodes"][label]
        motion=item["frame_components"] if fields else item["common_movement"]
        additional=([*item["slip_m"],*item["local_frame_action_N"],item["spring_strain_energy_J"]]
                    if fields else [])
        writer.writerow([report["input_sha256"],basis["source_sha256"],csv_label(result["combination"]),
                         csv_label(columns[col]),csv_label(item["node"]),csv_label(label),*location,
                         *motion[:3],*item["frame_action_N_Nm"],*additional,1,0])
    return output.getvalue().encode("utf-8")


def roof_sheet(request,report,canvas=None):
    """Compare transferred roof forces and ridge movement on the same frame axes."""
    from .drawings import INK,PAPER,DIM,LINE
    from ._analysis_views import _Sheet,_pair_plot,_display_text

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale roof comparison")
    result=report["result"]
    basis=result["roof_basis"]
    transfer=result["transfer"]
    frame_names=sorted(basis["frame_columns"])
    nodes=result["replay_study"]["input"]["nodes"]
    x=[basis["origin_m"][0]-nodes[name+"/ridge"][0] for name in frame_names]

    def actions(key):
        return [(p,transfer[key][uid][2]/1000) for p,uid in zip(x,frame_names)]

    def motion(key):
        return [(p,result["frame_translations"][uid+"/ridge"][key][2]*1000) for p,uid in zip(x,frame_names)]

    sheet=_Sheet(report,"Roof and frame study. Independent review required.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Roof and frame",8,bold=True)
    text(576,27,_display_text(result["combination"],48),6,anchor="end")
    text(18,54,"Vertical roof load on each frame",5.6,bold=True)
    text(305,54,"Vertical movement at the ridge",5.6,bold=True)
    labels=("Coupled panels","Simple spans")
    _pair_plot(sheet,10,"Distance from east end (m)","Force (kN)",
               actions("frame_resultants_N_Nm"),actions("simple_span_resultants_N_Nm"),labels)
    _pair_plot(sheet,297,"Distance from east end (m)","Movement (mm)",motion("coupled_m"),motion("simple_m"),labels)
    force=transfer["transferred_roof_N_Nm"][2]
    text(18,339,f"Coupled vertical load    {force/1000:.6g} kN")
    peak=max(motion("coupled_m"),key=lambda p:abs(p[1]))
    text(305,339,f"Largest ridge movement    {peak[1]:.6g} mm at {peak[0]:.5g} m")
    text(18,366,"Positive values act upward. Each point identifies a frame line.",4.8,bold=True)
    effect=(f"    /    Max slip {result['peak_slip']['magnitude_m']*1000:.4g} mm" if "peak_slip" in result else "")
    text(576,366,f"{basis['cells']} shell cells    /    {len(result['links'])} shared points"+effect,4.5,anchor="end")
    if basis["weight"]["kind"]=="additional_layer_weight":
        text(18,377,"The coupled model also includes the stated layer weight.",4.3)
    else:
        text(18,377,"Only the stated pressure cases act on the shell.",4.3)
    text(576,377,"Input SHA-256    "+report["input_sha256"],3.6,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Roof load paths    /    RFP-01",4.5,anchor="end")
    return sheet.finish()


def _locations(result):
    coordinates={}
    for label,tie in result["links"].items():
        point=result["shell"]["nodes"][label]
        coordinates[tie["node"]]=(point,tie["frame_action_N_Nm"],tie.get("slip_m"))
    return coordinates


def _next_grid(current,spec):
    _keys(spec,("per_bay","per_slope"))
    old=current["input"]["definition"]["divisions"]
    if old==spec or any(type(v) is not int or v<old[k] or v%old[k] or v>32 for k,v in spec.items()):
        raise AnalysisError("Refine at least one direction with positive nested multiples, up to 32")
    updated=deepcopy(current)
    args=updated["input"]
    args["definition"]["divisions"]=dict(spec)
    args["basis_sha256"]=warehouse_roof_basis(args["study"],args["definition"])["basis_sha256"]
    return updated


@numerical
def warehouse_roof_refinement(study,probe,refinements,absolute_tolerances):
    """Keep all physical ties, loads and frame points while refining the roof discretisation."""
    from .analysis_studies import run_study

    if not isinstance(study,dict) or study.get("operation")!="warehouse_roof":
        raise AnalysisError("Provide a complete warehouse_roof request")
    _label(probe,"frame probe")
    if not isinstance(refinements,list) or not 1<=len(refinements)<=8:
        raise AnalysisError("Provide one to eight nested roof grids")
    rows=[]
    current=study
    for i in range(len(refinements)+1):
        report=run_study(current)
        data=report["result"]
        basis=data["roof_basis"]
        nodes=data["replay_study"]["input"]["nodes"]
        controls=current["input"]["definition"]["connections"]
        if not rows:
            if "stations" not in controls:
                raise AnalysisError("Fix tie stations before comparing roof meshes")
            if probe not in data["frame_translations"] or not probe.endswith(("/ridge","_eave")):
                raise AnalysisError("Choose a physical ridge or eave node for the vertical probe")
            required=["deflection_m","strain_energy_J","tie_force_N"]
            if controls["kind"]=="elastic_translation":
                required.append("slip_m")
            if controls["kind"]=="translation_and_rotation":
                required.append("tie_moment_Nm")
            _keys(absolute_tolerances,required)
            limits={k:_number(v,k+" tolerance",positive=True) for k,v in sorted(absolute_tolerances.items())}
        attached=_locations(data)
        row=dict(node=probe,point_m=nodes[probe],cells=basis["cells"],nodes=basis["shell_nodes"],
                 frame_nodes=basis["frame_nodes"],input_sha256=report["input_sha256"],ties=len(attached),
                 deflection_m=data["frame"]["displacements"][probe][2],strain_energy_J=data["strain_energy_J"],
                 divisions=deepcopy(current["input"]["definition"]["divisions"]),
                 net_area_m2=basis["net_area_m2"],external_resultant_N_Nm=data["equilibrium"]["external_N_Nm"],
                 tie_force_N=data["peak_tie_force"]["magnitude_N"],absolute_changes=None,within_tolerance=None)
        if "slip_m" in limits:
            row["slip_m"]=data["peak_slip"]["magnitude_m"]
        if "tie_moment_Nm" in limits:
            row["tie_moment_Nm"]=max(math.hypot(*v[1][3:]) for v in attached.values())
        if "strip_solver" in data:
            row["strip_solver"]=data["strip_solver"]
        if rows:
            if rows[-1]["nodes"]>=row["nodes"]:
                raise AnalysisError("A roof refinement must add grid lines beyond the physical ties and pressure cuts")
            if nodes.keys()!=previous_nodes.keys() or attached.keys()!=previous.keys():
                raise AnalysisError("A changed frame or tie count prevents direct mesh comparison")
            if any(math.dist(a,previous_nodes[k])>1.e-9 for k,a in nodes.items()):
                raise AnalysisError("A physical frame node moved during roof refinement")
            for k,(a,_,_) in attached.items():
                if math.dist(a,previous[k][0])>1.e-9:
                    raise AnalysisError("A physical rafter tie moved during roof refinement")
            if not math.isclose(row["net_area_m2"],rows[0]["net_area_m2"],abs_tol=1.e-8,rel_tol=1.e-10):
                raise AnalysisError("Roof area changed during refinement")
            old=rows[0]["external_resultant_N_Nm"]
            new=row["external_resultant_N_Nm"]
            if not all(math.isclose(a,b,abs_tol=1.e-7,rel_tol=1.e-10) for a,b in zip(old,new)):
                raise AnalysisError("The total applied roof and frame actions changed")
            changes={k:abs(row[k]-rows[-1][k]) for k in ("deflection_m","strain_energy_J")}
            governing={}
            for key,field,part in (("tie_force_N",1,slice(0,3)),("tie_moment_Nm",1,slice(3,6)),("slip_m",2,slice(0,3))):
                if key in limits:
                    pairs=[(math.dist(value[field][part],previous[name][field][part]),name)
                           for name,value in attached.items()]
                    changes[key],governing[key]=max(pairs)
            row.update(absolute_changes=changes,governing_change_nodes=governing,
                       within_tolerance=all(changes[k]<=v for k,v in limits.items()))
        rows.append(row)
        previous,previous_nodes=attached,nodes
        if i<len(refinements):
            current=_next_grid(current,refinements[i])
    return dict(review_required=True,issue_allowed=False,series=rows,source_sha256=rows[0]["input_sha256"],
                final_study=current,two_successive_changes_within_tolerance=len(rows)>2 and
                all(r["within_tolerance"] for r in rows[-2:]),
                scope="Fixed physical tie and frame positions, nested roof meshes. Check vertical movement at one "
                      "frame point, total strain energy and the largest change vector at any one tie. "
                      "Two successive changes cannot establish local stress accuracy or physical connector capacity.")
