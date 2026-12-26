"""Orthotropic laminated flat panels over nonuniform rectangular grids."""
from __future__ import annotations

from itertools import product
import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_continuum import (_dofs, _node, _nodal, _plate_kinematics,
                                  _response, _support_flags)
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


_FIELDS = ["u", "v", "w", "beta_x", "beta_y"]
_COMPONENTS = ("normal_1_Pa", "normal_2_Pa", "shear_12_Pa")


def _coordinates(axis, label):
    if not isinstance(axis, list) or not 2 <= len(axis) <= 128:
        raise AnalysisError("Choose two to 128 grid lines in each direction")
    values = _vector(axis,len(axis),label)
    if values[0] != 0. or any(b-a < 1e-8 for a,b in zip(values,values[1:])):
        raise AnalysisError("Panel grid lines must start at zero and increase by at least 10 nanometres")
    return values


def _mesh(mesh,limit=256):
    _keys(mesh, ("x_m", "y_m", "openings"))
    x, y = (_coordinates(mesh[key],key) for key in ("x_m","y_m"))
    if len(x)*len(y) > limit:
        raise AnalysisError(f"Use at most {limit} panel grid intersections")
    _ids(mesh["openings"], "openings")
    edges, removed, frames = {}, set(), {}
    for name, limits in sorted(mesh["openings"].items()):
        _keys(limits, ("x_m","y_m"))
        bounds = []
        for axis,key in ((x,"x_m"),(y,"y_m")):
            a,b = _vector(limits[key],2,name+" opening extent")
            if a not in axis or b not in axis or not 0. < a < b < axis[-1]:
                raise AnalysisError("Align each interior opening with existing grid lines")
            bounds.extend((axis.index(a),axis.index(b)))
        a,b,c,d = bounds
        if any(not (b<l or r<a or d<m or n<c) for l,r,m,n in frames.values()):
            raise AnalysisError("Openings cannot overlap or touch")
        frames[name] = (a,b,c,d)
        removed.update(product(range(a,b),range(c,d)))
    frames[""] = (0,len(x)-1,0,len(y)-1)
    for key,(a,b,c,d) in frames.items():
        prefix = "opening/"+key+"/" if key else ""
        for i,side in ((a,"x0"),(b,"x1")):
            edges[prefix+side] = [_node((i,j)) for j in range(c,d+1)]
        for j,side in ((c,"y0"),(d,"y1")):
            edges[prefix+side] = [_node((i,j)) for i in range(a,b+1)]
    elements, used = {}, set()
    for i,j in product(range(len(x)-1),range(len(y)-1)):
        if (i,j) in removed:
            continue
        corners = [(i,j),(i+1,j),(i+1,j+1),(i,j+1)]
        used.update(corners)
        elements[f"q:{i}:{j}"] = dict(nodes=[_node(pair) for pair in corners], dx_m=x[i+1]-x[i], dy_m=y[j+1]-y[j])
    nodes = {_node((i,j)):[x[i],y[j]] for i,j in sorted(used)}
    area = math.fsum(cell["dx_m"]*cell["dy_m"] for cell in elements.values())
    return nodes,elements,edges,area


def _material(item):
    _keys(item, ("class", "source", "E1_Pa", "E2_Pa", "nu12", "G12_Pa", "G13_Pa", "G23_Pa", "density_kg_m3"))
    _label(item["class"], "lamina class")
    _label(item["source"], "lamina source")
    E1,E2,G12,G13,G23,rho = (_number(item[k],k,positive=True) for k in (
        "E1_Pa","E2_Pa","G12_Pa","G13_Pa","G23_Pa","density_kg_m3"))
    nu = _number(item["nu12"],"nu12")
    divisor = 1.-nu**2*E2/E1
    if divisor < 1e-10:
        raise AnalysisError("The reciprocal plane stress data must give positive compliance")
    Q = np.array([[E1,nu*E2,0.],[nu*E2,E2,0.],[0.,0.,G12*divisor]])/divisor
    return Q,np.diag([G13,G23]),rho


