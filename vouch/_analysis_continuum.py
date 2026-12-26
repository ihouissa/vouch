"""Small isotropic linear elasticity studies on explicit surface and volume meshes.

All local axes and components are Cartesian. Plate rotations beta_x and
beta_y are director tilts, so u(x, y, z) = u0(x, y) + z * beta_x(x, y).
"""
from __future__ import annotations

import math
from collections import defaultdict
from itertools import combinations, permutations, product

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np
from ._analysis_modes import numerical


def _material(elastic_modulus, poisson):
    E = _number(elastic_modulus, "elastic_modulus", positive=True)
    nu = _number(poisson, "Poisson ratio")
    if not -1 < nu < .49:
        raise AnalysisError("Use -1 < Poisson ratio < 0.49 for the supported isotropic elements")
    return E, nu


def _node(indices):
    return "n:" + ":".join(map(str, indices))


def _grid(size_m, cells, dimension):
    size = _vector(size_m, dimension, "size_m")
    if min(size) < 1e-8:
        raise AnalysisError("Mesh dimensions must exceed 10 nanometres")
    if (not isinstance(cells, (list, tuple)) or len(cells) != dimension
            or any(type(k) is not int or not 1 <= k <= 255 for k in cells)
            or math.prod(k+1 for k in cells) > 256):
        raise AnalysisError("Use positive cell counts with at most 256 nodes")
    nodes, boundaries = {}, defaultdict(list)
    for indices in product(*(range(n+1) for n in cells)):
        key = _node(indices)
        nodes[key] = [extent*i/n for extent, i, n in zip(size, indices, cells)]
        for axis, i, n in zip("xyz", indices, cells):
            if i in (0, n):
                boundaries[axis + ("0" if i == 0 else "1")].append(key)
    return nodes, dict(boundaries)


def _support_flags(nodes, supports, fields, boundaries):
    _ids(supports, "supports")
    if not supports:
        raise AnalysisError("Specify continuum restraints")
    flags = {}
    for label, names in supports.items():
        if (not isinstance(names, (list, tuple)) or not names
                or any(name not in fields for name in names) or len(set(names)) != len(names)):
            raise AnalysisError(f"Use a non-empty subset of {fields} as restraints")
        if label not in boundaries and label not in nodes:
            raise AnalysisError(f"Unknown support location {label}")
        for node in boundaries.get(label, [label]):
            row = flags.setdefault(node, [False]*len(fields))
            for name in names:
                row[fields.index(name)] = True
    return flags


def _nodal(nodes, index, f, loads, n):
    _ids(loads, "nodal loads")
    for key, row in loads.items():
        if key not in nodes:
            raise AnalysisError("Nodal load references an unknown node")
        i = index[key]
        f[i:i+n] += _vector(row, n, key + " nodal load")


def _balance(nodes, forces, fields):
    """Include moments conjugate to beta_x (about y) and beta_y (about -x)."""
    terms = []
    for key, vector in forces.items():
        vals = dict(zip(fields, vector, strict=True))
        F = np.array([vals.get(name, 0.) for name in ("u", "v", "w")])
        point = list(nodes[key]) + [0.]*(3-len(nodes[key]))
        torque = np.cross(point, F)
        torque += [-vals.get("beta_y", 0.), vals.get("beta_x", 0.), 0.]
        terms.append(F.tolist() + torque.tolist())
    total = [math.fsum(row) for row in zip(*terms)]
    scale = [max(1., math.fsum(abs(x) for x in row)) for row in zip(*terms)]
    if any(abs(v) > 1e-7*d for v, d in zip(total, scale)):
        raise AnalysisError("Resultant continuum forces or moments failed equilibrium")
    return {"forces_N": total[:3], "moments_Nm": total[3:]}


def _response(nodes, index, fields, K, f, supports):
    n = len(fields)
    fixed = np.zeros(len(f), dtype=bool)
    _ids(supports, "supports")
    if not supports:
        raise AnalysisError("Specify supports")
    for name, flags in supports.items():
        if name not in index:
            raise AnalysisError(f"Unknown support node {name}")
        i = index[name]
        fixed[i:i+n] = _vector(flags, n, name + " support", flags=True)
    free = np.flatnonzero(~fixed)
    u = np.zeros_like(f)
    u[free], condition = _solve(K[np.ix_(free, free)], f[free])
    residual = K@u - f
    error = float(np.max(abs(residual[free]), initial=0))
    if error > 1e-7*max(1., max(abs(f))):
        raise AnalysisError("A continuum free-coordinate residual exceeded tolerance")
    reactions = {}
    displacements = {}
    forces = {}
    for key, i in index.items():
        displacements[key] = u[i:i+n].tolist()
        reaction = residual[i:i+n]*fixed[i:i+n]
        if key in supports:
            reactions[key] = reaction.tolist()
        forces[key] = (f[i:i+n]+reaction).tolist()
    return u, {
        "review_required": True, "solver": "NumPy " + np.__version__ + " / LAPACK",
        "fields": list(fields), "nodes": nodes, "displacements": displacements,
        "reactions": reactions, "equilibrium": _balance(nodes, forces, fields),
        "max_free_residual": error, "scaled_condition_number": condition,
        "strain_energy_J": float(u@f/2),
    }


