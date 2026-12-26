"""Coupled warehouse frame and rigid rectangular footings on unilateral ground."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np
from ._analysis_foundations import _contact, _criterion, _pressure, _SQUARE
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_spatial import _assembly, space_frame
from ._analysis_warehouse3d import _RESULTANTS, _balance, _extremes, _prepare_cases, _resultant, _sum


@dataclass
class _Pad:
    uid: str
    centre: object
    arm: object
    half: tuple
    soil: float
    weight: float
    pressure_limit: float | None
    H: object
    T: object


def _type(spec):
    _keys(spec, ("size_m","subgrade_N_m3","density_kg_m3","material","source"), ("criterion",))
    for key in ("material","source"):
        _label(spec[key],key)
    size = _vector(spec["size_m"],3,"footing width, length and thickness")
    if min(size) < 1e-6:
        raise AnalysisError("Specify positive physical footing dimensions")
    soil = _number(spec["subgrade_N_m3"],"modulus of subgrade reaction",positive=True)
    density = _number(spec["density_kg_m3"],"footing density",positive=True)
    return size,soil,density,_criterion(spec.get("criterion"))


def _support(name, point, flags, assigned, types, gravity):
    _keys(assigned, ("type","angle_deg","centre_from_column_xy_m"))
    selected = _label(assigned["type"],"footing type")
    if selected not in types:
        raise AnalysisError("Unknown footing type at "+name)
    size,soil,density,limit = types[selected]
    a,b,h = size
    dx,dy = _vector(assigned["centre_from_column_xy_m"],2,"footing centre offset")
    degrees = _number(assigned["angle_deg"], "footing rotation in degrees")
    if abs(degrees)>360.:
        raise AnalysisError("Enter the footing rotation within one turn from global x")
    angle = math.radians(degrees)
    c,s = math.cos(angle),math.sin(angle)
    if degrees%90. == 0.:
        c,s = float(round(c)),float(round(s))
    if not all(flags[:3]):
        raise AnalysisError("The reference column support needs three fixed translations")
    if abs(c*dx+s*dy)>=a/2 or abs(-s*dx+c*dy)>=b/2:
        raise AnalysisError("The column axis lies at or beyond a pad edge")
    arm = np.array([-dx,-dy,h])
    centre = np.asarray(point)-arm
    x,y = np.array([c,s,0.]),np.array([-s,c,0.])
    # q=[vertical, roll, pitch] at the contact centre. R=[1,y,-x]
    # is the vertical movement row on the rectangular rigid plane.
    H = np.array([[1.,0.,0.],[0.,s*a/2,c*b/2],[0.,-c*a/2,s*b/2]])
    T = np.array([[0.,0.,h],[0.,-h,0.],[1.,-dy,dx],
                  [0.,float(flags[3]),0.],[0.,0.,float(flags[4])],[0.,0.,0.]])
    frame,side = name.split("/",1)
    suffix = "-south-footing" if side=="left_base" else "-north-footing"
    pad = _Pad(frame+suffix,centre,arm,(a/2,b/2),soil,math.prod(size)*density*gravity,limit,H,T)
    physical = dict(id=pad.uid,type="footing",origin=(centre-a*x/2-b*y/2).tolist(),
                    axes=[x.tolist(),y.tolist(),[0.,0.,1.]],size=list(size))
    return pad,physical


def _basis(study,types,assignments,design):
    from .analysis_studies import run_study
    from .exchange import clashes

    if not isinstance(study,dict) or study.get("operation") != "warehouse_space":
        raise AnalysisError("Supply an identified warehouse_space study")
    baseline = run_study(study)["result"]
    context = study["input"]["context"]
    if context["revision"] != study["revision"]:
        raise AnalysisError("The pressure context and source revision differ")
    _keys(design, ("source","gravity_m_s2","restraint","combinations","linear_range"))
    _label(design["source"], "foundation assumptions")
    if design["restraint"] != "fixed_xy_and_torsion_at_contact_centre":
        raise AnalysisError("Confirm the explicit horizontal and torsion restraint at the contact centre")
    gravity = _number(design["gravity_m_s2"],"gravity",positive=True)
    for row in baseline["actions"].values():
        if "member_weight" in row and row["member_weight"]["gravity_m_s2"] != gravity:
            raise AnalysisError("The member and foundation gravity inputs differ")
    limits = design["linear_range"]
    _keys(limits,("source","pad_rotation_rad","indentation_m","relative_chord_motion"))
    _label(limits["source"],"validity of the small-motion and soil model")
    for field in ("pad_rotation_rad","indentation_m","relative_chord_motion"):
        _number(limits[field],field,positive=True)
    _ids(types,"pad types")
    specs = {name:_type(row) for name,row in types.items()}
    base = baseline["basis"]
    supports = base["model"]["supports"]
    _keys(assignments,supports.keys())
    _keys(design["combinations"],baseline["combinations"].keys())
    for case,row in design["combinations"].items():
        _keys(row, ("source","weight_factor","supports"))
        _label(row["source"],case+" foundation loads")
        if _number(row["weight_factor"],"foundation weight factor")<0:
            raise AnalysisError("Use a non-negative pad weight factor")
        _keys(row["supports"],supports.keys())
        for assigned in row["supports"].values():
            _keys(assigned, ("settlement_m","additional_down_N"))
            _number(assigned["settlement_m"],"ground movement positive down")
            _number(assigned["additional_down_N"],"additional centred downward force")
    pads,info = {},{}
    model = dict(project_id=base["project_id"],elements=[])
    for key,flags in sorted(supports.items()):
        spec = assignments[key]
        pad,physical = _support(key,baseline["nodes"][key],flags,spec,specs,gravity)
        physical["material"] = types[spec["type"]]["material"]
        model["elements"].append(physical)
        pads[key] = pad
        info[key] = dict(id=pad.uid,type=spec["type"],centre_m=pad.centre.tolist(),weight_N=pad.weight,
                         column_arm_m=pad.arm.tolist(),fixed_reference=list(flags))
    if {item["type"] for item in info.values()} != types.keys():
        raise AnalysisError("Remove unused pad types")
    try:
        issues = clashes(model)["issues"]
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    if issues:
        raise AnalysisError("Separate the overlapping pads before the independent soil calculation")
    basis = dict(
        basis_sha256=fingerprint(dict(schema="coupled-foundations-v1",study=study,types=types,
                                      assignments=assignments,design=design)),
        source_sha256=fingerprint(study),warehouse_basis_sha256=base["basis_sha256"],
        site=context["site"],revision=study["revision"],supports=info,
        total_unfactored_weight_N=math.fsum(p.weight for p in pads.values()),
        review_required=True,issue_allowed=False,
    )
    return basis,pads,model,baseline


@numerical
def warehouse_footing_basis(study,types,assignments,design):
    """Identify physical pads and load assumptions before a coupled solve."""
    basis,_,model,_ = _basis(study,types,assignments,design)
    return dict(basis,detail_model=model)


def _condense(nodes,members,supports,pads):
    """Eliminate active free frame coordinates for the rigid pad motions."""
    _,ids,_,_,K,_,_,_,free = _assembly(nodes,members,supports,{},2,None)
    transform = np.zeros((len(K),3*len(pads)))
    for i,(node,pad) in enumerate(pads.items()):
        transform[ids[node]:ids[node]+6,3*i:3*i+3] = pad.T
    A = K[np.ix_(free,free)]
    scaled = A.diagonal()**-.5
    normal = scaled[:,None]*A*scaled[None,:]
    B = K[free] @ transform
    d = scaled[:,None]*np.linalg.solve(normal,scaled[:,None]*B)
    reduced = transform.T @ K @ transform - B.T @ d
    return (reduced+reduced.T)/2


def _soil(pads, penetration, *, full=False):
    """Return the exact pressure integrals, tangent blocks and strain energy."""
    force = np.empty_like(penetration)
    tangent = np.zeros((len(force),len(force)))
    fields = {}
    for i,(node,pad) in enumerate(pads.items()):
        part = slice(3*i,3*i+3)
        h = math.prod(pad.half)
        coeff = pad.soil*(pad.H.T @ penetration[part])
        corners = [_pressure(coeff,point) for point in _SQUARE]
        if full:
            polygon, jac = _SQUARE, np.diag([4.,4/3,4/3])
        elif max(corners) <= 0:
            polygon, jac = [], np.zeros((3,3))
        else:
            polygon, jac = _contact(coeff)
        force[part] = h*pad.H @ jac @ coeff
        tangent[part,part] = h*pad.soil*pad.H @ jac @ pad.H.T
        fields[node] = coeff,corners,polygon,float(jac[0,0])/4
    return force,tangent,float(penetration @ force)/2,fields


def _motions(reduced,pads,load,ground):
    if math.fsum(load[::3])<=0:
        raise AnalysisError("No net compression. Check uplift and anchors before this soil model")
    _,full,_,_ = _soil(pads,ground,full=True)
    q,_ = _solve(reduced+full, full @ ground-load)
    steps = []
    for iteration in range(51):
        force,soil,energy,fields = _soil(pads,ground-q)
        residual = reduced @ q + load - force
        scale = max(1.,max(abs(load)),max(abs(force)))
        error = float(max(abs(residual))/scale)
        # Demand an invertible tangent even if a clear pad appears balanced.
        delta,condition = _solve(reduced+soil,-residual)
        steps.append(dict(relative_residual=error,scaled_condition_number=condition))
        if error <= 1e-10:
            return q,force,energy,fields,steps
        if iteration==50:
            break
        # Backtrack on the potential difference. The exact quadratic frame
        # increment avoids subtracting the reference load energy twice.
        for cut in range(18):
            step = delta/(2**cut)
            _,_,trial_energy,_ = _soil(pads,ground-q-step)
            increment = step @ (reduced @ (q+step/2)+load) + trial_energy-energy
            noise = 32*np.finfo(float).eps*max(abs(trial_energy),abs(energy),1e-20)
            if increment <= 1e-4*(step @ residual) + noise:
                q += step
                steps[-1]["step_factor"] = 1/(2**cut)
                break
        else:
            raise AnalysisError("No decreasing energy step for the frame and ground")
    raise AnalysisError("The coupled frame and footing solution did not converge")


def _contact_result(pad,field,q,reaction,weight,motion,reference,soil):
    coeff,values,polygon,fraction = field
    peak = max(max(values),0.)
    hx,hy = pad.half
    expected = pad.T.T @ reaction + np.array([weight,0.,0.])
    imbalance = soil-expected
    error = float(max(abs(imbalance))/max(1.,max(abs(expected)),max(abs(soil)),max(map(abs,reference)),abs(weight)))
    if error > 1e-7:
        raise AnalysisError("The recovered frame reactions do not balance the soil pressure at "+pad.uid)
    n,mx,my = soil.tolist()
    rx,ry,_,_,_,rz = reaction
    torque = rz+pad.arm[0]*ry-pad.arm[1]*rx
    state = "clear" if not polygon else ("full" if min(values)>=-1e-12*peak else "partial")
    return dict(
        id=pad.uid,contact=state,contact_area_m2=fraction*4*hx*hy,contact_fraction=fraction,
        positive_polygon_xy_m=[[float(x)*hx,float(y)*hy] for x,y in polygon],
        pressure_coefficients=dict(constant_Pa=float(coeff[0]),x_Pa_per_m=float(coeff[1])/hx,
                                   y_Pa_per_m=float(coeff[2])/hy),
        corners=[dict(xy_m=[x*hx,y*hy],pressure_Pa=max(v,0.)) for (x,y),v in zip(_SQUARE,values)],
        max_pressure_Pa=peak,min_pressure_Pa=max(0.,min(values)),
        criterion_ratio=peak/pad.pressure_limit if pad.pressure_limit else None,
        max_gap_m=max(0.,-min(values))/pad.soil,max_indentation_m=peak/pad.soil,
        centre_settlement_m=-float(q[0]),rotations_rad=q[1:].tolist(),ground_settlement_m=motion,
        prescribed_column_motion=(pad.T @ q).tolist(),reference_reaction=reference,
        adjusted_reaction=reaction,centred_down_N=weight,
        ground_resultant=[rx,ry,n,mx,my,float(torque)],
        centre_of_pressure_global_offset_xy_m=[-my/n,mx/n] if n>0 else None,
        interface_residual=imbalance.tolist(),relative_interface_residual=error,
    )


def _solution(name,row,actions,pads,reduced,nodes,members,supports,origin,applied,stations,limits):
    source = actions["source"]
    weight = np.array([actions["weight_factor"]*pad.weight+actions["supports"][s]["additional_down_N"]
                       for s,pad in pads.items()])
    ground = np.zeros(3*len(weight))
    ground[::3] = [-actions["supports"][s]["settlement_m"] for s in pads]
    fixed = row["results"]["reactions"]
    load = np.concatenate([pad.T.T @ fixed[s] for s,pad in pads.items()])
    load[::3] += weight
    q,force,energy,fields,steps = _motions(reduced,pads,load,ground)
    loaded = deepcopy(members)
    for uid,vector in row["loads"]["uniform"].items():
        loaded[uid]["uniform"] = vector
    motions = {s:dict(source=source,prescribed=(pad.T @ q[3*i:3*i+3]).tolist())
               for i,(s,pad) in enumerate(pads.items())}
    result = space_frame(nodes,loaded,supports,row["loads"]["nodal"],stations,boundary=motions)
    footings,weights,restraints = {},[],[]
    for i,(s,pad) in enumerate(pads.items()):
        part = slice(3*i,3*i+3)
        detail = _contact_result(pad,fields[s],q[part],result["reactions"][s],float(weight[i]),
                                 -float(ground[3*i]),fixed[s],force[part])
        footings[s] = detail
        centre = pad.centre.tolist()
        weights.append(_resultant(centre,origin,[0.,0.,-float(weight[i]),0.,0.,0.]))
        restraints.append(_resultant(centre,origin,detail["ground_resultant"]))
    rows = [[applied[key] for key in _RESULTANTS],*weights,*restraints]
    balance = dict(frame_applied=applied,centred_applied=dict(zip(_RESULTANTS,_sum(weights))),
                   ground=dict(zip(_RESULTANTS,_sum(restraints))),residual=_balance(rows,name))
    # For a proportional ramp, compression is homogeneous in the relative
    # motion. Each force performs one half of the final scalar product.
    mechanical = result["mechanical_load_work_J"]
    weight_work = -float(weight @ q[::3])/2
    ground_work = float(force @ ground)/2
    work = math.fsum((mechanical,weight_work,ground_work))
    internal = result["member_strain_energy_J"]+energy
    difference = abs(work-internal)
    scale = max(1e-12,internal,abs(mechanical)+abs(weight_work)+abs(ground_work))
    if difference > max(1e-7*scale,result["energy_roundoff_estimate_J"]):
        raise AnalysisError("The coupled frame and footing solution failed the strain energy check")
    d = result["displacements"]
    motion = dict(
        pad_rotation_rad=max(math.hypot(*pad["rotations_rad"]) for pad in footings.values()),
        indentation_m=max(pad["max_indentation_m"] for pad in footings.values()),
        relative_chord_motion=max(math.dist(d[m["start"]][:3],d[m["end"]][:3])/m["length_m"]
                                  for m in result["members"].values()),
    )
    exceeded = [key for key,value in motion.items() if value > limits[key]]
    if exceeded:
        return dict(status="blocked",reason="Beyond supplied linear range. "+", ".join(exceeded),
                    source=source,linear_range_observations=motion,linear_range=limits)
    return dict(
        status="calculated",source=source,frame_source=row["source"],factors=row["factors"],
        results=result,footings=footings,iterations=steps,balance=balance,
        linear_range_observations=motion,linear_range=limits,
        soil_strain_energy_J=energy,total_strain_energy_J=internal,total_external_work_J=work,
        centred_work_J=weight_work,ground_work_J=ground_work,relative_energy_residual=difference/scale,
        peak_pressure_Pa=max(r["max_pressure_Pa"] for r in footings.values()),
        minimum_contact_fraction=min(r["contact_fraction"] for r in footings.values()),
        max_abs_settlement_m=max(abs(r["centre_settlement_m"]) for r in footings.values()),
    )


@numerical
def warehouse_footings(study,types,assignments,design,basis_sha256):
    """Recompute each spatial combination on moving pads. Keep failed cases visible."""
    basis,pads,details,baseline = _basis(study,types,assignments,design)
    if basis_sha256 != basis["basis_sha256"]:
        raise AnalysisError("The foundation basis changed. Review the source frame, pads and ground loads")
    base = baseline["basis"]
    source = study["input"]
    _,_,nodes,members,_,_ = _prepare_cases(base,source["cases"],source["model"]["params"]["length"])
    supports = base["model"]["supports"]
    reduced = _condense(nodes,members,supports,pads)
    cases = {}
    for name,row in baseline["combinations"].items():
        actions = design["combinations"][name]
        try:
            cases[name] = _solution(name,row,actions,pads,reduced,nodes,members,supports,base["origin_m"],
                                    baseline["balance"][name]["applied"],source.get("stations",7),design["linear_range"])
        except (AnalysisError,np.linalg.LinAlgError) as error:
            cases[name] = dict(status="blocked",reason=str(error),source=actions["source"])
    blocked = [name for name,row in cases.items() if row["status"]=="blocked"]
    warnings = ["Horizontal forces and ground torque need separate restraints. Confirm all contact and uplift actions."]
    warnings += [name+" blocked. "+cases[name]["reason"] for name in blocked]
    extremes = {} if blocked else _extremes(cases,base["brace_links"])
    return dict(
        basis=basis,nodes=nodes,frame_model=base["model"],segments=baseline["segments"],origin_m=base["origin_m"],
        detail_model=details,combinations=cases,blocked=blocked,review_required=True,issue_allowed=False,
        extremes=extremes,warnings=warnings,
        scope="Small spatial frame movements, rigid pads and independent compression springs. "
              "X, Y and torsion require ideal restraint at each soil plane centre even under uplift. "
              "Check the load path, footing structure, soil, sliding, anchors and stability separately.",
    )