def _rotation(degrees):
    t = _number(degrees,"grain direction")
    if abs(t) > 360.:
        raise AnalysisError("Use an angle within one complete turn from x")
    c,s = math.cos(math.radians(t)),math.sin(math.radians(t))
    if t%90. == 0.:
        c,s = float(round(c)),float(round(s))
    T = np.array([[c*c,s*s,c*s],[s*s,c*c,-c*s],[-2*c*s,2*c*s,c*c-s*s]])
    return T,np.array([[c,s],[-s,c]])


def _basis(mesh, materials, layers, shear, *, limit=256):
    nodes, cells, edges, area = _mesh(mesh,limit)
    _ids(materials,"layer materials")
    _keys(shear, ("source","model","factor"))
    _label(shear["source"],"transverse shear basis")
    factor = _number(shear["factor"],"shear factor",positive=True)
    if factor > 1. or shear["model"] not in ("constant_strain","constant_stress"):
        raise AnalysisError("Choose constant_strain or constant_stress and a shear factor in (0,1]")
    if not isinstance(layers,list) or not 1 <= len(layers) <= 32:
        raise AnalysisError("Supply one to 32 layers from the negative to the positive face")
    pending = {}
    for layer in layers:
        _keys(layer, ("id","material","angle_deg","thickness_m"))
        key = _label(layer["id"],"layer identifier")
        mat = _label(layer["material"],"layer material")
        if key in pending or mat not in materials:
            raise AnalysisError("Use unique layer IDs and known materials")
        h = _number(layer["thickness_m"],"layer thickness",positive=True)
        pending[key] = (mat,h,*_rotation(layer["angle_deg"]))
    if materials.keys() != {entry[0] for entry in pending.values()}:
        raise AnalysisError("Remove unused laminate material records")
    total = math.fsum(item[1] for item in pending.values())
    ABD, shear_sum = np.zeros((6,6)),np.zeros((2,2))
    z, mass, stack, faces = -total/2,0.,{},{}
    for key,(mat,h,T,R) in pending.items():
        Q,S,rho = _material(materials[mat])
        centre = z+h/2
        if not z < z+h:
            raise AnalysisError("Layer thickness is below numerical resolution")
        # Global engineering strain to local engineering strain via T.
        # The work-conjugate global stress is T.T times local stress.
        q = T.T @ Q @ T
        ABD[:3,:3] += h*q
        ABD[3:,3:] += h*(centre**2+h*h/12)*q
        ABD[:3,3:] += h*centre*q
        shear_sum += h*(R.T @ (S if shear["model"]=="constant_strain" else np.linalg.inv(S)) @ R)
        mass += h*rho
        stack[key] = (h,centre,T,Q)
        faces[key] = dict(material=mat,negative_m=z,positive_m=z+h)
        z += h
    ABD[3:,:3] = ABD[:3,3:].T
    ABD = (ABD+ABD.T)/2
    S = factor*(shear_sum if shear["model"]=="constant_strain" else total**2*np.linalg.inv(shear_sum))
    np.linalg.cholesky(ABD)
    np.linalg.cholesky(S)
    basis = dict(
        basis_sha256=fingerprint(dict(schema="laminate-panel-v1",mesh=mesh,materials=materials,layers=layers,shear=shear)),
        review_required=True, nodes=nodes, cells=cells, edges=edges, fields=list(_FIELDS), interfaces=faces,
        net_area_m2=area, total_thickness_m=total, mass_kg_m2=mass, total_mass_kg=mass*area,
        A_N_m=ABD[:3,:3].tolist(), B_N=ABD[:3,3:].tolist(), D_Nm=ABD[3:,3:].tolist(),
        transverse_shear_N_m=S.tolist(),
    )
    return basis,stack,ABD,S


@numerical
def panel_basis(mesh, materials, layers, shear):
    """Identify active cells, edge labels, layer interfaces and stiffness blocks."""
    return _basis(mesh,materials,layers,shear)[0]