def _dofs(index, corners, count):
    return [index[name]+i for name in corners for i in range(count)]


def _plane_B(grad_x, grad_y, size, start):
    B = np.zeros((3, 4*size))
    B[0, start::size], B[1, start+1::size] = grad_x, grad_y
    B[2, start::size], B[2, start+1::size] = grad_y, grad_x
    return B


def _plate_kinematics(xi, eta, dx, dy, n):
    """Q4 interpolation on an axis-aligned rectangle with edge-tied shear."""
    sx = np.array([-1., 1., 1., -1.])
    sy = np.array([-1., -1., 1., 1.])
    gx = sx*(1+sy*eta)/(2*dx)
    gy = sy*(1+sx*xi)/(2*dy)
    bending = _plane_B(gx, gy, n, n-2)
    membrane = _plane_B(gx, gy, n, 0) if n == 5 else np.zeros_like(bending)
    # For a rectangle the interpolation between opposite tying points equals
    # sampling gamma_xz at xi=0 and gamma_yz at eta=0.
    shear = np.zeros((2, 4*n))
    shear[0, n-3::n], shear[1, n-3::n] = gx, gy
    shear[0, n-2::n], shear[1, n-1::n] = (1+sy*eta)/4, (1+sx*xi)/4
    return bending, membrane, shear


def _plane_mises(stress):
    x, y, shear = map(float, stress)
    return math.sqrt(x*x+y*y-x*y+3*shear*shear)


@numerical
def surface_analysis(kind, size_m, cells, thickness_m, elastic_modulus, poisson, shear_factor,
                     supports, pressure_Pa, edge_actions, nodal):
    """Rectangular Mindlin plate or coplanar membrane plus bending shell.

    Plate fields [w, beta_x, beta_y]. Flat shell adds [u, v] before these.
    Edge actions are forces and generalised couples per metre. Pressure is a
    signed global z action on the entire surface or a full map of cell values.
    """
    if kind not in ("plate", "flat_shell"):
        raise AnalysisError("Choose plate or flat_shell")
    fields = (["u", "v"] if kind == "flat_shell" else []) + ["w", "beta_x", "beta_y"]
    n = len(fields)
    E, nu = _material(elastic_modulus, poisson)
    h = _number(thickness_m, "thickness_m", positive=True)
    factor = _number(shear_factor, "shear_factor", positive=True)
    if factor > 1:
        raise AnalysisError("Use a shear factor in (0, 1]")
    nodes, edges = _grid(size_m, cells, 2)
    index = {key: n*i for i, key in enumerate(nodes)}
    nx, ny = cells
    dx, dy = size_m[0]/nx, size_m[1]/ny
    D = E/(1-nu**2)*np.array([[1., nu, 0.], [nu, 1., 0.], [0., 0., (1-nu)/2]])
    shear = factor*h*E/(2*(1+nu))
    stiffness = np.zeros((4*n, 4*n))
    gauss = 1/math.sqrt(3)
    for xi, eta in product((-gauss, gauss), repeat=2):
        b, m, s = _plate_kinematics(xi, eta, dx, dy, n)
        stiffness += (h**3/12*(b.T@D@b) + h*(m.T@D@m) + shear*(s.T@s))*dx*dy/4
    K = np.zeros((n*len(nodes), n*len(nodes)))
    f = np.zeros(len(K))
    elements = {}
    if isinstance(pressure_Pa, dict):
        if pressure_Pa.keys() != {f"q:{i}:{j}" for i in range(nx) for j in range(ny)}:
            raise AnalysisError("Pressure map must identify every panel exactly once")
    for i in range(nx):
        for j in range(ny):
            name = f"q:{i}:{j}"
            corners = [_node(coord) for coord in [(i,j), (i+1,j), (i+1,j+1), (i,j+1)]]
            dofs = _dofs(index, corners, n)
            K[np.ix_(dofs, dofs)] += stiffness
            p = pressure_Pa[name] if isinstance(pressure_Pa, dict) else pressure_Pa
            f[dofs[n-3::n]] += _number(p, name + " pressure")*dx*dy/4
            elements[name] = {"nodes": corners, "pressure_Pa": p}
    _ids(edge_actions, "edge_actions")
    for label, vector in sorted(edge_actions.items()):
        if label not in edges:
            raise AnalysisError("Unknown loaded edge")
        increment = dx if label.startswith("y") else dy
        load = np.array(_vector(vector, n, "edge action"))*increment/2
        for u, v in zip(edges[label], edges[label][1:]):
            for key in (u, v):
                idx = index[key]
                f[idx:idx+n] += load
    _nodal(nodes, index, f, nodal, n)
    flags = _support_flags(nodes, supports, fields, edges)
    displacement, out = _response(nodes, index, fields, K, f, flags)
    b, m, s = _plate_kinematics(0., 0., dx, dy, n)
    for cell in elements.values():
        values = displacement[_dofs(index, cell["nodes"], n)]
        curvature = b@values
        strain = m@values
        plus, minus = D@(strain+h/2*curvature), D@(strain-h/2*curvature)
        cell.update(
            strain_mid=strain.tolist(), curvature_per_m=curvature.tolist(),
            moments_Nm_per_m=(h**3/12*D@curvature).tolist(),
            membrane_N_per_m=(h*D@strain).tolist(), shear_N_per_m=(shear*s@values).tolist(),
            stress_plus_Pa=plus.tolist(), stress_minus_Pa=minus.tolist(),
            von_mises_plus_Pa=_plane_mises(plus), von_mises_minus_Pa=_plane_mises(minus),
        )
    out.update(
        kind=kind, elements=elements, edges=edges,
        scope="Isotropic rectangular Mindlin panels. Linear and coplanar. "
              "Cell-centre skin stresses only. No drilling rotation or local peak stress check.",
    )
    return out


