"""Unprestressed modes with consistent mass, eccentric equipment and six rigid motions."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import _eigenpairs, numerical
from ._analysis_spatial_system import interpolation, static_source, system_mesh
from ._analysis_weight import _groups


def _offset(r):
    """Map a rotation to its cross product with the offset vector."""
    x,y,z = r
    return np.array([[0.,z,-y],[-z,0.,x],[y,-x,0.]])


def _points(points,source,system):
    _ids(points,"equipment masses")
    if len(points)>512:
        raise AnalysisError("Specify at most 512 equipment masses")
    system.added = {}
    for name,row in sorted(points.items()):
        _keys(row,("source","node","mass_kg","offset_m","inertia_kg_m2"))
        _label(row["source"],"point mass source")
        node = _label(row["node"],"equipment node")
        if node not in source["nodes"]:
            raise AnalysisError("Attach equipment only at an original physical node")
        i = system.indices[node]
        m = _number(row["mass_kg"],"equipment mass",positive=True)
        offset = np.array(_vector(row["offset_m"],3,"mass offset"))
        given = row["inertia_kg_m2"]
        if not isinstance(given,(tuple,list)) or len(given)!=3:
            raise AnalysisError("Supply a three by three central inertia tensor in global axes")
        tensor = np.array([_vector(v,3,"central inertia row") for v in given])
        if not np.array_equal(tensor,tensor.T):
            raise AnalysisError("Equipment inertia must be symmetric in global axes")
        principal = np.linalg.eigvalsh(tensor)
        tol = 1e-12*max(abs(principal))
        if principal[0]<-tol or principal[2]>principal[0]+principal[1]+tol:
            raise AnalysisError("Equipment inertia requires nonnegative principal values and the triangle inequality")
        if not system.active[i+3] and (np.any(offset) or np.any(tensor)):
            raise AnalysisError("Equipment eccentricity and rotary inertia require active node rotations")
        H = np.eye(6)
        H[:3,3:] = _offset(offset)
        local = np.eye(6)*m
        local[3:,3:] = tensor
        block = H.T @ local @ H
        system.added[name] = node,block
        system.M[i:i+6,i:i+6] += block
        yield name,dict(node=node,mass_kg=m,source=row["source"],offset_m=offset.tolist(),
                        inertia_kg_m2=tensor.tolist(),centroid_m=(system.nodes[node]+offset).tolist())


def _distributed(system,source,profile,groups,rotary):
    prescribed = _groups(groups,source["members"],profile)
    if rotary not in ("section","torsion_only"):
        raise AnalysisError("Choose section or torsion_only as the distributed rotary inertia model")
    results = {}
    for name,member in sorted(source["members"].items()):
        group,rate,reference = prescribed[name]
        a,b = (system.nodes[member[key]] for key in ("start","end"))
        length = math.dist(a,b)
        inertia = None
        if member["kind"]=="frame":
            density = rate/member["section_area"]
            iy,iz = [density*member[key] for key in ("inertia_y","inertia_z")]
            inertia = [iy+iz,iy,iz] if rotary=="section" else [iy+iz,0.,0.]
        results[name] = dict(group=group,source=reference,length_m=length,mass_kg_m=rate,
                             mass_kg=rate*length,centroid_m=((a+b)/2.).tolist(),
                             rotary_local_kg_m=inertia)
    # The displacement products have degree at most six. Four Gauss points are exact.
    points,weights = np.polynomial.legendre.leggauss(4)
    for e in system.elements.values():
        item = results[e.parent]
        rate,beam = item["mass_kg_m"],e.beam
        M = np.zeros((12,12))
        if beam.bar:
            i = [0,1,2,6,7,8]
            M[np.ix_(i,i)] = rate*beam.length/6*np.kron([[2.,1.],[1.,2.]],np.eye(3))
        else:
            density = np.diag([rate]*3+item["rotary_local_kg_m"])
            shear = [beam.shear[k] for k in ("phi_y","phi_z")] if beam.shear else None
            for x,w in zip(points,weights):
                H = interpolation(beam.length,(1.+x)/2.,shear)
                M += (w*beam.length/2.)*(H.T @ density @ H)
            M = e.transform.T @ M @ e.transform
        system.M[np.ix_(e.dofs,e.dofs)] += M
        e.inertia = M
    return results


def _rigid(system,centre,total):
    """Project full-body accelerations before removing the constrained coordinates."""
    R = np.zeros((len(system.K),6))
    for node,i in system.indices.items():
        R[i:i+3,:3] = np.eye(3)
        R[i:i+3,3:] = _offset(system.nodes[node]-centre)
        if system.active[i+3]:
            R[i+3:i+6,3:] = np.eye(3)
    for i in system.releases.values():
        R[i:i+3,3:] = np.eye(3)
    system.rigid = R
    P = system.M @ R
    gross = R.T @ P
    if (abs(gross[:3,:3]-total*np.eye(3)).max()>1e-8*total or
            abs(gross[:3,3:]).max()>1e-8*math.sqrt(total*max(gross.diagonal()[3:]))):
        raise AnalysisError("The rigid motion check disagrees with the mass or first moment")
    free = system.free
    metric = system.M[np.ix_(free,free)]
    if any(metric.diagonal()<=0.):
        raise AnalysisError("A free spatial coordinate has no positive inertia")
    scale = 1./np.sqrt(metric.diagonal())
    scaled = scale[:,None]*metric*scale[None,:]
    np.linalg.cholesky(scaled)
    condition = float(np.linalg.cond(scaled))
    if not math.isfinite(condition) or condition>1e12:
        raise AnalysisError("The spatial mass matrix is ill-conditioned")
    rhs = scale[:,None]*P[free]
    accessible = rhs.T @ np.linalg.solve(scaled,rhs)
    gross,accessible = (gross+gross.T)/2,(accessible+accessible.T)/2
    if any(accessible.diagonal()>gross.diagonal()*(1.+1e-8)):
        raise AnalysisError("The projected mass exceeds the complete mass")
    return dict(whole_body=gross.tolist(),accessible=accessible.tolist(),
                support_constrained=(gross-accessible).tolist(),scaled_mass_condition=condition,
                coordinates=["X","Y","Z","RX","RY","RZ"],
                units="Translations in kg, cross terms in kg m and rotations about the centre of mass in kg m2.")


def _basis(study,mass,divisions):
    _keys(mass,("source","groups","points","rotary","state"))
    _label(mass["source"],"inertial model source")
    if mass["state"]!="unprestressed":
        raise AnalysisError("Confirm unprestressed vibration with no initial load effects")
    source,profile,warnings = static_source(study)
    system = system_mesh(source,divisions)
    system.M = np.zeros_like(system.K)
    members = _distributed(system,source,profile,mass["groups"],mass["rotary"])
    points = dict(_points(mass["points"],source,system))
    rows = [*members.values(),*points.values()]
    total = math.fsum(r["mass_kg"] for r in rows)
    centre = [math.fsum(r["mass_kg"]*r["centroid_m"][i] for r in rows)/total for i in range(3)]
    rigid = _rigid(system,np.array(centre),total)
    digest = fingerprint(dict(schema="spatial-vibration-v1",study=study,mass=mass,divisions=divisions))
    info = dict(source=mass["source"],study_sha256=fingerprint(study),basis_sha256=digest,
                operation=study["operation"],revision=study["revision"],members=members,points=points,
                state=mass["state"],rotary=mass["rotary"],centroid_m=centre,total_mass_kg=total,rigid_mass=rigid,
                divisions=divisions,free_coordinates=len(system.free),release_coordinates=3*len(system.releases),
                warnings=warnings,review_required=True,issue_allowed=False)
    return info,system


@numerical
def spatial_modal_basis(study,mass,divisions):
    """Pin a spatial mass inventory and six rigid acceleration vectors to one study."""
    return _basis(study,mass,divisions)[0]


def _energy(system,full,omega2):
    """Recover unit mass and squared frequency from individual elements and supports."""
    elastic,kinetic = ({uid:0. for uid in system.segments} for _ in range(2))
    springs,points = {},{}
    for item in system.elements.values():
        vector = full[item.dofs]
        elastic[item.parent] += float(vector @ item.elastic @ vector)/omega2
        kinetic[item.parent] += float(vector @ item.inertia @ vector)
    for name,(node,block) in system.added.items():
        i = system.indices[node]
        vector = full[i:i+6]
        points[name] = float(vector @ block @ vector)
    for node,spring in system.springs.items():
        i = system.indices[node]
        vector = full[i:i+6]
        springs[node] = float(vector @ spring @ vector)/omega2
    row = dict(member_modal_mass=kinetic,point_modal_mass=points,member_strain_fraction=elastic,
               spring_strain_fraction=springs)
    if (abs(math.fsum(kinetic.values())+math.fsum(points.values())-1.)>1e-7 or
            abs(math.fsum(elastic.values())+math.fsum(springs.values())-1.)>1e-6 or
            any(v < -1e-7 for items in row.values() for v in items.values())):
        raise AnalysisError("The element energy check failed for a spatial mode")
    return row


def _fraction(values,accessible,total):
    # For an immobile direction retain a null fraction even if roundoff gives tiny inertia.
    return [float(max(0.,m)/a) if a>1e-14*g and a>0. else None
            for m,a,g in zip(values,np.diag(accessible),np.diag(total))]


def _solve_modes(info,system,modes):
    free = system.free
    ix = np.ix_(free,free)
    pairs,resolved = _eigenpairs(system.K[ix],system.M[ix],modes,modal=True,preserve_clusters=True,max_count=384)
    P = system.M @ system.rigid
    gross = np.array(info["rigid_mass"]["whole_body"])
    accessible = np.array(info["rigid_mass"]["accessible"])
    found = np.zeros((6,6))
    results,vectors,clusters = [],[],[]
    for rank,(omega2,phi,residual) in enumerate(pairs,1):
        full = np.zeros(len(system.K))
        full[free] = phi
        factors = full @ P
        effective = np.outer(factors,factors)
        found += effective
        vectors.append(full)
        frequency = math.sqrt(omega2)/(2*math.pi)
        if not results or not math.isclose(omega2,results[-1]["omega_squared"],rel_tol=1e-8):
            clusters.append(dict(ranks=[],effective_matrix=np.zeros((6,6))))
        clusters[-1]["ranks"].append(rank)
        clusters[-1]["effective_matrix"] += effective
        results.append(dict(rank=rank,frequency_Hz=frequency,period_s=1./frequency,omega_squared=omega2,
                            cluster=len(clusters),relative_residual=residual,
                            participation=factors.tolist(),effective_mass=np.diag(effective).tolist(),
                            accessible_fraction=_fraction(np.diag(effective),accessible,gross),
                            cumulative_fraction=_fraction(np.diag(found),accessible,gross),
                            energy=_energy(system,full,omega2),**system.shape(full)))
    for group in clusters:
        group["accessible_fraction"] = _fraction(np.diag(group["effective_matrix"]),accessible,gross)
        group["effective_matrix"] = group["effective_matrix"].tolist()
    shapes = np.array(vectors).T
    orthogonal = float(np.max(abs(shapes.T @ system.M @ shapes - np.eye(len(vectors)))))
    fractions = _fraction(np.diag(found),accessible,gross)
    if orthogonal > 1e-6 or any(x is not None and x>1.+1e-6 for x in fractions):
        raise AnalysisError("Spatial modes fail the mass orthogonality or participation check")
    output = dict(basis=info,**system.layout(),modes=results,clusters=clusters,requested_modes=modes,
                  resolved_positive_modes=resolved,mass_orthogonality_residual=orthogonal,
                  included_mass=found.tolist(),remaining_accessible_mass=(accessible-found).tolist(),
                  accessible_fraction=fractions,solver="NumPy "+np.__version__+" / LAPACK",
                  warnings=info["warnings"],review_required=True,issue_allowed=False,
                  scope="Undamped, unstressed, consistent spatial mass. Rigid equipment attachments. "
                        "Mode shapes have unit modal mass and arbitrary sign. Use group participation "
                        "for repeated frequencies. Check omitted masses, mesh resolution and support "
                        "conditions. No prestress, warping, ground motion or acceptance.")
    return output,vectors


@numerical
def spatial_modal(study,mass,divisions,basis_sha256,modes):
    """Undamped free vibration of a three dimensional frame and axial links."""
    info,system = _basis(study,mass,divisions)
    if basis_sha256!=info["basis_sha256"]:
        raise AnalysisError("Stale vibration basis. Review the mass, frame and mesh")
    return _solve_modes(info,system,modes)[0]
