"""Load-controlled planar corotational frames with exact chord kinematics."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _number, _solve, np
from ._analysis_loads import _keys, _label
from ._analysis_modes import _mesh, numerical
from ._analysis_transient import _named


@dataclass
class _State:
    x: object
    y: object
    length: object
    angle: object
    local: object
    resultants: object
    energy: float
    internal: object
    tangent: object


class _Elements:
    """Vectorised assembly, including separate rotation coordinates at hinges."""

    def __init__(self, system):
        elements = list(system.elements.values())
        self.dofs = np.array([e.dofs for e in elements])
        self.shape = system.K.shape
        self.L = np.array([e.length for e in elements])
        self.c, self.s = np.array([e.direction for e in elements]).T
        self.EA = np.array([e.modulus*e.area for e in elements])
        self.B = np.array([e.modulus*(e.inertia or 0.)/e.length for e in elements])
        self.stiffness = np.zeros((len(elements), 3, 3))
        self.stiffness[:, 0, 0] = self.EA/self.L
        self.stiffness[:, 1, 1] = self.stiffness[:, 2, 2] = 4*self.B
        self.stiffness[:, 1, 2] = self.stiffness[:, 2, 1] = 2*self.B

    def state(self, displacement):
        dof = displacement[self.dofs]
        dx, dy = dof[:, 3]-dof[:, 0], dof[:, 4]-dof[:, 1]
        x, y = self.c*self.L+dx, self.s*self.L+dy
        length = np.hypot(x, y)
        if np.any(length < 1e-9):
            raise AnalysisError("A deformed chord collapsed to zero length")
        # Rationalised chord elongation avoids subtracting nearly equal lengths.
        projection = self.c*dx+self.s*dy
        stretch = (2*self.L*projection+dx*dx+dy*dy)/(self.L+length)
        angle = np.arctan2(self.c*dy-self.s*dx, self.L+projection)
        local = np.column_stack((stretch, dof[:, 2]-angle, dof[:, 5]-angle))
        forces = np.einsum("ijk,ik->ij", self.stiffness, local)
        energy = float(np.sum(local*forces))/2

        c, s = x/length, y/length
        zero = np.zeros_like(c)
        axial = np.column_stack((-c, -s, zero, c, s, zero))
        normal = np.column_stack((s, -c, zero, -s, c, zero))
        transform = np.zeros((len(c), 3, 6))
        transform[:, 0] = axial
        transform[:, 1] = transform[:, 2] = -normal/length[:, None]
        transform[:, 1, 2] += 1.
        transform[:, 2, 5] += 1.
        internal = np.zeros(self.shape[0])
        np.add.at(internal, self.dofs, np.einsum("ijk,ij->ik", transform, forces))

        # Hessian of axial length and chord rotation in the current geometry.
        tangent = transform.transpose((0, 2, 1)) @ self.stiffness @ transform
        nn = normal[:, :, None]*normal[:, None, :]
        an = axial[:, :, None]*normal[:, None, :]
        tangent += (forces[:, 0]/length)[:, None, None]*nn
        rotation = (forces[:, 1]+forces[:, 2])/length**2
        tangent += rotation[:, None, None]*(an+an.transpose((0, 2, 1)))
        matrix = np.zeros(self.shape)
        np.add.at(matrix, (self.dofs[:, :, None], self.dofs[:, None, :]), tangent)
        return _State(x, y, length, angle, local, forces, energy, internal, matrix)

    def positive_update(self, start, delta):
        """Bound the projected tangent along a straight Newton update.

        For chord r+t*d the scalar c=cross(r,d) stays constant. Its angle
        derivative is c/l^2. The second derivative is -2c(r+t*d).d/l^4.
        Bound the axial and bending energy curvatures on the full interval.
        This conservative test cannot establish stability in all directions.
        """
        dof = delta[self.dofs]
        dx, dy = dof[:, 3]-dof[:, 0], dof[:, 4]-dof[:, 1]
        dsq = dx*dx+dy*dy
        first = start.x*dx+start.y*dy
        last = first+dsq
        cross = start.x*dy-start.y*dx
        t = np.clip(-first/np.where(dsq > 0, dsq, 1.), 0., 1.)
        low = np.hypot(start.x+t*dx, start.y+t*dy)
        end = np.hypot(start.x+dx, start.y+dy)
        high = np.maximum(start.length, end)
        if np.any(low < 1e-9):
            return False
        # Keep atan2 on the original branch and bound each trial turn.
        angle_change = np.arctan2(cross, start.length**2+first)
        if (np.any(np.abs(angle_change) > .2) or
                np.any(np.abs(start.angle+angle_change) >= math.pi-1e-6)):
            return False
        lower = self.EA*(dsq/self.L-cross**2/low**3)
        # The bending quadratic is B(3*(beta1+beta2)^2+(beta1-beta2)^2).
        # Its derivative along the trial path needs both angle derivatives.
        a = dof[:, 2]+dof[:, 5]
        x, y = a-2*cross/low**2, a-2*cross/high**2
        lower += self.B*(3*np.where(x*y <= 0., 0., np.minimum(x*x, y*y))
                         +(dof[:, 2]-dof[:, 5])**2)
        b = start.local[:, 1]+start.local[:, 2]
        lo = b+np.minimum(0., np.minimum(x, y))
        hi = b+np.maximum(0., np.maximum(x, y))
        terms = np.array([lo*first, lo*last, hi*first, hi*last])
        product = np.min(12*self.B*cross*terms, axis=0)
        lower += product/np.where(product < 0., low, high)**4
        return math.fsum(lower) > 0


def _reference(nodes, members, supports, loads, divisions, line_load_mode):
    system, segments = _mesh(nodes, members, supports, loads, divisions)
    distributed = any("uniform" in member for member in members.values())
    if distributed and line_load_mode != "lumped_per_reference_length":
        raise AnalysisError("Declare lumped_per_reference_length for fixed-direction uniform loads")
    if not distributed and line_load_mode is not None:
        raise AnalysisError("Specify a line load mode only when a member has a uniform load")
    if not any(e.kind == "frame" for e in system.elements.values()):
        raise AnalysisError("For a pure axial model choose nonlinear_truss")
    if distributed:
        # Replace all consistent loads with explicit fixed-direction nodal
        # shares. Do not retain any equivalent end couples from assembly.
        system.f.fill(0.)
        for name, vector in loads.items():
            i = system.indices[name]
            system.f[i:i+3] = vector
        for key, source in sorted(members.items()):
            if "uniform" not in source:
                continue
            for name in segments[key]:
                e = system.elements[name]
                for uid in (e.start, e.end):
                    i = system.indices[uid]
                    system.f[i:i+2] += np.array(source["uniform"])*e.length/2
    return system, segments


def _member_record(system, state):
    members = {}
    for k, (name, element) in enumerate(system.elements.items()):
        force, ma, mb = map(float, state.resultants[k])
        length = float(state.length[k])
        row = dict(length_m=length, axial_N=force, axial_Pa=force/element.area,
                   axial_strain=float(state.local[k, 0]/element.length),
                   chord_rotation_rad=float(state.angle[k]))
        if element.kind == "frame":
            row.update(local_end_rotation_rad=state.local[k, 1:].tolist(),
                       section_moments_Nm=[-ma, mb], shear_N=(ma+mb)/length)
            if element.fibre is not None:
                for side, sign in (("plus", -1), ("minus", 1)):
                    row["stress_"+side+"_Pa"] = [force/element.area+sign*m*element.fibre/element.inertia
                                                  for m in (-ma, mb)]
        members[name] = row
    return members


def _balance(system, u, total, reactions):
    x0, y0 = next(iter(system.nodes.values()))
    x_terms, y_terms, moments = [], [], []
    for name, (x, y) in system.nodes.items():
        i = system.indices[name]
        for fx, fy, moment in (total[i:i+3], reactions.get(name, (0., 0., 0.))):
            x_terms.append(fx)
            y_terms.append(fy)
            moments.extend((moment, (x-x0+u[i])*fy, -(y-y0+u[i+1])*fx))
    return [math.fsum(v) for v in (x_terms, y_terms, moments)]


def _iterate(elements, u, free, external, load_scale, tolerance, max_iterations, step):
    ix = np.ix_(free, free)
    state = elements.state(u)
    for it in range(max_iterations+1):
        residual = external-state.internal
        error = float(np.linalg.norm(residual[free]/load_scale))
        direction, condition = _solve(state.tangent[ix], residual[free])
        if error <= tolerance:
            return u, state, residual, error, condition, it
        if it == max_iterations:
            raise AnalysisError(f"The frame did not converge at increment {step}")
        potential = state.energy-float(external @ u)
        decrease = float(direction @ residual[free])
        delta = np.zeros_like(u)
        delta[free] = direction
        noise = 2e-14*max(1., abs(potential), state.energy)
        for cut in range(17):
            fraction = .5**cut
            inc = fraction*delta
            if not elements.positive_update(state, inc):
                continue
            trial = u+inc
            candidate = elements.state(trial)
            value = candidate.energy-float(external @ trial)
            if value > potential-1e-4*fraction*decrease+noise:
                continue
            try:
                np.linalg.cholesky(candidate.tangent[ix])
            except np.linalg.LinAlgError:
                continue
            state, u = candidate, trial
            break
        else:
            raise AnalysisError(f"No stable energy decrease at increment {step}")
    raise AnalysisError("No converged frame state")


def _sequence(system, segments, increments, tolerance, max_iterations):
    free = system.free
    if not len(free):
        raise AnalysisError("There are no free frame coordinates")
    if len(system.elements)*increments > 12000 or len(free)**3*increments*max_iterations > 1.6e10:
        raise AnalysisError("Reduce the mesh, increments or iteration limit")
    elements = _Elements(system)
    rotations = np.array([i % 3 == 2 or i >= 3*len(system.nodes) for i in free])
    span = max(max(axis)-min(axis) for axis in zip(*system.nodes.values()))
    u = np.zeros_like(system.f)
    steps = []
    for step in range(1, increments+1):
        fraction = step/increments
        external = fraction*system.f
        demand = external[free]
        force = max(1., math.hypot(*demand[~rotations]), math.hypot(*demand[rotations])/span)
        scale = np.where(rotations, force*span, force)
        u, state, residual, error, condition, count = _iterate(
            elements, u, free, external, scale, tolerance, max_iterations, step)
        reactions = {name: (-residual[i:i+3]*system.fixed[i:i+3]).tolist()
                     for name, i in system.indices.items() if any(system.fixed[i:i+3])}
        equilibrium = _balance(system, u, external, reactions)
        if max(abs(equilibrium[0]), abs(equilibrium[1]), abs(equilibrium[2])/span) > (
                5*math.sqrt(len(free))*force*tolerance):
            raise AnalysisError("Frame equilibrium about the current positions failed")
        steps.append(dict(
            fraction=fraction, iterations=count, relative_residual=error, scaled_condition_number=condition,
            displacements=_named(system, u), reactions=reactions, strain_energy_J=state.energy,
            equilibrium=dict(zip(("sum_fx_N", "sum_fy_N", "sum_m_Nm"), equilibrium, strict=True)),
            members=_member_record(system, state),
            max_abs_axial_strain=float(np.max(np.abs(state.local[:, 0]/elements.L))),
            max_abs_local_rotation_rad=float(np.max(np.abs(state.local[elements.B > 0, 1:]))),
        ))
    return dict(steps=steps, segments=segments, nodes=system.nodes,
                element_nodes={k: [e.start, e.end] for k, e in system.elements.items()},
                reference_actions={key: system.f[i:i+3].tolist() for key, i in system.indices.items()})


def _refine(spec, nodes, divisions):
    _keys(spec, ("coarser_divisions", "node", "component", "absolute_tolerance", "relative_tolerance"))
    levels = spec["coarser_divisions"]
    if (not isinstance(levels, list) or not 2 <= len(levels) <= 5 or
            any(type(i) is not int or not 1 <= i < divisions for i in levels) or
            levels != sorted(set(levels))):
        raise AnalysisError("Choose two to five increasing counts below the final frame divisions")
    if _label(spec["node"], "probe node") not in nodes:
        raise AnalysisError("Choose an original node for the frame probe")
    if spec["component"] not in ("x", "y", "rz"):
        raise AnalysisError("Choose an x, y or rz displacement probe")
    _number(spec["absolute_tolerance"], "absolute_tolerance", positive=True)
    relative = _number(spec["relative_tolerance"], "relative_tolerance", positive=True)
    if relative >= 1:
        raise AnalysisError("Use a relative tolerance below one")
    return levels+[divisions]


@numerical
def nonlinear_frame(nodes, members, supports, loads, divisions, increments,
                    tolerance=1e-7, max_iterations=40, line_load_mode=None, refinement=None):
    """Stable increments on elastic plane frames. Large rotations, small local deformation.

    The optional refinement probe compares final-step nodal values at the same
    physical point. A local numerical comparison cannot establish design adequacy.
    """
    if type(divisions) is not int or not 1 <= divisions <= 128:
        raise AnalysisError("Use 1 to 128 frame subdivisions")
    if type(increments) is not int or not 1 <= increments <= 128:
        raise AnalysisError("Choose 1 to 128 proportional load increments")
    if type(max_iterations) is not int or not 1 <= max_iterations <= 120:
        raise AnalysisError("Choose 1 to 120 iterations per load increment")
    tolerance = _number(tolerance, "relative residual tolerance", positive=True)
    if not 1e-11 <= tolerance <= 1e-4:
        raise AnalysisError("Use a residual tolerance from 1e-11 to 1e-4")
    if not isinstance(nodes, dict):
        raise AnalysisError("Choose a named node map")
    levels = [divisions] if refinement is None else _refine(refinement, nodes, divisions)
    series = []
    for count in levels:
        system, segments = _reference(nodes, members, supports, loads, count, line_load_mode)
        result = _sequence(system, segments, increments, tolerance, max_iterations)
        if refinement is not None:
            i = ("x", "y", "rz").index(refinement["component"])
            value = result["steps"][-1]["displacements"][refinement["node"]][i]
            if value is None:
                raise AnalysisError("This node has no active rotation for the refinement probe")
            change = abs(value-series[-1]["value"]) if series else None
            limit = refinement["absolute_tolerance"]+abs(value)*refinement["relative_tolerance"]
            series.append(dict(divisions=count, value=value, absolute_change=change,
                               limit=limit, within_limit=change <= limit if series else None))
    checks = None
    if refinement is not None:
        checks = dict(probe=dict(refinement), series=series,
                      unit="rad" if refinement["component"] == "rz" else "m",
                      two_successive_changes_within_tolerance=all(r["within_limit"] for r in series[-2:]))
    return dict(
        **result, refinement=checks, solver="NumPy "+np.__version__+" / LAPACK",
        review_required=True, issue_allowed=False,
        scope="Corotational plane beams and optional axial bars. Linear elastic material and small "
              "local deformation. Fixed-direction nodal loads and any stated lumped line loads act "
              "at the displaced points. Stable load-controlled increments only. Check subdivision, "
              "increment and imperfection sensitivity. No plasticity or post-buckling solution.",
    )