@numerical
def box_mesh(size_m, cells):
    """Conforming six-tetrahedron subdivision of each axis-aligned cuboid."""
    nodes, boundaries = _grid(size_m, cells, 3)
    elements = {}
    for start in product(*(range(n) for n in cells)):
        for index, axes in enumerate(permutations(range(3))):
            point = list(start)
            order = [_node(start)]
            for axis in axes:
                point[axis] += 1
                order.append(_node(point))
            inversions = sum(a > b for a, b in combinations(axes, 2))
            if inversions % 2:
                order[1], order[2] = order[2], order[1]
            elements["t:" + ":".join(map(str, (*start, index)))] = order
    faces = _topology(nodes, elements)
    exterior = {}
    for boundary, labels in boundaries.items():
        labels = set(labels)
        exterior[boundary] = [list(tri) for tri in sorted(faces) if set(tri) <= labels]
    return {"nodes": nodes, "elements": elements, "boundaries": boundaries, "faces": exterior}


def _topology(nodes, elements):
    seen, faces, connected = set(), defaultdict(list), set()
    for name, corners in elements.items():
        if (not isinstance(corners, (list, tuple)) or len(corners) != 4
                or any(not isinstance(k, str) or k not in nodes for k in corners)
                or len(set(corners)) != 4):
            raise AnalysisError(f"{name} must identify four distinct nodes")
        identity = tuple(sorted(corners))
        if identity in seen:
            raise AnalysisError("Duplicate tetrahedron")
        seen.add(identity)
        connected.update(corners)
        for face in combinations(identity, 3):
            faces[face].append(next(k for k in corners if k not in face))
    if connected != nodes.keys():
        raise AnalysisError("The mesh contains unused nodes")
    for face, opposite in faces.items():
        if len(opposite) > 2:
            raise AnalysisError("More than two tetrahedra share a face")
        if len(opposite) == 2:
            a, b, c = (np.array(nodes[key]) for key in face)
            normal = np.cross(b-a, c-a)
            side = [float(normal @ (np.array(nodes[key])-a)) for key in opposite]
            if side[0]*side[1] >= 0:
                raise AnalysisError("Adjacent tetrahedra overlap or are degenerate")
    return {face for face in faces if len(faces[face]) == 1}


def _tetra_kinematics(points):
    J = points[1:] - points[0]
    determinant = float(np.linalg.det(J))
    longest = max(float(np.linalg.norm(x-y)) for x, y in combinations(points, 2))
    if longest < 1e-9 or determinant <= 1e-6*longest**3:
        raise AnalysisError("The mesh has an inverted or poorly shaped tetrahedron")
    grad = np.linalg.solve(J.T, np.eye(3))
    gx, gy, gz = np.vstack((-grad.sum(axis=0), grad)).T
    B = np.zeros((6, 12))
    B[0, ::3], B[1, 1::3], B[2, 2::3] = gx, gy, gz
    B[3, ::3], B[3, 1::3] = gy, gx
    B[4, 1::3], B[4, 2::3] = gz, gy
    B[5, 2::3], B[5, ::3] = gx, gz
    return B, determinant/6, determinant/longest**3


