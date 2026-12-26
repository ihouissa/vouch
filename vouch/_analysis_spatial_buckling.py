"""Spatial flexural and sway stability from first-order signed axial actions."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, np
from ._analysis_capacity import _basis
from ._analysis_loads import _keys, _label
from ._analysis_mode_refinement import _admissible, _compare, _settings
from ._analysis_modes import _eigenpairs, numerical
from ._analysis_spatial_system import division_record, interpolation, static_source, system_mesh


def _inputs(study,basis_sha256,paths):
    _keys(study,("source","operation","revision","input"))
    if study["operation"] not in ("space_frame","profile_frame","warehouse_space","spatial_cases"):
        raise AnalysisError("Choose a linear spatial source with stationary supports")
    basis,forces=_basis(study)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale spatial stability basis. Recheck the source cases and member axes")
    original=study["input"]["study"] if study["operation"]=="spatial_cases" else study
    model,_,warnings=static_source(original,include_reference=True)
    if model["members"].keys()!=forces.keys():
        raise AnalysisError("The spatial stability model and source member identities differ")
    _ids(paths,"spatial load paths")
    if not 1<=len(paths)<=12:
        raise AnalysisError("Supply one to 12 spatial stability paths")
    combos=study["input"].get("combinations",{"static":{"factors":{"static":1.}}})
    used,choices=set(),{}
    for name,path in sorted(paths.items()):
        _keys(path,("reference","preload","source"),("shared_actions_reviewed",))
        _label(path["source"],"load path source")
        a,b=path["preload"],_label(path["reference"],"variable reference case")
        if b not in basis["cases"] or (a is not None and _label(a,"preload case") not in basis["cases"]):
            raise AnalysisError("Select the load cases from the signed spatial basis")
        if a==b:
            raise AnalysisError("Use a distinct preload case or null for none")
        ref=combos[b]["factors"]
        pre=combos[a]["factors"] if a is not None else {k:0. for k in ref}
        shared=sorted(k for k,v in ref.items() if v and pre[k])
        if shared and path.get("shared_actions_reviewed") is not True:
            raise AnalysisError("Confirm the overlapping source actions in preload and reference")
        if "shared_actions_reviewed" in path and type(path["shared_actions_reviewed"]) is not bool:
            raise AnalysisError("Specify a boolean shared action review")
        used.add(b)
        if a is not None:
            used.add(a)
        choices[name]=dict(path,shared_sources=shared,preload_factors=pre,reference_factors=ref)
    return basis,forces,model,choices,sorted(used),list(dict.fromkeys([*basis["warnings"],*warnings]))


def _ordinates(forces,used):
    rows={}
    limits={name:dict(compression_N=0.,force_scale_N=0.) for name in used}
    for uid,by_case in sorted(forces.items()):
        base=by_case[used[0]]
        total=math.fsum(part.length for part in base)
        spans=[]
        position=0.
        for i,piece in enumerate(base):
            if piece.length<=0.:
                raise AnalysisError("Invalid original spatial stability length")
            row=dict(segment=piece.uid,start_m=position,end_m=position+piece.length,axial_N={})
            for name in used:
                items=by_case[name]
                if len(items)!=len(base) or items[i].uid!=piece.uid or items[i].length!=piece.length:
                    raise AnalysisError("Use common action divisions between reference and preload")
                coefficients=items[i].coefficients
                c,s,b=coefficients["axial_N"]
                if b:
                    raise AnalysisError("Use piecewise linear axial force fields")
                row["axial_N"][name]=[c,c+s]
                limits[name]["compression_N"]=max(limits[name]["compression_N"],-c,-c-s)
                for field,poly in coefficients.items():
                    scale=math.fsum(abs(v) for v in poly)/(total if field.endswith("Nm") else 1.)
                    limits[name]["force_scale_N"]=max(limits[name]["force_scale_N"],scale)
            spans.append(row)
            position=row["end_m"]
        rows[uid]=spans
    for name,info in limits.items():
        info["resolution_N"]=info["force_scale_N"]*1e-11
        info["resolved_compression"]=info["compression_N"]>info["resolution_N"]
    return rows,limits


def _gradient(element,t):
    """Two transverse centreline gradients, or the bar's global transverse projector."""
    beam=element.beam
    L=beam.length
    if beam.bar:
        proj=(np.eye(3)-np.outer(beam.axes,beam.axes))/L
        gradient=np.zeros((3,12))
        gradient[:,:3],gradient[:,6:9]=-proj,proj
        return gradient
    shear=[beam.shear[k] for k in ("phi_y","phi_z")] if beam.shear else None
    H=interpolation(L,t,shear)
    gradient=np.array([H[5],-H[4]])
    if shear:
        # Centreline slope = signed section rotation + shear strain.
        for i,(y,r,sign) in enumerate(((1,5,1.),(2,4,-1.))):
            gradient[i,[y,r,y+6,r+6]]+=shear[i]/(1.+shear[i])*np.array(
                [-1./L,-sign/2.,1./L,-sign/2.])
    return gradient@element.transform