def _initial(stack, free_strain):
    _ids(free_strain, "free_strain")
    if free_strain and free_strain.keys() != stack.keys():
        raise AnalysisError("Provide free strain at every layer or use an empty map for none")
    states, actions, energy = {}, np.zeros(6), 0.
    for key,(h,z,T,Q) in stack.items():
        e = np.array(_vector(free_strain.get(key,[0.,0.,0.]),3,"local free strain"))
        states[key] = e
        force = h*(T.T @ Q @ e)
        actions[:3] += force
        actions[3:] += z*force
        energy += h*float(e @ Q @ e)/2
    return states, actions, energy


def _fields(xi, eta, dx, dy):
    bending,membrane,shear = _plate_kinematics(xi,eta,dx,dy,5)
    return np.vstack([membrane,bending]),shear


def _cell(dx,dy,ABD,S,actions):
    """Integrate the same edge-tied shell in any local rectangular panel basis."""
    g=1/math.sqrt(3)
    k,f0=np.zeros((20,20)),np.zeros(20)
    for xi,eta in product((-g,g),repeat=2):
        B,Bs=_fields(xi,eta,dx,dy)
        k+=(B.T@ABD@B+Bs.T@S@Bs)*dx*dy/4
        f0+=(B.T@actions)*dx*dy/4
    return k,f0


def _recover(cell, values, stack, ABD, S, states, actions):
    dx,dy = cell["dx_m"],cell["dy_m"]
    B,Bs = _fields(0.,0.,dx,dy)
    d = B @ values
    resultant = ABD @ d - actions
    cell.update(strain_mid=d[:3].tolist(), curvature_per_m=d[3:].tolist(),
                membrane_N_per_m=resultant[:3].tolist(), moments_Nm_per_m=resultant[3:].tolist(),
                shear_N_per_m=(S @ Bs @ values).tolist(), layer_centres={}, layer_faces={}, peaks={})
    # For this rectangular interpolation, the bilinear-through-depth stress
    # components reach each signed extreme on a corner of a material face.
    corners = [_fields(xi,eta,dx,dy)[0] @ values for xi,eta in ((-1,-1),(1,-1),(1,1),(-1,1))]
    for key,(h,z,T,Q) in stack.items():
        centre = Q @ (T @ (d[:3]+z*d[3:])-states[key])
        cell["layer_centres"][key] = centre.tolist()
        cell["layer_faces"][key] = {}
        for face,position in (("negative",z-h/2),("positive",z+h/2)):
            cell["layer_faces"][key][face] = (Q @ (T @ (d[:3]+position*d[3:])-states[key])).tolist()
            for name,state in zip(cell["nodes"],corners):
                stress = Q @ (T @ (state[:3]+position*state[3:])-states[key])
                for measure,v in zip(_COMPONENTS,stress):
                    old = cell["peaks"].get(measure)
                    if old is None or abs(v) > abs(old["signed_Pa"]):
                        cell["peaks"][measure] = dict(signed_Pa=float(v), node=name, face=face,
                                                      z_m=position, layer=key)
    stored, g = 0., 1/math.sqrt(3)
    for xi,eta in product((-g,g),repeat=2):
        B,Bs = _fields(xi,eta,dx,dy)
        strain,gamma = B @ values,Bs @ values
        energy = float(gamma @ S @ gamma)
        for key,(h,z,T,Q) in stack.items():
            elastic = T @ (strain[:3]+z*strain[3:])-states[key]
            slope = T @ strain[3:]
            energy += h*float(elastic @ Q @ elastic) + h**3/12*float(slope @ Q @ slope)
        stored += energy*dx*dy/8
    cell["strain_energy_J"] = stored
    return stored


