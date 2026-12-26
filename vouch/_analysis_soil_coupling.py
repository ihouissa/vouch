"""Two-way linear frame and deformable footing contact by static condensation.

Every column load pattern doubles as a motion measurement. This enforces
virtual work between a frame point and a finite patch of three-dimensional
solid. Only vertical movement on the ground and column forces remain in
the final nonlinear calculation. Each pad has independent ground springs.
"""
from __future__ import annotations

import math

from .analysis import AnalysisError,InstabilityError,np
from ._analysis_brick import _settings
from ._analysis_brick_loads import actions,_traction
from ._analysis_brick_mesh import Grid
from ._analysis_pad_solid import _rotate,column_traction
from ._analysis_soil_solve import blocks
from ._analysis_soil_surface import Soil
from ._analysis_spatial import _assembly
from ._analysis_strip import _eliminate,_positive,_symmetric


def _feedback(S,D):
    """Return (I + S D)^(-1) S without inverting semidefinite frame stiffness S."""
    T=np.linalg.cholesky(_symmetric(D))
    ST=S@T
    return _symmetric(S-ST@_positive(_symmetric(np.eye(len(S))+T.T@ST),ST.T))


def _diagonal(matrices):
    count=sum(map(len,matrices))
    result=np.zeros((count,count))
    start=0
    for A in matrices:
        end=start+len(A)
        result[start:end,start:end]=A
        start=end
    return result


def _frame(model,keys):
    nodes,members,supports=(model[k] for k in ("nodes","members","supports"))
    _,ids,_,_,K,_,_,_,free=_assembly(nodes,members,supports,{},2,None)
    idx=np.concatenate([ids[key]+np.flatnonzero(supports[key]) for key in keys])
    A=K[np.ix_(free,free)]
    B=K[np.ix_(free,idx)]
    C=K[np.ix_(idx,idx)]
    if not len(A):
        return _symmetric(C)
    scale=A.diagonal()**-.5
    R=B*scale[:,None]
    return _symmetric(C-R.T@_positive(_symmetric(A*scale[:,None]*scale[None,:]),R))


def transfer(pad,action):
    """Affine local patch under a signed six-component model force and couple."""
    Q=np.array(pad["physical"]["axes"])
    location=np.array(pad["column_centre_m"][:2])
    return column_traction(pad["source"],location,*pad["column_patch_m"],_rotate(Q,action))


class Component:
    """A brick array under centred loads and six independent unit column actions."""
    def __init__(self,key,pad,start):
        self.key=key
        self.pad=pad
        self.active=np.flatnonzero(pad["coupled"])
        self.part=slice(start,start+len(self.active))
        spec=pad["input"]
        E,nu=_settings(spec["material"],spec["motion_limits"],spec["bound_subdivisions"])
        g=Grid(spec["axes_m"])
        soil=self.soil=Soil(g,spec["ground"])
        self.offset=np.array(soil.spec["ground_motion_m"])
        additional,_=actions(g,spec["body_N_m3"],spec["tractions"])
        self.L=np.column_stack([_traction(g,transfer(pad,e)[0])[0].ravel() for e in np.eye(6)])
        # A rigid translation/rotation of the solid must give the same six
        # point motions at the true column centre. This also checks all moments.
        Q=np.array(pad["physical"]["axes"])
        radius=(g.points-pad["column_centre_m"])@Q
        rigid=np.empty((g.count,3,6))
        rigid[:,:,:3]=Q
        for j,direction in enumerate(np.eye(3)):
            rigid[:,:,3+j]=np.cross(direction,radius)@Q.T
        err=float(np.max(abs(self.L.T@rigid.reshape(-1,6)-np.eye(6))))
        if err>1.e-9:
            raise AnalysisError("Column load and motion transformation failed at "+key)
        self.rigid_error=err
        loads=np.column_stack((additional.ravel(),self.L))
        groups,retained,diag,edges,border,base=blocks(soil,E,nu)
        rhs=[loads[ids] for ids in [*groups,retained]]
        H,P,C=_eliminate(diag,edges,border,base,rhs,project=True)
        self.H,self.F,self.all_B=H,P[:,0],P[:,1:]
        self.B=P[:,1+self.active]
        self.all_D=C[1:,1:][:,self.active]
        self.D=self.all_D[self.active]
        self.all_e=C[1:,0]+self.L.T@np.tile(self.offset,g.count)
        self.e=self.all_e[self.active]

    def point(self,z,reaction):
        return self.all_e+self.all_B.T@z-self.all_D@reaction

    def vector(self,values):
        v=np.zeros(6)
        v[self.active]=values
        return v

    def matrix(self,H,F):
        if not np.all(np.diag(H)>0.):
            raise InstabilityError("Check the contact tangent at "+self.key)
        scale=H.diagonal()**-.5
        A=_symmetric(H*scale[:,None]*scale[None,:])
        rhs=np.column_stack((F,self.B))
        pair=scale[:,None]*_positive(A,rhs*scale[:,None])
        return pair[:,0],pair[:,1:]