def _solid_mises(stress):
    x, y, z, xy, yz, zx = map(float, stress)
    return math.sqrt(((x-y)**2+(y-z)**2+(z-x)**2)/2+3*(xy**2+yz**2+zx**2))


@numerical
def solid_analysis(nodes, elements, elastic_modulus, poisson, supports, nodal, face_tractions):
    """Four-node linear tetrahedra. Engineering shear order xy, yz, zx."""
    E, nu = _material(elastic_modulus, poisson)
    _ids(nodes, "solid nodes")
    _ids(elements, "tetrahedra")
    if not 4 <= len(nodes) <= 256 or not 1 <= len(elements) <= 1536:
        raise AnalysisError("Use 4 to 256 nodes and 1 to 1536 tetrahedra")
    coords = {k: _vector(nodes[k], 3, "solid node") for k in sorted(nodes)}
    if len(set(coords.values())) != len(coords):
        raise AnalysisError("Duplicate solid coordinates")
    exterior = _topology(coords, elements)
    index = {key: 3*i for i, key in enumerate(coords)}
    shear = E/(2*(1+nu))
    lam = E*nu/((1+nu)*(1-2*nu))
    C = np.diag([2*shear]*3 + [shear]*3)
    C[:3, :3] += lam
    K = np.zeros((3*len(coords), 3*len(coords)))
    f = np.zeros(len(K))
    cache = {}
    for name in sorted(elements):
        corners = elements[name]
        dofs = _dofs(index, corners, 3)
        points = np.array([coords[k] for k in corners])
        B, volume, quality = _tetra_kinematics(points)
        K[np.ix_(dofs, dofs)] += B.T@C@B*volume
        cache[name] = dofs, B, volume, quality
    _nodal(coords, index, f, nodal, 3)
    if not isinstance(face_tractions, list) or len(face_tractions) > len(exterior):
        raise AnalysisError("Expected a list of exterior face tractions")
    loaded = set()
    for traction in face_tractions:
        if not isinstance(traction, dict) or set(traction) != {"nodes", "traction_Pa"}:
            raise AnalysisError("Face traction requires nodes and traction_Pa")
        face = traction["nodes"]
        if not isinstance(face, (list, tuple)) or any(not isinstance(k, str) for k in face):
            raise AnalysisError("Use three face node identifiers")
        tri = tuple(sorted(face))
        if tri not in exterior or tri in loaded:
            raise AnalysisError("Unknown, internal or duplicate traction face")
        loaded.add(tri)
        a, b, c = (np.array(coords[k]) for k in tri)
        area = np.linalg.norm(np.cross(b-a, c-a))/2
        value = area/3*np.array(_vector(traction["traction_Pa"], 3, "surface traction"))
        for key in tri:
            i = index[key]
            f[i:i+3] += value
    displacement, out = _response(coords, index, ("u", "v", "w"), K, f, supports)
    results = {}
    for name, (dofs, B, volume, quality) in cache.items():
        strain = B @ displacement[dofs]
        stress = C @ strain
        results[name] = {
            "nodes": list(elements[name]), "volume_m3": volume,
            "jacobian_ratio": quality, "strain": strain.tolist(),
            "stress_Pa": stress.tolist(), "von_mises_Pa": _solid_mises(stress),
        }
    out.update(
        elements=results, volume_m3=math.fsum(e["volume_m3"] for e in results.values()),
        exterior_faces=[list(face) for face in sorted(exterior)],
        scope="Linear isotropic tetrahedra. Constant element stress in xx yy zz xy yz zx order. "
              "No averaging, contact or local peak checks. Verify convergence in bending.",
    )
    return out


@numerical
def solid_box(size_m, cells, elastic_modulus, poisson, supports, nodal, tractions_Pa):
    mesh = box_mesh(size_m, cells)
    _ids(tractions_Pa, "tractions_Pa")
    if tractions_Pa.keys() - mesh["faces"].keys():
        raise AnalysisError("Unknown box traction face")
    actions = [{"nodes": tri, "traction_Pa": tractions_Pa[key]}
               for key in sorted(tractions_Pa) for tri in mesh["faces"][key]]
    flags = _support_flags(mesh["nodes"], supports, ["u", "v", "w"], mesh["boundaries"])
    return solid_analysis(mesh["nodes"], mesh["elements"], elastic_modulus, poisson,
                          flags, nodal, actions)
