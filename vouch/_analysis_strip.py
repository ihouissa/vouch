"""Positive-definite strip elimination with one retained block for the frame."""
from __future__ import annotations

from collections import defaultdict
import math

from .analysis import AnalysisError,InstabilityError,np


def columns(aliases,indices):
    """Choose a shared local grid index. Reject mismatched folds in both directions."""
    options=[]
    for direction in (1,2):
        levels={}
        for source,actual in aliases.items():
            j=int(source.split("/n:",1)[1].split(":")[direction-1])
            if levels.setdefault(actual,j)!=j:
                break
        else:
            sizes=defaultdict(int)
            for key,j in levels.items():
                sizes[j]+=1
            if max(sizes.values())<=128:
                options.append((sum(v**3 for v in sizes.values()),direction,levels))
    if not options:
        raise AnalysisError("Use matched strip indices across the whole assembly, with at most 128 nodes per strip")
    _,direction,levels=min(options)
    if levels.keys()!=indices.keys():
        raise AnalysisError("Missing shell strip coordinates")
    selected=sorted(set(levels.values()))
    mapping={value:i for i,value in enumerate(selected)}
    return ("x" if direction==1 else "y"),{indices[k]:mapping[v] for k,v in levels.items()}


def _scale(block):
    diag=block.diagonal()
    if np.any(diag<=0):
        raise InstabilityError("Unrestrained coordinate in shell strip")
    return 1/np.sqrt(diag)


def _symmetric(a):
    return (a+a.T)*.5


def _positive(matrix,tail):
    # Factor every equilibrated pivot independently. The leading columns
    # yield its inverse for the backward trace recursion.
    n=len(matrix)
    if n==0:
        return np.zeros((0,tail.shape[1]))
    np.linalg.cholesky(matrix)
    return np.linalg.solve(matrix,tail)


def _eliminate(diag,edges,border,frame,rhs,*,interface=None,project=False):
    """Eliminate adjacent columns. The arguments are consumed in place.

    An upper triangular block stores each eliminated column's dependence on
    the next column and the retained frame coordinates. A backward recursion
    recovers the diagonal of the inverse without forming a full dense matrix.
    An optional retained interface can add a final scaled tangent after
    the interior solve. Include its absolute row sums in the norm bound.

    With project=True the RHS columns are independent load patterns.
    Stop at the interface and return its physical Schur matrix, reduced
    patterns and the complementary work on the fixed-interface interior.
    """
    n=len(diag)
    count=[len(d) for d in diag]
    retained=len(frame)
    dofs=retained+sum(count)
    if project:
        if interface is not None or rhs[-1].ndim!=2:
            raise AnalysisError("Supply separate pattern columns for the strip projection")
        m=rhs[-1].shape[1]
        work=np.zeros((m,m))
    scales=[_scale(d) for d in [*diag,frame]]
    for d,s,value in zip([*diag,frame],scales,rhs):
        d*=s[:,None]
        d*=s[None,:]
        value*=s[:,None] if project else s
    rows=[np.sum(abs(d),axis=1) for d in [*diag,frame]]
    for i,(edge,side) in enumerate(zip(edges,border)):
        edge*=scales[i][:,None]
        edge*=scales[i+1][None,:] if i<n-1 else 1.
        side*=scales[i][:,None]
        side*=scales[-1][None,:]
        rows[i]+=np.sum(abs(edge),axis=1)+np.sum(abs(side),axis=1)
        if i<n-1:
            rows[i+1]+=np.sum(abs(edge),axis=0)
        rows[-1]+=np.sum(abs(side),axis=0)
    infinity=float(max(np.max(v,initial=0.) for v in rows))
    for i in range(n):
        d,e,h,b=diag[i],edges[i],border[i],rhs[i]
        p=len(d)
        j=p+e.shape[1]
        block=_positive(_symmetric(d),np.column_stack((np.eye(p),e,h,b)))
        inverse,right,side=block[:,:p],block[:,p:j],block[:,j:j+retained]
        constant=block[:,j+retained:] if project else block[:,-1]
        if project:
            work+=b.T@constant
        if i<n-1:
            diag[i+1]-=e.T@right
            border[i+1]-=e.T@side
            rhs[i+1]-=e.T@constant
        frame-=h.T@side
        rhs[-1]-=h.T@constant
        diag[i],edges[i],border[i],rhs[i]=inverse,right,side,constant
    if project:
        inv=1./scales[-1]
        return _symmetric((frame*inv[:,None])*inv[None,:]),rhs[n]*inv[:,None],_symmetric(work)
    if interface is not None:
        extra=interface(_symmetric(frame),rhs[n].copy(),scales[-1].copy())
        frame+=extra
        infinity=max(infinity,float(np.max(rows[-1]+np.sum(abs(extra),axis=1))))
    retained_block=_positive(_symmetric(frame),np.column_stack((np.eye(retained),rhs[n])))
    tail=_symmetric(retained_block[:,:retained])
    rhs[n]=retained_block[:,-1]
    traces=[float(np.trace(tail))]
    adjacent=np.empty((0,0))
    crossed=np.empty((0,retained))
    for i in reversed(range(n)):
        left,right=edges[i],border[i]
        if i<n-1:
            rhs[i]-=left@rhs[i+1]
        rhs[i]-=right@rhs[n]
        # Z_ii = D_i^-1 + [L R] Z_[next,border] [L R]^T.
        # Keep the next diagonal block and its cross block with the frame.
        inner=left@adjacent+right@crossed.T
        last=left@crossed+right@tail
        adjacent=_symmetric(diag[i]+inner@left.T+last@right.T)
        crossed=-last
        traces.append(float(np.trace(adjacent)))
    trace=math.fsum(traces)
    bound=infinity*trace
    if dofs and (not math.isfinite(bound) or min(traces)<0. or bound<=0. or bound>1.e12):
        raise InstabilityError("The scaled shell strip condition bound exceeds the supported range")
    for v,s in zip(rhs,scales):
        v*=s
    stored=sum(d.size for d in diag+edges+border)+retained**2
    return rhs,dict(method="Scaled block elimination with retained frame and connector coordinates",
                    free_dofs=dofs,retained_dofs=retained,columns=n,max_column_dofs=max(count),
                    stiffness_entries=stored,dense_entries=dofs**2,
                    scaled_infinity_norm=infinity,scaled_inverse_trace=trace,
                    scaled_condition_upper_bound=bound)


