"""Rectangular laminated shells joined by explicitly matching straight edges."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations
import math

from .analysis import AnalysisError,_ids,_number,_solve,_vector,np
from ._analysis_continuum import _dofs
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_panels import _basis as _panel,_cell,_initial,_recover,_COMPONENTS,_split_mesh,_split_loads
from ._analysis_strip import columns as _columns
from ._analysis_warehouse3d import _balance,_resultant


_FIELDS=["ux_m","uy_m","uz_m","rx_rad","ry_rad","rz_rad"]
_EDGES=("x0","x1","y0","y1")
_DENSE_LIMIT=320


def _axes(row):
    x,y=(np.array(_vector(row[k],3,k)) for k in ("axis_x","axis_y"))
    if max(abs(x@x-1.),abs(y@y-1.),abs(x@y))>1.e-10:
        raise AnalysisError("Use orthogonal unit panel axes")
    return np.array([x,y,np.cross(x,y)])


def _key(name,key):
    return name+"/"+key


def _intersects(first,second,tol):
    # Panels are flat rectangles. A separating direction is a local face
    # normal, a coplanar side direction, or a pair of crossed side edges.
    a,b=first["axes"],second["axes"]
    cross=np.cross(a[:2,None,:],b[None,:2,:]).reshape(-1,3)
    for row in np.vstack((a,b,cross)):
        length=np.linalg.norm(row)
        if length<1.e-10:
            continue
        axis=row/length
        x=first["corners"]@axis
        y=second["corners"]@axis
        if max(x.min()-y.max(),y.min()-x.max())>tol:
            return False
    return True


def _prepare(panels):
    _ids(panels,"panel sources")
    if not 1<=len(panels)<=32:
        raise AnalysisError("Supply one to 32 placed rectangular panels")
    info,points,edges={},{},{}
    minimum=math.inf
    for name,row in sorted(panels.items()):
        if "/" in name or len(name)>96:
            raise AnalysisError("Use short panel identifiers without slashes")
        _keys(row,("source","origin_m","axis_x","axis_y","mesh","materials","layers","shear"))
        _label(row["source"],"panel source")
        origin=np.array(_vector(row["origin_m"],3,"panel origin"))
        axes=_axes(row)
        basis,stack,ABD,S=_panel(row["mesh"],row["materials"],row["layers"],row["shear"],limit=4096)
        if len(points)+len(basis["nodes"])>8192:
            raise AnalysisError("Reduce the shell to 8192 panel nodes before matching")
        minimum=min(minimum,*(min(c["dx_m"],c["dy_m"]) for c in basis["cells"].values()))
        L,W=(row["mesh"][k][-1] for k in ("x_m","y_m"))
        corners=origin+np.array([[0.,0.],[L,0.],[L,W],[0.,W]])@axes[:2]
        info[name]=dict(source=row["source"],basis=basis,origin=origin,axes=axes,
                        stack=stack,ABD=ABD,S=S,corners=corners)
        points.update({_key(name,k):origin+np.array(v)@axes[:2] for k,v in basis["nodes"].items()})
        edges.update({_key(name,k):[_key(name,n) for n in v] for k,v in basis["edges"].items()})
    tol=max(1.e-10,64*math.ulp(float(max(np.max(abs(p)) for p in points.values()))))
    if tol>=.05*minimum:
        raise AnalysisError("Use local coordinates and distinct panel grid lines")
    return info,points,edges,tol


def _joins(joins,info,points,edges,tol):
    _ids(joins,"shell joins")
    if len(joins)>2*len(info):
        raise AnalysisError("Each outer panel edge can have at most one partner")
    parent={name:name for name in points}
    def root(key):
        while parent[key]!=key:
            key=parent[key]
        return key

    seen,pairs=set(),set()
    connected=defaultdict(set)
    matched={}
    for uid,row in sorted(joins.items()):
        _keys(row,("first","second","reverse","source","kind"))
        _label(row["source"],"edge join source")
        if type(row["reverse"]) is not bool or row["kind"]!="continuous":
            raise AnalysisError("Choose an explicit orientation and a continuous edge")
        first,second=(_label(row[k],"panel edge") for k in ("first","second"))
        for edge in (first,second):
            if edge in seen or edge not in edges or edge.split("/",1)[1] not in _EDGES:
                raise AnalysisError("Join each known outer edge once")
            seen.add(edge)
        a,b=(key.split("/")[0] for key in (first,second))
        pair=tuple(sorted((a,b)))
        if a==b or pair in pairs:
            raise AnalysisError("Join two different panels along one side only")
        pairs.add(pair)
        connected[a].add(b)
        connected[b].add(a)
        left,right=edges[first],edges[second]
        if row["reverse"]:
            right=right[::-1]
        if len(left)!=len(right):
            raise AnalysisError("Match every node on a joined shell edge")
        for i,j in zip(left,right,strict=True):
            if math.dist(points[i],points[j])>tol:
                raise AnalysisError("Shell edge coordinates or direction do not match at "+uid)
            a0,b0=sorted((root(i),root(j)))
            parent[b0]=a0
        normal_a,normal_b=(info[k]["axes"][2] for k in (a,b))
        slope=np.linalg.norm(np.cross(normal_a,normal_b))
        if slope<1.e-6:
            if slope>1.e-10:
                raise AnalysisError("A nearly flat fold has an ill-defined rotation")
            mid=(points[left[0]]+points[left[-1]])*.5
            signs=[info[k]["corners"].mean(axis=0)-mid for k in (a,b)]
            if signs[0]@signs[1]>=0.:
                raise AnalysisError("Coplanar panels overlap on the same side of the join")
        matched[uid]=dict(row,length_m=math.dist(points[left[0]],points[left[-1]]),
                          normal_angle_deg=math.degrees(math.atan2(slope,normal_a@normal_b)))
    for pair in combinations(sorted(info),2):
        if pair not in pairs and _intersects(*(info[k] for k in pair),tol):
            raise AnalysisError("Two panel envelopes meet without a complete declared join at "+str(pair))
    todo=[min(info)]
    visited=set()
    while todo:
        key=todo.pop()
        if key not in visited:
            visited.add(key)
            todo.extend(connected[key])
    if visited!=info.keys():
        raise AnalysisError("Join all panels in a single connected assembly")
    aliases={k:root(k) for k in sorted(parent)}
    mapped={k:[aliases[n] for n in v] for k,v in edges.items()}
    for record in matched.values():
        record["nodes"]=mapped[record["first"]]
    return aliases,mapped,matched


def _basis(panels,joins):
    info,points,edges,tol=_prepare(panels)
    aliases,edges,matched=_joins(joins,info,points,edges,tol)
    nodes={key:points[key].tolist() for key in aliases if aliases[key]==key}
    if len(nodes)>4096:
        raise AnalysisError("Reduce the assembly to 4096 distinct shell nodes")
    if len(nodes)>_DENSE_LIMIT:
        _columns(aliases,{k:i*6 for i,k in enumerate(nodes)})
    rotations={}
    connected=defaultdict(list)
    for key,actual in aliases.items():
        connected[actual].append(key.split("/")[0])
    for name,parts in sorted(connected.items()):
        axes=info[parts[0]]["axes"]
        folded=any(np.linalg.norm(np.cross(axes[2],info[k]["axes"][2]))>=1.e-6 for k in parts)
        rotations[name]=np.eye(3).tolist() if folded else axes[:2].tolist()
    sheets,cells={},{}
    lines=defaultdict(list)
    for key,row in info.items():
        panel=row["basis"]
        sheets[key]=dict(source=row["source"],origin_m=row["origin"].tolist(),axes=row["axes"].tolist(),
                         **{k:v for k,v in panel.items() if k not in ("nodes","edges","cells","fields","review_required")})
        for uid,cell in panel["cells"].items():
            name=_key(key,uid)
            cells[name]=dict(cell,panel=key,local_id=uid,nodes=[aliases[_key(key,n)] for n in cell["nodes"]])
        for uid in panel["nodes"]:
            _,i,j=uid.split(":")
            for axis,count in (("x",i),("y",j)):
                lines[f"{key}/grid/{axis}:{count}"].append(aliases[_key(key,uid)])
    basis=dict(basis_sha256=fingerprint(dict(schema="folded-shell-v1",panels=panels,joins=joins)),
               nodes=nodes,aliases=aliases,rotation_axes=rotations,cells=cells,edges=edges,joins=matched,
               support_lines=dict(lines),
               panels=sheets,edge_tolerance_m=tol,fields=_FIELDS.copy(),review_required=True,issue_allowed=False,
               net_area_m2=math.fsum(row["net_area_m2"] for row in sheets.values()),
               total_mass_kg=math.fsum(row["total_mass_kg"] for row in sheets.values()))
    return basis,info


@numerical
def folded_shell_basis(panels,joins):
    """Match full panel edges. Keep three rotations only on a noncoplanar fold."""
    return _basis(panels,joins)[0]


def _boundary(basis,supports,index):
    _ids(supports,"shell restraints")
    if not supports:
        raise AnalysisError("Provide explicit shell restraints")
    resolved={}
    for target,row in sorted(supports.items()):
        _keys(row,("translation","rotation","source"))
        _label(row["source"],"restraint source")
        trans=_vector(row["translation"],3,"translation restraints",flags=True)
        if row["rotation"] not in ("free","fixed","about_local_x","about_local_y"):
            raise AnalysisError("Choose fixed, free or a specified local section rotation")
        lock=row["rotation"]!="free"
        if not any(trans) and not lock:
            raise AnalysisError("Choose at least one restrained component")
        if target in basis["edges"]:
            nodes=basis["edges"][target]
        elif target in basis["support_lines"]:
            nodes=basis["support_lines"][target]
        elif target in basis["aliases"]:
            nodes=[basis["aliases"][target]]
        else:
            raise AnalysisError("Unknown shell support edge, grid line or node at "+target)
        axes=basis["panels"][target.split("/")[0]]["axes"]
        for node in nodes:
            current=resolved.setdefault(node,dict(translation=[False]*3,fixed_rotation_axes=[],sources=[]))
            current["translation"]=[a or b for a,b in zip(trans,current["translation"])]
            if lock:
                requested=(basis["rotation_axes"][node] if row["rotation"]=="fixed"
                           else [axes[0 if row["rotation"]=="about_local_x" else 1]])
                current["fixed_rotation_axes"].extend(requested)
            current["sources"].append(target)
    count=len(index)*6
    projector={}
    available=[]
    for uid,i in index.items():
        support=resolved.get(uid,dict(translation=[False]*3,fixed_rotation_axes=[]))
        for j in range(3):
            if not support["translation"][j]:
                available.append((i,np.eye(3)[j]))
        directions=support["fixed_rotation_axes"]
        span=[]
        constraint=np.diag([*support["translation"],False,False,False]).astype(float)
        for j,axis in enumerate(directions+basis["rotation_axes"][uid]):
            v=np.array(axis,dtype=float)
            for old in span:
                v-=(old@v)*old
            length=np.linalg.norm(v)
            if length<1.e-9:
                continue
            v/=length
            span.append(v)
            if j<len(directions):
                constraint[3:,3:]+=np.outer(v,v)
            else:
                available.append((i+3,v))
        if len(span)!=len(basis["rotation_axes"][uid]):
            raise AnalysisError("Ill-defined angular restraint at "+uid)
        if uid in resolved:
            projector[i]=constraint
            support["fixed_rotation_axes"]=[v.tolist() for v in span if v@constraint[3:,3:]@v>.5]
    if len(index)>_DENSE_LIMIT:
        blocks=defaultdict(list)
        for start,values in available:
            i=start-start%6
            axis=np.zeros(6)
            axis[start-i:start-i+3]=values
            blocks[i].append(axis)
        return resolved,projector,{i:np.array(blocks[i]).reshape(-1,6).T for i in index.values()}
    projection=np.zeros((count,len(available)))
    for col,(start,values) in enumerate(available):
        projection[start:start+3,col]=values
    return resolved,projector,projection


def _attachments(basis,edge_actions,nodal,index):
    _ids(edge_actions,"shell edge actions")
    _ids(nodal,"shell node actions")
    vector=np.zeros(len(index)*6)

    def assign(uid,force):
        axes=basis["rotation_axes"][uid]
        if len(axes)==2:
            drill=np.cross(*axes)
            if abs(drill@force[3:])>1.e-10*max(1.e-6,np.linalg.norm(force[3:])):
                raise AnalysisError("An isolated flat shell node cannot carry a drilling moment at "+uid)
        vector[index[uid]:index[uid]+6]+=force

    touched=set()
    for name,row in sorted(nodal.items()):
        if name not in basis["aliases"]:
            raise AnalysisError("Unknown shell load node "+name)
        if basis["aliases"][name] in touched:
            raise AnalysisError("Combine duplicate actions on a shared shell node")
        touched.add(basis["aliases"][name])
        assign(basis["aliases"][name],np.array(_vector(row,6,"point action")))
    touched.clear()
    for name,row in sorted(edge_actions.items()):
        if name not in basis["edges"]:
            raise AnalysisError("Unknown shell load edge "+name)
        per_m=np.array(_vector(row,6,"line action"))
        tags=basis["edges"][name]
        if tuple(sorted(tags)) in touched:
            raise AnalysisError("Combine duplicate actions on a shared shell edge")
        touched.add(tuple(sorted(tags)))
        for a,b in zip(tags,tags[1:]):
            pair_load=per_m*math.dist(basis["nodes"][a],basis["nodes"][b])/2
            assign(a,pair_load)
            assign(b,pair_load)
    return vector


def _map(axes):
    # Beta x is the rotation of the director towards the local x direction.
    # For a right-handed triad that is the physical rotation about local y.
    T=np.zeros((20,24))
    for i in range(4):
        T[5*i:5*i+3,6*i:6*i+3]=axes
        T[5*i+3,6*i+3:6*i+6]=axes[1]
        T[5*i+4,6*i+3:6*i+6]=-axes[0]
    return T


def _assemble(basis,info,loads,index):
    _keys(loads,info)
    n=6*len(index)
    K=np.zeros((n,n)) if len(index)<=_DENSE_LIMIT else None
    imposed,applied=np.zeros(n),np.zeros(n)
    reference=0.
    cells,prepared={},{}
    for name,panel in info.items():
        row=loads[name]
        _keys(row,("source","pressure_Pa","traction_Pa","free_strain"))
        _label(row["source"],"surface load source")
        for field in ("pressure_Pa","traction_Pa"):
            if isinstance(row[field],dict):
                _keys(row[field],panel["basis"]["cells"])
        states,actions,energy=_initial(panel["stack"],row["free_strain"])
        reference+=energy*panel["basis"]["net_area_m2"]
        matrix=_map(panel["axes"])
        panel.update(T=matrix,states=states,actions=actions)
        for tag,local in panel["basis"]["cells"].items():
            uid=_key(name,tag)
            def value(key):
                return row[key][tag] if isinstance(row[key],dict) else row[key]
            p=_number(value("pressure_Pa"),"normal pressure")
            vector=_vector(value("traction_Pa"),3,"global surface traction")
            net=panel["axes"][2]*p+vector
            dx,dy=local["dx_m"],local["dy_m"]
            stamps=(name,dx,dy)
            if stamps not in prepared:
                k,f0=_cell(dx,dy,panel["ABD"],panel["S"],actions)
                prepared[stamps]=(matrix.T@k@matrix,matrix.T@f0)
            stiff,initial=prepared[stamps]
            positions=_dofs(index,basis["cells"][uid]["nodes"],6)
            if K is not None:
                K[np.ix_(positions,positions)]+=stiff
            imposed[positions]+=initial
            rhs=np.zeros(24)
            rhs.reshape(4,6)[:,:3]=net*(dx*dy/4)
            applied[positions]+=rhs
            cell=dict(basis["cells"][uid],pressure_Pa=p,traction_Pa=list(vector),net_traction_Pa=net.tolist())
            cells[uid]=(cell,positions,stiff,initial+rhs)
    return K,applied,imposed,reference,cells


def _field(vector,index):
    return {uid:vector[i:i+6].tolist() for uid,i in index.items()}


def _joined(basis,index,ends,joints,reactions):
    output={}
    for name,edge in basis["joins"].items():
        panels=[edge[k].split("/")[0] for k in ("first","second")]
        pair={p:{} for p in panels}
        residual={}
        joint_action,restraint={},{}
        for uid in edge["nodes"]:
            for panel in panels:
                pair[panel][uid]=ends[uid][panel].tolist()
            i=index[uid]
            reaction=reactions.get(uid,[0.]*6)
            load=joints[i:i+6]
            joint_action[uid]=load.tolist()
            restraint[uid]=reaction
            residual[uid]=(sum(ends[uid].values())-load-reaction).tolist()
        origin=basis["nodes"][edge["nodes"][0]]
        def total(values):
            rows=[_resultant(basis["nodes"][uid],origin,row) for uid,row in values.items()]
            return [math.fsum(r) for r in zip(*rows,strict=True)]
        output[name]=dict(
            origin_m=origin,panel_actions_N_Nm=pair,
            panel_resultants_N_Nm={k:total(row) for k,row in pair.items()},
            joint_actions_N_Nm=joint_action,joint_resultant_N_Nm=total(joint_action),
            reactions_N_Nm=restraint,reaction_resultant_N_Nm=total(restraint),
            residuals_N_Nm=residual,max_joint_residual=max(abs(v) for r in residual.values() for v in r))
    return output


@dataclass
class _Shell:
    panels: dict
    basis: dict
    info: dict
    index: dict
    fixed: dict
    mask: dict
    P: object
    joints: object
    K: object
    distributed: object
    initial: object
    reference: float
    cells: dict
    f: object
    full: object


def _system(panels,joins,basis_sha256,supports,loads,edge_actions,nodal):
    basis,info=_basis(panels,joins)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale folded shell basis. Check panel grids, joins, slopes and layers")
    nodes=basis["nodes"]
    index={uid:i*6 for i,uid in enumerate(nodes)}
    fixed,mask,P=_boundary(basis,supports,index)
    joints=_attachments(basis,edge_actions,nodal,index)
    K,distributed,initial,reference,cells=_assemble(basis,info,loads,index)
    f=distributed+joints
    return _Shell(panels,basis,info,index,fixed,mask,P,joints,K,distributed,initial,reference,cells,f,f+initial)


def _finish(system,u,condition,*,moving=False,strip=None):
    panels,basis,info,index=system.panels,system.basis,system.info,system.index
    nodes=basis["nodes"]
    fixed,mask,joints=system.fixed,system.mask,system.joints
    K,distributed,initial,reference=system.K,system.distributed,system.initial,system.reference
    cells,f,full=system.cells,system.f,system.full
    if K is None:
        residual=-full.copy()
        for _,positions,stiff,_ in cells.values():
            residual[positions]+=stiff@u[positions]
        free_count=sum(p.shape[1] for p in system.P.values())
    else:
        residual=K@u-full
        free_count=system.P.shape[1]
    force=max(1.,float(np.max(abs(full))),float(np.max(abs(f))))
    tolerance=1.e-7*force
    restrained=np.zeros_like(residual)
    for i,projector in mask.items():
        restrained[i:i+6]=projector@residual[i:i+6]
    if moving:
        tolerance=max(tolerance,1.e-7*float(np.max(abs(restrained))))
    error=float(np.max(abs(residual-restrained),initial=0.))
    if error>tolerance:
        raise AnalysisError("The folded shell free-coordinate residual exceeds tolerance")
    movements=_field(u,index)
    loads_world=_field(f,index)
    reaction=_field(restrained,index)
    origin=nodes[min(nodes)]
    resultants=[_resultant(nodes[k],origin,v) for row in (loads_world,reaction) for k,v in row.items()]
    equilibrium=_balance(resultants,"folded shell")
    reactions={k:reaction[k] for k in sorted(fixed)}
    elements,ends={},defaultdict(dict)
    energies=[]
    for uid,(row,dofs,stiff,action) in sorted(cells.items()):
        name=row["panel"]
        panel=info[name]
        values=u[dofs]
        energies.append(_recover(row,panel["T"]@values,panel["stack"],panel["ABD"],panel["S"],
                                 panel["states"],panel["actions"]))
        local=(stiff@values-action).reshape(4,6)
        for key,vector in zip(row["nodes"],local,strict=True):
            ends[key].setdefault(name,np.zeros(6))
            ends[key][name]+=vector
        elements[uid]=row
    energy=math.fsum(energies)
    external,eigen=float(u@f),float(u@initial)
    transfer=float(u@restrained)/2 if moving else 0.
    difference=energy-((external-eigen)/2+reference+transfer)
    if abs(difference)>1.e-7*max(1.,energy,reference,abs(external),abs(eigen),abs(transfer)):
        raise AnalysisError("The through-depth shell energy does not match the applied work")
    interface=_joined(basis,index,ends,joints,reactions)
    if any(row["max_joint_residual"]>tolerance for row in interface.values()):
        raise AnalysisError("Unbalanced folded shell interface")
    peaks={}
    for measure in _COMPONENTS:
        key,value=max(((k,row["peaks"][measure]) for k,row in elements.items()),
                      key=lambda item:abs(item[1]["signed_Pa"]))
        peaks[measure]=dict(value,element=key,panel=elements[key]["panel"])
    key=max(movements,key=lambda name:math.hypot(*movements[name][:3]))
    peak=dict(node=key,magnitude_m=math.hypot(*movements[key][:3]),translation_m=movements[key][:3])
    transverse=max((dict(node=k,panel=name,signed_m=float(result["axes"][2]@movements[k][:3]))
                    for name,result in info.items()
                    for k in (basis["aliases"][_key(name,n)] for n in result["basis"]["nodes"])),
                   key=lambda row:abs(row["signed_m"]))
    warnings=["Check mesh size at folds, corners and material changes. The reported rotations exclude flat drilling.",
              "Edge actions are signed totals on each panel. Include the shared loads and reactions at the fold."]
    if any(panel["mesh"]["openings"] for panel in panels.values()):
        warnings.append("An opening corner may have a local stress singularity.")
    return dict(basis=basis,fields=_FIELDS.copy(),nodes=nodes,displacements=movements,reactions=reactions,
                peak_transverse=transverse,
                supports=fixed,elements=elements,peaks=peaks,peak_translation=peak,interfaces=interface,
                external_actions=loads_world,pressure_actions=_field(distributed,index),
                applied_force_dot_displacement_J=external,free_strain_dot_displacement_J=eigen,
                restrained_free_strain_energy_J=reference,strain_energy_J=energy,work_balance_error_J=difference,
                equilibrium=equilibrium,max_free_residual=error,free_dofs=free_count,scaled_condition_number=condition,
                **({"strip_solver":strip} if strip else {}),
                **({"interface_work_J":transfer} if moving else {}),
                solver="NumPy "+np.__version__+" / LAPACK",review_required=True,issue_allowed=False,
                warnings=warnings,scope="Rectangular first-order shear laminates with continuous midsurface joins. "
                "Full translation and common director rotation on each declared grid line. "
                "No geometric nonlinearity, independent drilling stiffness, hinge, slip or physical seam design.")


@numerical
def folded_shell(panels,joins,basis_sha256,supports,loads,edge_actions,nodal):
    """Solve a conforming assembly with no artificial drilling spring or stiffness."""
    system=_system(panels,joins,basis_sha256,supports,loads,edge_actions,nodal)
    if system.K is None:
        from ._analysis_strip import solve
        u,_,stats=solve(system)
        return _finish(system,u,None,strip=stats)
    P=system.P
    q,condition=_solve(P.T@system.K@P,P.T@system.full)
    return _finish(system,P@q,condition)


def _refine(study,probe,changes):
    _ids(changes,"folded shell refinements")
    panels=study["input"]["panels"]
    if not changes or changes.keys()-panels.keys():
        raise AnalysisError("Give new grid lines for at least one existing panel")
    updated=deepcopy(study)
    data=updated["input"]
    parents,index={},{}
    for name,split in sorted(changes.items()):
        old=panels[name]["mesh"]
        mesh,parents[name]=_split_mesh(old,split)
        data["panels"][name]["mesh"]=mesh
        index[name]={axis:[mesh[axis+"_m"].index(v) for v in old[axis+"_m"]] for axis in ("x","y")}

    def rename(label):
        panel,local=label.split("/",1)
        if panel in index:
            if local.startswith("n:"):
                _,i,j=local.split(":")
                return f"{panel}/n:{index[panel]['x'][int(i)]}:{index[panel]['y'][int(j)]}"
            if local.startswith("grid/"):
                axis,i=local[5:].split(":")
                return f"{panel}/grid/{axis}:{index[panel][axis][int(i)]}"
        return label

    basis=folded_shell_basis(data["panels"],data["joins"])
    data["basis_sha256"]=basis["basis_sha256"]
    for field in ("supports","nodal"):
        data[field]={rename(k):v for k,v in data[field].items()}
    for name,parent in parents.items():
        selected=[r["local_id"] for r in basis["cells"].values() if r["panel"]==name]
        for key in ("pressure_Pa","traction_Pa"):
            row=data["loads"][name]
            row[key]=_split_loads(row[key],selected,parent)
    return updated,rename(probe)


def _external(result,origin):
    rows=[_resultant(result["nodes"][key],origin,v) for key,v in result["external_actions"].items()]
    return [math.fsum(col) for col in zip(*rows,strict=True)]


@numerical
def folded_refinement(study,probe,refinements,absolute_tolerances):
    """Compare the same panel-normal point movement, stored energy and applied forces."""
    from .analysis_studies import run_study

    if not isinstance(study,dict) or study.get("operation")!="folded_shell":
        raise AnalysisError("Provide a complete folded_shell request")
    _label(probe,"shell probe")
    if not isinstance(refinements,list) or not 1<=len(refinements)<=8:
        raise AnalysisError("Use one to eight sets of additional shell grid lines")
    _keys(absolute_tolerances,("deflection_m","strain_energy_J"))
    limits={k:_number(v,k+" tolerance",positive=True) for k,v in sorted(absolute_tolerances.items())}
    current,node=study,probe
    series=[]
    for i in range(len(refinements)+1):
        report=run_study(current)
        result=report["result"]
        basis=result["basis"]
        if node not in basis["aliases"]:
            raise AnalysisError("Choose an existing shell probe on an active panel")
        canonical=basis["aliases"][node]
        normal=basis["panels"][node.split("/")[0]]["axes"][2]
        support=result["supports"].get(canonical,{}).get("translation",[False]*3)
        if not any(abs(v)>1.e-9 and not locked for v,locked in zip(normal,support)):
            raise AnalysisError("Use a shell probe with free motion normal to its chosen panel")
        point=result["nodes"][canonical]
        if not series:
            origin=point
        row=dict(node=node,canonical=canonical,point_m=point,normal=normal,cells=len(result["elements"]),
                 nodes=len(result["nodes"]),input_sha256=report["input_sha256"],net_area_m2=basis["net_area_m2"],
                 external_resultant_N_Nm=_external(result,origin),strain_energy_J=result["strain_energy_J"],
                 deflection_m=math.fsum(a*b for a,b in zip(normal,result["displacements"][canonical][:3])),
                 absolute_changes=None,within_tolerance=None)
        if series:
            if math.dist(series[0]["point_m"],point)>basis["edge_tolerance_m"] or series[0]["normal"]!=normal:
                raise AnalysisError("The shell refinement moved the physical probe or its normal")
            if not math.isclose(series[0]["net_area_m2"],row["net_area_m2"],abs_tol=1.e-8,rel_tol=1.e-10):
                raise AnalysisError("A shell refinement changed the loaded area")
            base=series[0]["external_resultant_N_Nm"]
            _balance([base,[-v for v in row["external_resultant_N_Nm"]]],"shell mesh refinement")
            changes={k:abs(row[k]-series[-1][k]) for k in limits}
            row.update(absolute_changes=changes,within_tolerance=all(changes[k]<=limits[k] for k in limits))
        series.append(row)
        if i<len(refinements):
            current,node=_refine(current,node,refinements[i])
    converged=len(series)>=3 and all(r["within_tolerance"] for r in series[-2:])
    return dict(review_required=True,issue_allowed=False,series=series,final_study=current,
                source_sha256=series[0]["input_sha256"],two_successive_changes_within_tolerance=converged,
                moment_origin_m=origin,
                scope="Nested matched panel grids. Check the signed normal motion at the named probe and total "
                      "stored energy. All force and moment components refer to the original probe. "
                      "No guarantee for other points, stresses or physical joint design.")
