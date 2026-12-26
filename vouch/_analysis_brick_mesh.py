"""Three-dimensional triquadratic interpolation and rectangular brick strips."""
from __future__ import annotations

from functools import lru_cache
from itertools import product
import math

from .analysis import AnalysisError,InstabilityError,_ids,_number,_vector,np
from ._analysis_loads import _keys,_label
from ._analysis_strip import _eliminate


# Local node number = 9 i + 3 j + k. Axis locations are 0, 1/2 and 1.
INDICES=tuple(product(range(3),repeat=3))
FACES=("x-","x+","y-","y+","z-","z+")


def grid_axes(axes_m):
    if not isinstance(axes_m,(list,tuple)) or len(axes_m)!=3:
        raise AnalysisError("Supply three lists of brick boundaries in metres")
    values=[]
    for axis in axes_m:
        if not isinstance(axis,(list,tuple)) or not 2<=len(axis)<=49:
            raise AnalysisError("Use 1 to 48 intervals on each brick axis")
        data=np.array(_vector(axis,len(axis),"brick coordinates"))
        if data[0]!=0. or min(np.diff(data))<max(1.e-7,1.e-10*data[-1]):
            raise AnalysisError("Start every brick axis at zero and use strictly increasing coordinates")
        values.append(data)
    return values


def shape(v):
    return np.stack(((1.-2.*v)*(1.-v),4.*v*(1.-v),v*(2.*v-1.)),axis=-1)


def derivative(v):
    return np.stack((4.*v-3.,4.-8.*v,4.*v-1.),axis=-1)


def interpolation(xyz,h):
    """Shape function values and symmetric gradients at local coordinates."""
    dim=len(xyz)
    phi=shape(xyz)
    grad=derivative(xyz)/h[None,:,None]
    def tensor(a):
        x,y,z=a.transpose(1,0,2)
        return (x[:,:,None,None]*y[:,None,:,None]*z[:,None,None,:]).reshape(dim,27)
    B=np.zeros((dim,6,81))
    for i in range(3):
        terms=phi.copy()
        terms[:,i]=grad[:,i]
        dx=tensor(terms)
        B[:,i,i::3]=dx
        B[:,3+i,(i+1)%3::3]=dx
        B[:,3+(i-1)%3,(i-1)%3::3]=dx
    return tensor(phi),B


@lru_cache(maxsize=24)
def element(size,E,nu):
    """One homogeneous 27-node brick with full integration."""
    h=np.asarray(size)
    x,w=np.polynomial.legendre.leggauss(3)
    index=np.array(INDICES)
    gauss=(1.+x[index])/2.
    weights=np.prod(w[index],axis=1)*math.prod(size)/8.
    N,B=interpolation(gauss,h)
    _,sample=interpolation(index/2.,h)
    shear=E/(2.*(1.+nu))
    lame=2.*shear*nu/(1.-2.*nu)
    D=np.diag([2.*shear]*3+[shear]*3)
    D[:3,:3]+=lame
    flat=B.reshape(-1,81)
    K=flat.T@((D@B)*weights[:,None,None]).reshape(-1,81)
    thermal=(B[:,:3,:].sum(axis=1).T*weights)*(2.*shear+3.*lame)
    return (K+K.T)/2.,thermal,D,weights,N,B,sample


