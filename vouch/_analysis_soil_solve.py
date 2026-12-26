"""Condense the elastic solid once, then update only the contact coordinates."""
from __future__ import annotations

import math

from .analysis import AnalysisError,InstabilityError,np
from ._analysis_brick_mesh import element,resultant
from ._analysis_strip import _eliminate,_positive,_symmetric


class Interface:
    def __init__(self,soil,tolerance,iterations):
        self.soil=soil
        self.tol=tolerance
        self.iterations=iterations
        self.history=[]

    def solve(self,H,F):
        """Solve the reduced contact energy with positive tangent checks."""
        soil=self.soil
        scale=max(1.,float(np.linalg.norm(F)))
        u=_positive(H+soil.full,F)
        K=soil.stiffness(u)
        for step in range(self.iterations+1):
            jac=H+K
            residual=jac@u-F
            error=float(np.linalg.norm(residual)/scale)
            if error<=self.tol:
                final=_positive(_symmetric(jac),F)
                actual=soil.stiffness(final)
                if np.linalg.norm((H+actual)@final-F)<=self.tol*scale:
                    return K
            if step==self.iterations:
                break
            fallback=False
            try:
                du=_positive(_symmetric(jac),-residual)
                if du@residual>=0.:
                    raise InstabilityError("The active support tangent has no descent direction")
            except (np.linalg.LinAlgError,InstabilityError):
                du=_positive(H+soil.full,-residual)
                fallback=True
            derivative=float(du@residual)
            quadratic=float(du@jac@du)
            if derivative>=0.:
                raise AnalysisError("Check the descent direction at the contact interface")
            for cut in range(25):
                t=.5**cut
                v=u+t*du
                next_K=soil.stiffness(v)
                # Exact expansion on the previous branch plus the change
                # in spring work on regions that opened or closed.
                change=t*derivative+.5*(t*t*quadratic+v@(next_K-K)@v)
                next_error=float(np.linalg.norm((H+next_K)@v-F)/scale)
                if change<=1.e-4*t*derivative or next_error<min(.1*error,1.e-7):
                    u,K=v,next_K
                    break
            else:
                raise AnalysisError("The solid contact energy failed to decrease")
            self.history.append(dict(iteration=step+1,relative_residual=next_error,
                                     contact_area_m2=float(np.sum(K)/soil.normal),
                                     potential_change_J=float(change),halvings=cut,all_spring_fallback=fallback))
        raise AnalysisError("The elastic pad did not reach the requested contact residual")

    def __call__(self,reduced,load,scale):
        S=1./scale
        H=_symmetric((reduced*S[:,None])*S[None,:])
        F=load*S
        K=self.solve(H,F)
        self.last=K
        self.H,self.F=H,F
        return K*scale[:,None]*scale[None,:]


def _centre(g,external):
    totals,_=resultant(g.points,external)
    Q=-totals[2]
    if Q<=0.:
        raise AnalysisError("The foundation requires net compression. Review uplift and anchors")
    centre=np.array([totals[4],-totals[3]])/Q
    if np.any(centre<=0.) or np.any(centre>=g.size[:2]):
        raise AnalysisError("The required support resultant lies on or beyond an edge of the solid")
    return centre.tolist()


def blocks(soil,E,nu):
    """Strip assembly with only bottom vertical coordinates retained."""
    g=soil.g
    retained=3*soil.bottom+2
    selected=np.zeros(g.count*3,dtype=bool)
    selected[retained]=True
    groups=[np.flatnonzero((g.block==i)&~selected) for i in range(max(g.n)+1)]
    n=len(retained)
    if n*n+n*(len(selected)-n)>6000000:
        raise AnalysisError("Reduce the retained pad surface or the solid mesh size")
    local=np.zeros(len(selected),dtype=int)
    for group in [*groups,retained]:
        local[group]=np.arange(len(group))
    diag=[np.zeros((len(a),len(a))) for a in groups]
    edges=[np.zeros((len(a),len(b))) for a,b in zip(groups,[*groups[1:],[]])]
    border=[np.zeros((len(a),n)) for a in groups]
    surface=np.zeros((n,n))
    bottom=np.array([i for i in range(27) if i%3==0])
    mass_by_cell=dict(zip(soil.rows,soil.mass))
    for e,(h,ids,ijk) in enumerate(zip(g.sizes,g.dofs,g.ijk)):
        K=element(tuple(h),E,nu)[0]
        if e in mass_by_cell:
            K=K.copy()
            for direction,modulus in enumerate(soil.horizontal):
                positions=bottom*3+direction
                K[np.ix_(positions,positions)]+=mass_by_cell[e]*modulus
        col=ijk[g.axis]
        a=np.flatnonzero(~selected[ids]&(g.block[ids]==col))
        b=np.flatnonzero(~selected[ids]&(g.block[ids]==col+1))
        c=np.flatnonzero(selected[ids])
        i,j,k=local[ids[a]],local[ids[b]],local[ids[c]]
        diag[col][np.ix_(i,i)]+=K[np.ix_(a,a)]
        diag[col+1][np.ix_(j,j)]+=K[np.ix_(b,b)]
        edges[col][np.ix_(i,j)]+=K[np.ix_(a,b)]
        if len(c):
            border[col][np.ix_(i,k)]+=K[np.ix_(a,c)]
            border[col+1][np.ix_(j,k)]+=K[np.ix_(b,c)]
            surface[np.ix_(k,k)]+=K[np.ix_(c,c)]
    return groups,retained,diag,edges,border,surface


def solve(soil,E,nu,external,tol,iterations):
    """Retain bottom z coordinates, with all horizontal springs bilateral."""
    g=soil.g
    centre=_centre(g,external)
    groups,retained,diag,edges,border,surface=blocks(soil,E,nu)
    rhs=[external.ravel()[p] for p in [*groups,retained]]
    contact=Interface(soil,tol,iterations)
    try:
        values,solver=_eliminate(diag,edges,border,surface,rhs,interface=contact)
    except (np.linalg.LinAlgError,InstabilityError) as exc:
        raise InstabilityError("The elastic pad or contact is unstable or too poorly conditioned") from exc
    motion=np.empty(3*g.count)
    for group,answer in zip([*groups,retained],values):
        motion[group]=answer
    w=motion[retained]
    K=soil.stiffness(w)
    residual=float(np.linalg.norm((contact.H+K)@w-contact.F)/max(1.,np.linalg.norm(contact.F)))
    if residual>tol:
        raise AnalysisError("The recovered solid movement does not meet the contact residual")
    solver.update(method="Elastic solid strips with retained unilateral contact coordinates",
                  axis="xyz"[g.axis],relative_contact_residual=residual)
    relative=motion.reshape(-1,3)
    ground=np.zeros_like(relative)
    ground[soil.bottom,2]=-(K@w)
    for i,k in enumerate(soil.horizontal):
        ground[soil.bottom,i]=-k*(soil.horizontal_mass@relative[soil.bottom,i])
    return relative,ground,dict(solver=solver,contact_history=contact.history,
                                required_pressure_centre_m=centre),K
