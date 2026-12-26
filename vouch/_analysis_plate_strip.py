"""Strip solve for a rectangular plate and a small set of distributed bolt forces.

Three noncollinear vertical coordinates span the plate rigid modes. They stay
unknown. A small Schur complement recovers those coordinates and the forces at
all active washers after the interior plate solve. No artificial spring is used.
"""
from __future__ import annotations

import math

from .analysis import AnalysisError,InstabilityError,np
from ._analysis_strip import _positive,_symmetric


def _interior(diagonal,edges,rhs,certify):
    """Multiple right-hand sides on a strip. Optionally bound the inverse trace."""
    n,width=diagonal.shape[:2]
    identity=np.eye(width)
    inverse=[]
    for i in range(n):
        block=_symmetric(diagonal[i])
        fields=[rhs[i]]
        if certify:
            fields.append(identity)
        if i+1<n:
            fields.append(edges[i])
        answer=_positive(block,np.column_stack(fields))
        rhs[i]=answer[:,:rhs.shape[-1]]
        if certify:
            # Keep only the diagonal inverse. A view here retains the old
            # right-hand sides and adjacent strip for every previous row.
            inverse.append(answer[:,rhs.shape[-1]:rhs.shape[-1]+width].copy())
        if i+1<n:
            tail=answer[:,-width:]
            diagonal[i+1]-=edges[i].T@tail
            rhs[i+1]-=edges[i].T@rhs[i]
            edges[i]=tail
    if certify:
        adjacent=inverse[-1]
        trace=float(np.trace(adjacent))
    else:
        trace=None
    for i in reversed(range(n-1)):
        rhs[i]-=edges[i]@rhs[i+1]
        if certify:
            adjacent=_symmetric(inverse[i]+edges[i]@adjacent@edges[i].T)
            trace+=float(np.trace(adjacent))
    return rhs.reshape(n*width,-1),trace


def _condense(diag,edge,load,bolts,certify):
    """Solve (T + U Uᵀ) u = f. T has only first-neighbour strip coupling."""
    n,width=diag.shape[:2]
    # Symmetric scaling includes the positive washer contribution.
    base=np.diagonal(diag,axis1=1,axis2=2).ravel()+np.sum(bolts*bolts,axis=1)
    if np.any(base<=0.):
        raise InstabilityError("The plate strip has a zero diagonal")
    scale=1./np.sqrt(base)
    s=scale.reshape(n,width)
    diag*=s[:,:,None]
    diag*=s[:,None,:]
    edge*=s[:-1,:,None]
    edge*=s[1:,None,:]
    U=scale[:,None]*bolts
    if certify:
        norm=np.sum(abs(diag),axis=2)
        norm[:-1]+=np.sum(abs(edge),axis=2)
        norm[1:]+=np.sum(abs(edge),axis=1)
        infinity=float(np.max(norm.ravel()+abs(U)@np.sum(abs(U),axis=0)))
    controls=np.array([0,width-3,(n-1)*width])
    D=np.zeros((n,width,3))
    for k,index in enumerate(controls):
        i,j=divmod(index,width)
        D[i,:,k]=diag[i,:,j]
        if i>0:
            D[i-1,:,k]=edge[i-1,:,j]
        if i<n-1:
            D[i+1,:,k]=edge[i,j,:]
    # Preserve rectangular block sizes with uncoupled unit rows at the
    # three excluded indices. Their right-hand sides are exactly zero.
    for index in controls:
        i,j=divmod(index,width)
        diag[i,:,j]=0.
        diag[i,j,:]=0.
        diag[i,j,j]=1.
        if i>0:
            edge[i-1,:,j]=0.
        if i<n-1:
            edge[i,j,:]=0.
    rhs=np.column_stack((load*scale,D.reshape(-1,3),U))
    retained=rhs[controls]
    rhs[controls]=0.
    solved,trace=_interior(diag,edge,rhs.reshape(n,width,-1),certify)
    # [a X Y] = P [f D U] with P the inverse of the plate interior.
    a,X,Y=solved[:,0],solved[:,1:4],solved[:,4:]
    F,H,L=retained[:,0],retained[:,1:4],retained[:,4:]
    D=D.reshape(-1,3)
    R=_symmetric(np.eye(U.shape[1])+U.T@Y)
    B=L.T-U.T@X
    b=U.T@a
    values=_positive(R,np.column_stack((b,B)))
    t,T=values[:,0],values[:,1:]
    C=_symmetric(H-D.T@X+B.T@T)
    force=F-D.T@a-B.T@t
    answer=_positive(C,np.column_stack((force,np.eye(3))))
    retained_u=answer[:,0]
    G=X+Y@T
    motion=a-Y@t-G@retained_u
    motion[controls]=retained_u
    record=dict(method="Plate strips with three retained translations and distributed washer forces",
                strips=n,width=width,coordinates=n*width,active_bolts=U.shape[1])
    if certify:
        # (P⁻¹ + U Uᵀ)⁻¹ <= P. Add the exact retained-coordinate
        # contribution to the inverse trace, including the full cross map.
        upper=trace+float(np.trace((np.eye(3)+G.T@G)@answer[:,1:]))
        condition=infinity*upper
        if not math.isfinite(condition) or condition<=0. or condition>1.e12:
            raise InstabilityError("The scaled flexible plate condition bound exceeds 1e12")
        record.update(scaled_infinity_norm_bound=infinity,scaled_inverse_trace_bound=upper,
                      scaled_condition_upper_bound=condition)
    return scale*motion,record