class Grid:
    """Aligned Cartesian grid. Pairs of planes form adjacent solver blocks."""
    def __init__(self,axes_m):
        self.edges=axes=grid_axes(axes_m)
        self.size=np.array([v[-1] for v in axes])
        self.n=n=tuple(len(v)-1 for v in axes)
        if math.prod(n)>1600:
            raise AnalysisError("Use up to 1600 solid bricks in a study")
        for i,j in product(range(3),repeat=2):
            if i!=j and max(np.diff(axes[i]))/min(np.diff(axes[j]))>40.:
                raise AnalysisError("Limit the aspect ratio of each rectangular brick to 40")
        lines=[]
        for v in axes:
            points=np.zeros(2*len(v)-1)
            points[::2]=v
            points[1::2]=(v[1:]+v[:-1])/2.
            lines.append(points)
        self.lines=lines
        self.points=np.stack(np.meshgrid(*lines,indexing="ij"),axis=-1).reshape((-1,3))
        self.count=len(self.points)
        self.shape=tuple(len(v) for v in lines)
        stride=np.array([self.shape[1]*self.shape[2],self.shape[2],1])
        self.ijk=ijk=np.array(list(product(*(range(i) for i in n))),dtype=int)
        self.nodes=nodes=(2*ijk@stride)[:,None]+(np.array(INDICES)@stride)[None,:]
        self.dofs=(3*nodes[:,:,None]+np.arange(3)).reshape(-1,81)
        self.origin=self.points[nodes[:,0]]
        self.sizes=self.points[nodes[:,-1]]-self.origin
        self.volumes=np.prod(self.sizes,axis=1)
        # Quadratic nodal weights integrate any cubic along each axis.
        volume=np.prod(np.array([1.,4.,1.])[np.array(INDICES)],axis=1)/216.
        self.weights=np.bincount(nodes.ravel(),(self.volumes[:,None]*volume).ravel())
        self.axis=int(np.argmax(n))
        plane=np.indices(self.shape)[self.axis].ravel()
        self.block=np.repeat(plane//2,3)
        self.boundary={}
        for face in FACES:
            i="xyz".index(face[0])
            end=self.size[i] if face[1]=="+" else 0.
            self.boundary[face]=np.flatnonzero(self.points[:,i]==end)
        self.resolution=np.maximum(1.e-12,self.size*1.e-12)
        self._check_storage(np.ones(3*self.count,dtype=bool))

    def _check_storage(self,free):
        counts=np.bincount(self.block[free],minlength=max(self.n)+1)
        storage=int(counts@counts+counts[1:]@counts[:-1])
        if max(counts)>840 or storage>13000000:
            raise AnalysisError("Reduce the transverse brick counts or the number of solver strips")

    def identify(self,point):
        coords=np.asarray(_vector(point,3,"support position"))
        found=np.flatnonzero(np.all(abs(self.points-coords)<=self.resolution,axis=1))
        if len(found)!=1:
            raise AnalysisError("Place each support at a single brick corner, edge, face or centre node")
        return found

    def restraint(self,restraint):
        _keys(restraint,("source","model","supports"))
        _label(restraint["source"],"restraint source")
        conditions=restraint["supports"]
        _ids(conditions,"solid restraints")
        fixed=np.zeros_like(self.points,dtype=bool)
        u=np.zeros_like(self.points)
        if restraint["model"]=="self_equilibrated":
            if conditions:
                raise AnalysisError("Remove explicit supports for a self-equilibrated solid")
            # Remove only the rigid body modes. Their reactions must be zero.
            fixed[0]=True
            fixed[self.identify([float(self.size[0]),0.,0.]),1:]=True
            fixed[self.identify([0.,float(self.size[1]),0.]),2]=True
            return fixed.ravel(),u.ravel(),True
        if restraint["model"]!="prescribed" or not 1<=len(conditions)<=512:
            raise AnalysisError("Select self_equilibrated or prescribe up to 512 displacement conditions")
        for name,condition in sorted(conditions.items()):
            _keys(condition,("source","components","value_m"),("face","point_m","gradient"))
            _label(condition["source"],"displacement source")
            if ("face" in condition)==("point_m" in condition):
                raise AnalysisError("Choose one face or point per prescribed condition")
            if "point_m" in condition:
                nodes=self.identify(condition["point_m"])
            else:
                face=condition["face"]
                if face not in FACES:
                    raise AnalysisError("Unknown prescribed solid face")
                nodes=self.boundary[face]
            active=np.array(_vector(condition["components"],3,"prescribed components",flags=True))
            value=np.array(_vector(condition["value_m"],3,"prescribed origin movement"))
            gradient=condition.get("gradient",[[0.]*3]*3)
            if not isinstance(gradient,(list,tuple)) or len(gradient)!=3:
                raise AnalysisError("Specify a three by three displacement gradient")
            gradient=np.array([_vector(row,3,"displacement gradient") for row in gradient])
            if not any(active) or np.any(value[~active]) or np.any(gradient[~active]):
                raise AnalysisError("Specify movement only for components that are restrained")
            prescribed=value+self.points[nodes]@gradient.T
            ok=fixed[nodes]&active
            if np.any(abs(u[nodes]-prescribed)[ok]>1.e-14):
                raise AnalysisError("Conflicting prescribed values at "+name)
            fixed[nodes]|=active
            u[nodes]=np.where(active,prescribed,u[nodes])
        return fixed.ravel(),u.ravel(),False

    def centre_motion(self,displacements):
        """Choose zero volume mean translation and zero mean angular moment."""
        x=self.points-self.size/2.
        volume=math.prod(self.size)
        t=self.weights@displacements/volume
        inertia=(sum(self.size**2)-self.size**2)*volume/12.
        angle=(self.weights@np.cross(x,displacements))/inertia
        return displacements-t-np.cross(angle,x)

    def solve(self,E,nu,thermal,external,restraint):
        fixed,u,gauge=self.restraint(restraint)
        if gauge:
            residual,relative=resultant(self.points,external)
            if relative>1.e-7:
                raise AnalysisError("A self-equilibrated brick requires balanced forces and moments")
        count=max(self.n)+1
        groups=[np.flatnonzero((self.block==i)&~fixed) for i in range(count)]
        local=np.zeros(len(u),dtype=int)
        for group in groups:
            local[group]=np.arange(len(group))
        diag=[np.zeros((len(a),len(a))) for a in groups]
        edges=[np.zeros((len(a),len(b))) for a,b in zip(groups,[*groups[1:],[]])]
        border=[np.zeros((len(a),0)) for a in groups]
        force=external.ravel().copy()
        for h,nodes,ids,ijk in zip(self.sizes,self.nodes,self.dofs,self.ijk):
            K,T,_,_,N,_,_=element(tuple(h),E,nu)
            heat=T@(N@thermal[nodes])
            force[ids]+=heat-K@u[ids]
            col=ijk[self.axis]
            a=np.flatnonzero(~fixed[ids]&(self.block[ids]==col))
            b=np.flatnonzero(~fixed[ids]&(self.block[ids]==col+1))
            i,j=local[ids[a]],local[ids[b]]
            diag[col][np.ix_(i,i)]+=K[np.ix_(a,a)]
            diag[col+1][np.ix_(j,j)]+=K[np.ix_(b,b)]
            edges[col][np.ix_(i,j)]+=K[np.ix_(a,b)]
        rhs=[force[g] for g in groups]+[np.zeros(0)]
        if np.all(fixed):
            report=dict(free_dofs=0,method="Fully prescribed solid. No free coordinates.")
        else:
            try:
                answer,report=_eliminate(diag,edges,border,np.zeros((0,0)),rhs)
            except (InstabilityError,np.linalg.LinAlgError) as exc:
                raise InstabilityError("Unstable brick restraint or scaled condition bound above 1e12") from exc
            for i,group in enumerate(groups):
                u[group]=answer[i]
            report.update(method="Symmetric triquadratic solid strips",axis="xyz"[self.axis])
        displacement=u.reshape(-1,3)
        if gauge:
            displacement=self.centre_motion(displacement)
            fixed[:]=False
        report["self_equilibrated"]=gauge
        return displacement,fixed.reshape(-1,3),report


def resultant(points,forces):
    values=np.column_stack((forces,np.cross(points,forces)))
    totals=np.array([math.fsum(v) for v in values.T])
    scale=np.maximum(1.,np.sum(abs(values),axis=0))
    return totals.tolist(),float(np.max(abs(totals)/scale))
