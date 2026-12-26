"""Spatial dynamic coordinates with independent spherical end rotations."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, np
from ._analysis_boundary import _spring
from ._analysis_loads import _keys, partition
from ._analysis_spatial import _assembly, _curve, _shear_curve


@dataclass
class Element:
    parent: str
    dofs: list
    transform: object
    beam: object
    elastic: object
    inertia: object = None


@dataclass
class System:
    nodes: dict
    indices: dict
    segments: dict
    active: object
    fixed: object
    free: object
    releases: dict
    elements: dict
    springs: dict
    K: object
    M: object = None
    added: dict | None = None
    rigid: object = None

    def nodal(self, values, inactive=None):
        return {name:[float(v) if used else inactive
                      for v,used in zip(values[i:i+6],self.active[i:i+6])]
                for name,i in self.indices.items()}

    def shape(self, full):
        return dict(shape=self.nodal(full),
                    released_rotations={uid:full[i:i+3].tolist() for uid,i in self.releases.items()})

    def layout(self):
        return dict(nodes={uid:list(pt) for uid,pt in self.nodes.items()},
                    segments=self.segments, element_nodes={k:[e.beam.start,e.beam.end]
                                                            for k,e in self.elements.items()},
                    local_axes_global={k:e.beam.axes.tolist() for k,e in self.elements.items()
                                       if not e.beam.bar},
                    shear_parameters={k:[e.beam.shear["phi_y"],e.beam.shear["phi_z"]]
                                      for k,e in self.elements.items() if e.beam.shear},
                    released_nodes={k:next(uid for uid,j in zip(
                        (self.elements[k].beam.start,self.elements[k].beam.end),
                        (self.elements[k].dofs[3],self.elements[k].dofs[9])) if j==i)
                        for k,i in self.releases.items()})


def static_source(study,*,include_reference=False):
    """Rebuild the chosen source, preserving original identities and unloaded properties."""
    from .analysis_studies import run_study

    _keys(study, ("operation","source","revision","input"))
    op = study["operation"]
    if op not in ("space_frame","profile_frame","warehouse_space"):
        raise AnalysisError("Use an identified space_frame, profile_frame or warehouse_space source")
    result = run_study(study)["result"]
    data = study["input"]
    profile = result["basis"] if op=="profile_frame" else None
    if op=="warehouse_space":
        model = result["basis"]["model"]
        profile = result["basis"].get("physical")
        nodes, members, supports = model["nodes"],model["members"],model["supports"]
        loaded = True
    else:
        model = profile if profile is not None else data
        nodes,members,supports = model["nodes"],model["members"],data["supports"]
        loaded = (any(any(v) for v in data["loads"].values())
                  or any(any(v) for v in data.get("uniform",{}).values())
                  or any(any(v.get("uniform",[])) for v in members.values()))
    if any(k.startswith("@") for k in list(nodes)+list(members)):
        raise AnalysisError("Use physical members without the reserved @ prefix")
    clean = {k:{key:val for key,val in row.items() if key!="uniform"} for k,row in members.items()}
    source = dict(nodes=nodes,members=clean,supports=supports,boundary=data.get("boundary"))
    warnings = list(result.get("warnings",[]))
    if loaded and not include_reference:
        warnings.append("The source supplies geometry and restraint data. This study excludes its static loads.")
    if profile and profile["omitted_ids"]:
        warnings.append("The physical source omits products outside the profile selection.")
    return source,profile,warnings


def division_record(divisions):
    """Validate either one uniform count or an explicit count for each flexural member."""
    if isinstance(divisions,dict):
        _ids(divisions,"frame division counts")
        if not 1<=len(divisions)<=384:
            raise AnalysisError("Specify one to 384 frame member division counts")
        counts=dict(sorted(divisions.items()))
    else:
        counts={None:divisions}
    if any(type(count) is not int or not 1<=count<=128 for count in counts.values()):
        raise AnalysisError("Specify one to 128 integer divisions for each frame member")
    return counts


def system_mesh(model,divisions):
    """Assemble in global coordinates and keep every ball's three internal DOFs.

    Static release condensation would discard the independent rotational
    inertia and would distort the spatial vibration and buckling modes.
    """
    nodes, members = model["nodes"], model["members"]
    frames = [uid for uid,item in members.items() if item["kind"]=="frame"]
    counts = division_record(divisions)
    if None in counts:
        counts = {uid:counts[None] for uid in frames}
    if counts.keys()!=set(frames):
        raise AnalysisError("Give division counts for each frame member and omit axial links")
    additional = sum(n-1 for n in counts.values())
    if len(nodes)+additional>160 or len(members)+additional>384:
        raise AnalysisError("Refine within the limit of 160 nodes and 384 elements")
    cuts = {uid:[i/n for i in range(1,n)] for uid,n in counts.items()}
    coords,parts,segments,_ = partition(nodes,members,cuts)
    points,indices,beams,_,_,_,active,fixed,_ = _assembly(
        coords,parts,model["supports"],{},2,model.get("boundary"))
    count = len(active)
    releases = {}
    for uid in beams:
        if "ball" in parts[uid].get("joints",()):
            releases[uid] = count
            count += 3
    if count>1080:
        raise AnalysisError("Reduce the spatial model to 1080 nodal and released coordinates")
    active = np.r_[active,np.ones(3*len(releases),dtype=bool)]
    fixed = np.r_[fixed,np.zeros(3*len(releases),dtype=bool)]
    free = np.flatnonzero(active & ~fixed)
    if not len(free):
        raise AnalysisError("The spatial model has no free degrees of freedom")
    parent = {key:uid for uid,items in segments.items() for key in items}
    K = np.zeros((count,count))
    elements,springs = {},{}
    for uid,beam in beams.items():
        dofs = list(beam.dofs)
        if uid in releases:
            i = parts[uid]["joints"].index("ball")*6+3
            first = releases[uid]
            dofs[i:i+3] = list(range(first,first+3))
            transform = np.kron(np.eye(4),beam.axes)
        else:
            transform = beam.map_local
        element = transform.T @ beam.stiffness @ transform
        K[np.ix_(dofs,dofs)] += element
        elements[uid] = Element(parent[uid],dofs,transform,beam,element)
    # The source static solve has already validated the support flags and connectivity.
    for uid,row in sorted((model.get("boundary") or {}).items()):
        i = indices[uid]
        if any(row.get("prescribed",())):
            raise AnalysisError("Remove prescribed support motion before a spatial eigenproblem")
        if "spring" in row:
            ix = slice(i,i+6)
            spring,ground = _spring(row["spring"],uid,6,active[ix]&~fixed[ix])
            if np.any(ground):
                raise AnalysisError("A spatial eigenproblem requires stationary spring anchors")
            K[ix,ix] += spring
            springs[uid] = spring
    return System(points,indices,segments,active,fixed,free,releases,elements,springs,K)


def interpolation(length,t,shear):
    """Map 12 local end coordinates to translation and section rotation."""
    H = np.zeros((6,12))
    H[0,[0,6]] = H[3,[3,9]] = 1.-t,t
    for y,rz,sign,axis in ((1,5,1.,0),(2,4,-1.,1)):
        i = [y,rz,y+6,rz+6]
        args = (*np.diag([1.,1.,sign,sign]),0.,1.,length,t)
        if shear is None:
            disp,rotation = _curve(*args)
        else:
            disp,rotation = _shear_curve(*args,1.,shear[axis])
        # Both section field functions take [u1,u2,slope1,slope2].
        H[y,i] = disp[[0,2,1,3]]
        H[rz,i] = sign*rotation[[0,2,1,3]]
    return H


def shape_at(data,mode,uid,t):
    """Relative global motion at a section, including the independent released end."""
    a,b = data["element_nodes"][uid]
    shape = mode["shape"]
    if uid not in data["local_axes_global"]:
        return [(1.-t)*x+t*y for x,y in zip(shape[a][:3],shape[b][:3])],[0.,0.,0.]
    axes = np.array(data["local_axes_global"][uid])
    ends = []
    for node in (a,b):
        r = (mode["released_rotations"][uid] if data["released_nodes"].get(uid)==node
             else shape[node][3:])
        ends.extend([*(axes @ shape[node][:3]),*(axes @ r)])
    length = math.dist(data["nodes"][a],data["nodes"][b])
    local = interpolation(length,t,data["shear_parameters"].get(uid)) @ ends
    return (axes.T @ local[:3]).tolist(),(axes.T @ local[3:]).tolist()