class PlateGrid:
    """Row-major rectangular Q4 grid with three unknowns at each node."""
    def __init__(self,size,cells):
        if (not isinstance(cells,(list,tuple)) or len(cells)!=2 or
                any(type(i) is not int for i in cells) or not 2<=cells[0]<=96
                or not 2<=cells[1]<=192 or math.prod(cells)>10000):
            raise AnalysisError("Specify 2 to 96 plate columns, 2 to 192 rows and up to 10000 cells")
        nx,ny=self.nx,self.ny=cells
        self.size=size
        self.dx,self.dy=size[0]/nx,size[1]/ny
        if min(self.dx,self.dy)<1.e-8 or max(self.dx/self.dy,self.dy/self.dx)>20.:
            raise AnalysisError("Check the cell dimensions and keep the aspect ratio within 20")
        self.stride=3*(nx+1)
        self.count=(nx+1)*(ny+1)
        self.x=np.linspace(-size[0]/2.,size[0]/2.,nx+1)
        self.y=np.linspace(-size[1]/2.,size[1]/2.,ny+1)
        X,Y=np.meshgrid(self.x,self.y)
        self.points=np.column_stack((X.ravel(),Y.ravel()))
        corners=np.arange(self.count).reshape(ny+1,nx+1)[:-1,:-1].ravel()
        self.nodes=corners[:,None]+[0,1,nx+2,nx+1]
        self.dofs=(self.nodes[:,:,None]*3+np.arange(3)).reshape(nx*ny,12)
        self.row=np.arange(nx*ny)//nx
        self.indices=self.dofs%self.stride
        self.a=np.arange(6)
        self.b=np.array([9,10,11,6,7,8])

    def blocks(self,element,contact):
        diag=np.zeros((self.ny+1,self.stride,self.stride))
        edge=np.zeros((self.ny,self.stride,self.stride))
        # Order in the second strip reverses the two upper element nodes.
        local=np.broadcast_to(element,(len(self.nodes),12,12)).copy()
        local[:,::3,::3]+=contact
        a,b=self.a,self.b
        for left,right,block,offset in ((a,a,diag,0),(b,b,diag,1),(a,b,edge,0)):
            ids=(self.row[:,None,None]+offset,self.indices[:,left,None],self.indices[:,None,right])
            np.add.at(block,ids,local[:,left[:,None],right])
        return diag,edge

    def solve(self,element,contact,load,bolts,certify=False):
        diag,edge=self.blocks(element,contact)
        return _condense(diag,edge,load,bolts,certify)