def _geometric(system,ordinates,used):
    """Integrate signed N(x) times the two gradients on every physical overlap."""
    matrices={name:{} for name in used}
    points,weights=np.polynomial.legendre.leggauss(3)
    for uid,e in system.elements.items():
        spans=ordinates[e.parent]
        L=spans[-1]["end_m"]
        start,end=(t*L for t in system.segments[e.parent][uid])
        if not math.isclose(end-start,e.beam.length,rel_tol=1e-8):
            raise AnalysisError("The physical load path does not match the refined member length")
        for case in used:
            matrices[case][uid]=np.zeros((12,12))
        for section in spans:
            a,b=section["start_m"],section["end_m"]
            left,right=max(a,start),min(b,end)
            if left>=right:
                continue
            for xi,w in zip(points,weights):
                x=left+(1.+xi)*(right-left)/2
                t=(x-a)/(b-a)
                grad=_gradient(e,(x-start)/(end-start))
                derivative=w*(right-left)/2*(grad.T@grad)
                for case,(N0,N1) in section["axial_N"].items():
                    matrices[case][uid]+=((1.-t)*N0+t*N1)*derivative
    return matrices


def _work(system,full,reference,preload,factor):
    elastic,constant,variable=({k:0. for k in system.segments} for _ in range(3))
    springs={}
    for uid,e in system.elements.items():
        v=full[e.dofs]
        elastic[e.parent]+=float(v@e.elastic@v)
        variable[e.parent]+=float(v@reference[uid]@v)*factor
        if preload is not None:
            constant[e.parent]+=float(v@preload[uid]@v)
    for key,k in system.springs.items():
        i=system.indices[key]
        v=full[i:i+6]
        springs[key]=float(v@k@v)
    stored=math.fsum([*elastic.values(),*springs.values(),*constant.values()])
    added=math.fsum(variable.values())
    if abs(stored-1.)>1e-6 or abs(added+1.)>1e-6:
        raise AnalysisError("Stability mode work does not balance")
    return dict(member_elastic=elastic,springs=springs,preload=constant,
                scaled_reference=variable,sum=stored+added)


def _path(system,geom,path,limits,modes):
    ix=np.ix_(system.free,system.free)
    ref=geom[path["reference"]]
    initial=geom.get(path["preload"])
    tangent=system.K.copy()
    metric=np.zeros_like(tangent)
    for uid,e in system.elements.items():
        block=np.ix_(e.dofs,e.dofs)
        metric[block]-=ref[uid]
        if initial is not None:
            tangent[block]+=initial[uid]
    base=tangent[ix]
    if initial is not None:
        scale=1./np.sqrt(system.K.diagonal()[system.free])
        test=scale[:,None]*base*scale[None,:]
        values=np.linalg.eigvalsh(test)
        if values[0]<=1.e-12*values[-1]:
            return dict(status="blocked",reason="The preload tangent is unstable or poorly conditioned.",
                        modes=[],clusters=[]),[],tangent
    if not limits[path["reference"]]["resolved_compression"]:
        return dict(status="no_resolved_compression",
                    reason="No reference compression above numerical resolution. Stability is unproved.",
                    modes=[],clusters=[]),[],tangent
    pairs,resolved=_eigenpairs(base,metric[ix],modes,modal=False,preserve_clusters=True)
    if not pairs:
        return dict(status="no_positive_factor",reason="No positive factor resolved. Stability is unproved.",
                    modes=[],clusters=[]),[],tangent
    results,vectors,clusters=[],[],[]
    for rank,(factor,phi,residual) in enumerate(pairs,1):
        full=np.zeros(len(tangent))
        full[system.free]=phi/math.sqrt(float(phi@base@phi))
        if not results or not math.isclose(results[-1]["critical_factor"],factor,rel_tol=1e-8):
            clusters.append(dict(ranks=[]))
        clusters[-1]["ranks"].append(rank)
        factors={key:path["preload_factors"][key]+factor*v for key,v in path["reference_factors"].items()}
        results.append(dict(rank=rank,critical_factor=factor,source_factors=factors,
                            relative_residual=residual,cluster=len(clusters),
                            work=_work(system,full,ref,initial,factor),**system.shape(full)))
        vectors.append(full)
    U=np.array(vectors).T
    residual=float(np.max(abs(U.T@tangent@U-np.eye(len(vectors)))))
    if residual>1e-6:
        raise AnalysisError("Stability modes failed tangent orthogonality")
    return dict(status="calculated",modes=results,clusters=clusters,critical_factor=results[0]["critical_factor"],
                tangent_orthogonality_residual=residual,resolved_positive_modes=resolved),vectors,tangent