@numerical
def laminated_panel(mesh, materials, layers, shear, basis_sha256, supports, pressure_Pa,
                    edge_actions, nodal, free_strain):
    """Five fields on rectangular flat-shell cells with through-depth material interfaces."""
    basis, stack, ABD, S = _basis(mesh,materials,layers,shear)
    if basis["basis_sha256"] != basis_sha256:
        raise AnalysisError("Stale panel basis. Recheck layer order, openings, mesh, restraints and loads")
    states, actions, initial_energy = _initial(stack,free_strain)
    nodes, edges = basis["nodes"],basis["edges"]
    index = {key:5*i for i,key in enumerate(nodes)}
    if isinstance(pressure_Pa,dict) and pressure_Pa.keys() != basis["cells"].keys():
        raise AnalysisError("Provide a pressure for each active cell and none over an opening")
    n = 5*len(nodes)
    f, imposed, K = np.zeros(n),np.zeros(n),np.zeros((n,n))
    cache, cells = {},{}
    for name, info in basis["cells"].items():
        dx,dy = info["dx_m"],info["dy_m"]
        if (dx,dy) not in cache:
            cache[dx,dy] = _cell(dx,dy,ABD,S,actions)
        k,f0 = cache[dx,dy]
        dofs = _dofs(index,info["nodes"],5)
        K[np.ix_(dofs,dofs)] += k
        imposed[dofs] += f0
        load = pressure_Pa[name] if isinstance(pressure_Pa,dict) else pressure_Pa
        p = _number(load,name+" pressure")
        f[dofs[2::5]] += p*dx*dy/4
        cells[name] = dict(info,pressure_Pa=p)
    _ids(edge_actions,"edge actions")
    for key, row in sorted(edge_actions.items()):
        if key not in edges:
            raise AnalysisError("Unknown outer or opening edge")
        per_m = np.array(_vector(row,5,"panel edge action"))
        for a,b in zip(edges[key],edges[key][1:]):
            load = per_m*math.dist(nodes[a],nodes[b])/2
            for node in (a,b):
                i = index[node]
                f[i:i+5] += load
    _nodal(nodes,index,f,nodal,5)
    flags = _support_flags(nodes,supports,_FIELDS,edges)
    u,result = _response(nodes,index,_FIELDS,K,f+imposed,flags)
    energy = math.fsum(_recover(cell,u[_dofs(index,cell["nodes"],5)],stack,ABD,S,states,actions)
                       for cell in cells.values())
    ext, eigen = float(u @ f),float(u @ imposed)
    reference = initial_energy*basis["net_area_m2"]
    error = energy - ((ext-eigen)/2+reference)
    if abs(error) > 1e-7*max(1.,energy,reference,abs(ext),abs(eigen)):
        raise AnalysisError("The panel strain energy failed its independent balance check")
    peaks = {}
    for measure in _COMPONENTS:
        name, data = max(((uid,cell["peaks"][measure]) for uid,cell in cells.items()),
                         key=lambda item: abs(item[1]["signed_Pa"]))
        peaks[measure] = dict(data,element=name)
    node, movement = max(result["displacements"].items(),key=lambda item:abs(item[1][2]))
    warnings = ["Check mesh sensitivity. Local layer stresses do not establish a resistance."]
    if mesh["openings"]:
        warnings.append("Re-entrant corners can have singular stress. Review the opening details independently.")
    result.update(kind="laminated_panel", elements=cells, edges=edges, peaks=peaks, warnings=warnings,
                  peak_transverse=dict(node=node,signed_m=movement[2]), strain_energy_J=energy,
                  work_balance_error_J=error, applied_force_dot_displacement_J=ext,
                  free_strain_dot_displacement_J=eigen, restrained_free_strain_energy_J=reference,
                  basis={k:v for k,v in basis.items() if k not in ("edges","cells","nodes","fields")},
                  scope="Rectangular orthotropic first-order shear shell. Perfectly bonded layers. "
                        "Flat geometry, uniform local free strain per layer, prescribed equivalent transverse "
                        "shear and linear response. No rolling shear failure, interface slip, 3D edge effects, "
                        "moisture prediction, damage, local singularity extrapolation or material resistance.")
    return result


def _split_mesh(old, split):
    """Keep old coordinates exact and identify each new cell's parent."""
    _keys(split, ("x_m","y_m"))
    mesh = dict(old)
    parent = []
    for key in ("x_m","y_m"):
        axis = old[key]
        new = split[key]
        if not isinstance(new,list) or len(new)>128:
            raise AnalysisError("Give up to 128 new lines per panel direction")
        entries = _vector(new,len(new),key)
        if (any(not 0. < x < axis[-1] or x in axis for x in entries)
                or len(set(entries)) != len(entries)):
            raise AnalysisError("Panel refinements require distinct new interior grid lines")
        refined = sorted(axis+new)
        mesh[key] = refined
        parent.append([max(i for i,v in enumerate(axis) if v <= a) for a in refined[:-1]])
    if not split["x_m"] and not split["y_m"]:
        raise AnalysisError("Add at least one panel grid line")
    return mesh,parent