class Assembly:
    """Sparse block diagonal contact law plus a small frame correction."""
    def __init__(self,model,pads,reactions):
        self.parts=[]
        offset=0
        for key,pad in pads.items():
            p=Component(key,pad,offset)
            self.parts.append(p)
            offset=p.part.stop
        self.S=_frame(model,pads)
        self.r0=np.concatenate([np.array(reactions[p.key])[p.active] for p in self.parts])
        self.D=_diagonal([p.D for p in self.parts])
        self.M=_feedback(self.S,self.D)
        e=np.concatenate([p.e for p in self.parts])
        self.q=self.r0+self.M@(e-self.D@self.r0)
        self.full=[p.soil.full for p in self.parts]

    def column(self,z):
        return np.concatenate([p.B.T@w for p,w in zip(self.parts,z,strict=True)])

    def reaction(self,z):
        return self.q+self.M@self.column(z)

    def residual(self,z,K):
        r=self.reaction(z)
        out=[]
        relative=[]
        for p,w,C in zip(self.parts,z,K,strict=True):
            right=p.F-p.B@r[p.part]
            value=(p.H+C)@w-right
            out.append(value)
            relative.append(float(np.linalg.norm(value)/max(1.,np.linalg.norm(right))))
        return out,max(relative)

    def solve(self,loads,K):
        """Woodbury reduction. Each support gives an independent tangent solve."""
        first,columns=[],[]
        for p,f,C in zip(self.parts,loads,K,strict=True):
            a,b=p.matrix(p.H+C,f)
            first.append(a)
            columns.append(b)
        G=_diagonal([p.B.T@b for p,b in zip(self.parts,columns)])
        correction=_feedback(self.M,G)@self.column(first)
        return [a-b@correction[p.part] for p,a,b in zip(self.parts,first,columns)]

    def stiffness(self,z):
        return [p.soil.stiffness(w) for p,w in zip(self.parts,z)]

    def iterate(self,tol,max_iterations):
        loads=[p.F-p.B@self.q[p.part] for p in self.parts]
        z=self.solve(loads,self.full)
        K=self.stiffness(z)
        history=[]
        for step in range(max_iterations+1):
            residual,error=self.residual(z,K)
            if error<=tol:
                # Every final support requires its own positive tangent.
                # This model excludes suspended, disconnected footings.
                self.solve(residual,K)
                return z,self.reaction(z),history,error
            if step==max_iterations:
                break
            right=[-v for v in residual]
            fallback=False
            try:
                du=self.solve(right,K)
                if math.fsum(v@r for v,r in zip(du,residual))>=0.:
                    raise InstabilityError("The coupled contact correction has no descent direction")
            except (np.linalg.LinAlgError,InstabilityError):
                du=self.solve(right,self.full)
                fallback=True
            gradient=math.fsum(v@r for v,r in zip(du,residual))
            d=self.column(du)
            quadratic=d@self.M@d+math.fsum(v@(p.H+A)@v for p,A,v in zip(self.parts,K,du))
            if gradient>=0.:
                raise AnalysisError("Check the coupled contact tangent and active supports")
            for cut in range(25):
                alpha=.5**cut
                candidate=[v+alpha*a for v,a in zip(z,du)]
                Knew=self.stiffness(candidate)
                exchange=math.fsum(v@(b-a)@v for v,a,b in zip(candidate,K,Knew))
                change=alpha*gradient+.5*(alpha*alpha*quadratic+exchange)
                _,next_error=self.residual(candidate,Knew)
                if change<=1.e-4*alpha*gradient or next_error<min(.1*error,1.e-7):
                    z,K=candidate,Knew
                    break
            else:
                raise AnalysisError("The frame and elastic pad contact energy failed to decrease")
            history.append(dict(iteration=step+1,relative_residual=next_error,
                                potential_change_J=float(change),halvings=cut,all_spring_fallback=fallback,
                                contact_area_m2=math.fsum(float(A.sum())/p.soil.normal for p,A in zip(self.parts,K))))
        raise AnalysisError("The frame and elastic footings did not reach the contact residual")