def _refinement(spec,divisions,modes):
    division_record(divisions)
    if type(modes) is not int or not 1<=modes<=32:
        raise AnalysisError("Request one to 32 positive stability modes per path")
    if spec is None:
        return [divisions]
    _keys(spec,("levels","groups","factor_tolerance","minimum_assurance"))
    _settings(spec["levels"],modes,spec["groups"],spec["factor_tolerance"],spec["minimum_assurance"])
    if spec["levels"][-1]!=divisions:
        raise AnalysisError("Finish refinement at the requested number of divisions")
    return spec["levels"]


@numerical
def spatial_buckling(study,basis_sha256,paths,divisions,modes,refinement=None):
    """Reference multiplier with optional fixed preload in an axial-stress geometric model."""
    levels=_refinement(refinement,divisions,modes)
    basis,forces,model,choices,used,warnings=_inputs(study,basis_sha256,paths)
    records,limits=_ordinates(forces,used)
    series={name:[] for name in choices}
    previous={}
    results={}
    work=0
    for level in levels:
        system=system_mesh(model,level)
        if previous and len(next(iter(previous.values()))[0].nodes)==len(system.nodes):
            raise AnalysisError("Select a source with frame members to refine")
        work+=len(choices)*len(system.free)**3
        if work>2600000000:
            raise AnalysisError("Reduce the number of stability paths or mesh levels")
        matrices=_geometric(system,records,used)
        for name,path in choices.items():
            row,vectors,tangent=_path(system,matrices,path,limits,modes)
            current=system,row,vectors
            comparison=None
            if name in previous:
                groups=refinement["groups"]
                valid=_admissible(row)&_admissible(previous[name][1])
                if any(band[0]-1 not in valid or band[-1] not in valid for band in groups.values()):
                    comparison=dict(within_limits=False,
                                    reason="Tracked group unavailable or split at a repeated buckling factor.")
                else:
                    comparison=_compare(previous[name],current,groups,refinement["factor_tolerance"],
                                        refinement["minimum_assurance"],tangent=tangent)
            previous[name]=current
            series[name].append(dict(divisions=level,nodes=len(system.nodes),status=row["status"],
                                     factors=[r["critical_factor"] for r in row["modes"]],comparison=comparison))
            results[name]=row
    for name,row in results.items():
        row["path"]=choices[name]
        if choices[name]["shared_sources"]:
            warnings.append(name+" includes overlapping reference and preload actions. Check their combined factors.")
        if row["status"]!="calculated":
            warnings.append(name+" | "+row["reason"])
        if refinement is not None:
            satisfactory=all(r["comparison"]["within_limits"] for r in series[name][-2:])
            row["refinement"]=dict(series=series[name],two_successive_changes_within_tolerance=satisfactory)
            if not satisfactory:
                warnings.append(name+" does not meet the two successive comparison requirements.")
    return dict(basis_sha256=basis_sha256,study_sha256=basis["study_sha256"],result_sha256=basis["result_sha256"],
                source_cases=used,omitted_cases=sorted(set(basis["cases"])-set(used)),
                reference_resolution=limits,axial_ordinates=records,**system.layout(),
                requested_modes=modes,divisions=divisions,results=results,
                solver="NumPy "+np.__version__+" / LAPACK",warnings=warnings,
                review_required=True,issue_allowed=False,
                scope="Elastic spatial flexural and sway eigenproblem. The constant preload plus a positive "
                      "multiple of each reference pattern acts on the original geometry. Geometric stiffness "
                      "uses signed first-order axial forces and transverse centreline gradients. Axial links "
                      "only affect joint sway. No lateral-torsional, warping, local or shell stability, "
                      "material yielding, imperfections, follower forces, nonlinear collapse or acceptance.")