def _retained(system,basis,spatial):
    """Map retained free frame and relative spring coordinates at each linked node."""
    controls={}
    if spatial is None:
        return np.empty((0,0)),np.zeros(0),controls
    _,indices,_,_,K,f,_,_,free=spatial
    elastic=[name for name,item in basis["links"].items() if "spring" in item]
    count=len(free)
    total=count+3*len(elastic)
    retained=np.zeros((total,total))
    retained[:count,:count]=K[np.ix_(free,free)]
    loads=np.zeros(total)
    loads[:count]=f[free]
    active={index:k for k,index in enumerate(free)}
    start=count
    for node,item in basis["links"].items():
        i=system.index[node]
        j=indices[item["node"]]
        projection=system.mask[i]
        ids=[]
        axes=[]
        for v in range(6):
            if j+v in active and np.any(projection[:,v]):
                ids.append(active[j+v])
                axes.append(projection[:,v])
        if "spring" in item:
            retained[start:start+3,start:start+3]=item["spring"]["global_N_m"]
            ids.extend(range(start,start+3))
            axes.extend(np.eye(6)[:3])
            start+=3
        controls[i]=np.array(ids,dtype=int),np.array(axes,dtype=float).reshape(-1,6).T
    return retained,loads,controls


def solve(system,basis=None,spatial=None):
    """Form only diagonal, neighbouring and retained blocks of the reduced system."""
    direction,levels=columns(system.basis["aliases"],system.index)
    retained,tail_force,couplings=_retained(system,basis,spatial)
    n=max(levels.values())+1
    sizes=[0]*n
    blocks={}
    empty=(np.array([],dtype=int),np.empty((6,0)))
    for i,level in levels.items():
        local=system.P[i]
        start=sizes[level]
        sizes[level]+=local.shape[1]
        ids=np.arange(start,sizes[level],dtype=int)
        tail,linked=couplings.get(i,empty)
        blocks[i]=(level,ids,local,tail,linked)
    m=len(retained)
    entries=m*m+sum(p*(p+q+m) for p,q in zip(sizes,sizes[1:]+[0]))
    if entries>16_000_000:
        raise AnalysisError("Reduce the roof strip width or number of retained frame and connector coordinates")
    diag=[np.zeros((v,v)) for v in sizes]
    edges=[np.zeros((v,w)) for v,w in zip(sizes,sizes[1:]+[0])]
    border=[np.zeros((v,m)) for v in sizes]
    rhs=[np.zeros(v) for v in sizes]+[tail_force]
    for i,(level,ids,local,tail,linked) in blocks.items():
        values=system.full[i:i+6]
        rhs[level][ids]+=local.T@values
        rhs[n][tail]+=linked.T@values
    for _,positions,k,_ in system.cells.values():
        controls=[blocks[i] for i in positions[::6]]
        first=min(r[0] for r in controls)
        if max(r[0] for r in controls)!=first+1:
            raise AnalysisError("A shell cell exceeds one adjacent strip")
        # Collect the local unknowns on the left, right and retained blocks.
        # The same frame point cannot occur at two different shell points.
        counts=[sum(len(r[1]) for r in controls if r[0]==level) for level in (first,first+1)]
        counts.append(sum(len(r[3]) for r in controls))
        i,j=counts[0],counts[0]+counts[1]
        indices=[np.empty(v,dtype=int) for v in counts]
        mapping=np.zeros((24,sum(counts)))
        used=[0,0,0]
        starts=[0,i,j]
        for a,(level,ids,local,tail,linked) in enumerate(controls):
            for group,cols,values in ((level-first,ids,local),(2,tail,linked)):
                width=len(cols)
                if not width:
                    continue
                begin=used[group]
                indices[group][begin:begin+width]=cols
                start=starts[group]+begin
                mapping[6*a:6*a+6,start:start+width]=values
                used[group]+=width
        transformed=mapping.T@k@mapping
        l,r,t=indices
        diag[first][np.ix_(l,l)]+=transformed[:i,:i]
        edges[first][np.ix_(l,r)]+=transformed[:i,i:j]
        diag[first+1][np.ix_(r,r)]+=transformed[i:j,i:j]
        if len(t):
            border[first][np.ix_(l,t)]+=transformed[:i,j:]
            border[first+1][np.ix_(r,t)]+=transformed[i:j,j:]
            retained[np.ix_(t,t)]+=transformed[j:,j:]
    response,stats=_eliminate(diag,edges,border,retained,rhs)
    stats.update(direction=direction)
    u=np.zeros_like(system.full)
    for i,(level,ids,local,tail,linked) in blocks.items():
        u[i:i+6]=local@response[level][ids]+linked@response[n][tail]
    frame=None
    if spatial is not None:
        free=spatial[-1]
        frame=np.zeros_like(spatial[5])
        frame[free]=response[n][:len(free)]
    return u,frame,stats