def _split_loads(field, cells, parent):
    if not isinstance(field,dict):
        return field
    mapped = {}
    for name in cells:
        _,i,j = name.split(":")
        original = f"q:{parent[0][int(i)]}:{parent[1][int(j)]}"
        mapped[name] = field[original]
    return mapped


def _refined(study, result, split):
    """Insert full coordinate lines and transfer physical point coordinates exactly."""
    from copy import deepcopy

    updated = deepcopy(study)
    data = updated["input"]
    data["mesh"],parent = _split_mesh(data["mesh"],split)
    basis = panel_basis(**{k:data[k] for k in ("mesh","layers","materials","shear")})
    data["basis_sha256"] = basis["basis_sha256"]
    labels = {tuple(point):name for name,point in basis["nodes"].items()}
    ids = {name:labels[tuple(point)] for name,point in result["nodes"].items()}
    data["supports"] = {ids.get(k,k):v for k,v in data["supports"].items()}
    data["nodal"] = {ids[k]:v for k,v in data["nodal"].items()}
    data["pressure_Pa"] = _split_loads(data["pressure_Pa"], basis["cells"],parent)
    return updated,ids


@numerical
def panel_refinement(study, probe, refinements, absolute_tolerances):
    """Track deflection and energy under nested refinements of an identified panel."""
    from .analysis_studies import run_study

    if not isinstance(study,dict) or study.get("operation") != "laminated_panel":
        raise AnalysisError("Provide a complete laminated_panel request")
    _label(probe,"probe node")
    if not isinstance(refinements,list) or not 1 <= len(refinements) <= 8:
        raise AnalysisError("Use one to eight sets of additional grid lines")
    _keys(absolute_tolerances, ("deflection_m","strain_energy_J"))
    limits = {k:_number(v,k+" tolerance",positive=True) for k,v in sorted(absolute_tolerances.items())}
    current = study
    node = probe
    series = []
    for i in range(len(refinements)+1):
        report = run_study(current)
        result = report["result"]
        if node not in result["nodes"]:
            raise AnalysisError("Choose an existing active panel probe")
        for label, fields in current["input"]["supports"].items():
            if "w" in fields and node in result["edges"].get(label,[label]):
                raise AnalysisError("The panel probe must have free transverse displacement")
        point = result["nodes"][node]
        pressure = math.fsum(r["pressure_Pa"]*r["dx_m"]*r["dy_m"] for r in result["elements"].values())
        row = dict(node=node, point_m=point, cells=len(result["elements"]), nodes=len(result["nodes"]),
                   input_sha256=report["input_sha256"], net_area_m2=result["basis"]["net_area_m2"],
                   pressure_resultant_N=pressure, strain_energy_J=result["strain_energy_J"],
                   deflection_m=result["displacements"][node][2], absolute_changes=None, within_tolerance=None)
        if series:
            for k in ("net_area_m2","pressure_resultant_N"):
                if not math.isclose(series[0][k],row[k],abs_tol=1e-8,rel_tol=1e-10):
                    raise AnalysisError("Refinement changed the panel area or pressure resultant")
            if series[0]["point_m"] != point:
                raise AnalysisError("Refinement moved the panel probe")
            changes = {k:abs(row[k]-series[-1][k]) for k in limits}
            row.update(absolute_changes=changes,within_tolerance=all(changes[k]<=limits[k] for k in limits))
        series.append(row)
        if i < len(refinements):
            current,ids = _refined(current,result,refinements[i])
            node = ids[node]
    converged = len(series)>=3 and all(r["within_tolerance"] for r in series[-2:])
    return dict(review_required=True,series=series,final_study=current,source_sha256=series[0]["input_sha256"],
                two_successive_changes_within_tolerance=converged,
                scope="Nested grid lines, fixed point-load coordinates and unaltered pressure patches. "
                      "Test deflection and stored energy only. No uniform stress convergence or error bound.")
