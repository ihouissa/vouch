"""Resultants on a full-width section of a solved elastic warehouse footing.

Cut each nine-node ground face at the requested plane. Restrict the
biquadratic displacement over each remaining rectangle before clipping its
normal springs. The two free bodies independently recover the same cut.
"""
from __future__ import annotations

from .analysis import AnalysisError,np
from ._analysis_brick_mesh import Grid,shape
from ._analysis_soil_surface import _kernel
from ._analysis_pad_solid import _rotate


def _at_origin(force,point,moment=None):
    torque=np.cross(point,force)
    if moment is not None:
        torque+=moment
    return np.r_[force,torque]


def _shift(action,point):
    return np.r_[action[:3],action[3:]-np.cross(point,action[:3])]


def axes(direction):
    """Cut x increases with the chosen pad coordinate. Cut z points up."""
    return np.eye(3) if direction==0 else np.array([[0.,1.,0.],[-1.,0.,0.],[0.,0.,1.]])


class ContactField:
    def __init__(self,pad,row):
        self.pad=pad
        self.size=np.asarray(pad["physical"]["size"],dtype=float)
        cfg=pad["input"]["ground"]
        self.k=np.array([*cfg["tangential_N_m3"],cfg["normal_N_m3"]])
        self.slices=2*cfg["slices"]
        grid=Grid(pad["input"]["axes_m"])
        nodes=grid.boundary["z-"]
        data=row["surface_fields"]
        xyz=np.array(data["points_m"])
        if not np.array_equal(grid.points[nodes],xyz):
            raise AnalysisError("The compression surface differs from its pad grid")
        motion=np.array(data["motion_m"])-np.asarray(cfg["ground_motion_m"])
        cells=grid.nodes[grid.ijk[:,2]==0,::3]//grid.shape[2]
        corners=xyz[cells][:,:,[0,1]]
        self.lo=corners[:,0,:]
        self.hi=corners[:,-1,:]
        self.motion=motion[cells].reshape((-1,3,3,3))
        self.contact=row["contact"]["contact_area_m2"]
        # Each equivalent nodal load represents a force on the physical pad.
        F=np.asarray(data["reaction_N"])
        self.ground=np.r_[F.sum(axis=0),np.cross(xyz,F).sum(axis=0)]
        action=-_rotate(np.asarray(pad["physical"]["axes"]),np.asarray(row["column_reaction_N_Nm"]))
        self.column=_at_origin(action[:3],pad["column_centre_m"],action[3:])
        self.weight=pad["weight_N"]+pad["additional_N"]

    def rectangle(self,direction,low,high):
        """Integrate the loaded portion between two local coordinate values.

        Return contact areas and six actions about the pad origin for both
        sweep directions. Uniform dead and applied loads remain separate.
        """
        a,b=self.lo.copy(),self.hi.copy()
        a[:,direction]=np.maximum(a[:,direction],low)
        b[:,direction]=np.minimum(b[:,direction],high)
        valid=b[:,direction]>a[:,direction]
        if not valid.any():
            raise AnalysisError("Each cut needs a finite pad area on both sides")
        a,b=a[valid],b[valid]
        area=(b[:,0]-a[:,0])*(b[:,1]-a[:,1])
        points=a[:,None,:]+np.array([0.,.5,1.])[None,:,None]*(b-a)[:,None,:]
        t=(points-self.lo[valid,None,:])/(self.hi-self.lo)[valid,None,:]
        tx,ty=shape(t[:,:,0]),shape(t[:,:,1])
        u=tx[:,None]@self.motion[valid].transpose(0,3,1,2)@ty[:,None].transpose(0,1,3,2)
        x,y=points[:,:,0],points[:,:,1]
        p=np.zeros((len(area),3,3,3))
        p[:,:,:,0]=x[:,:,None]
        p[:,:,:,1]=y[:,None,:]
        local=p.reshape(-1,9,3)
        # For bilateral springs the integral of N_i N_j is independent
        # of the sign of each component. Use the exact 1D tensor product.
        m=np.array([[4.,2.,-1.],[2.,16.,2.],[-1.,2.,4.]])/30.
        horizontal=-np.kron(m,m)@u[:,:2].reshape(-1,2,9).transpose(0,2,1)*self.k[:2]
        normal=u[:,2]
        xy=_kernel(normal,self.slices,regularise_ends=True)
        yx=_kernel(normal.transpose(0,2,1),self.slices,regularise_ends=True).transpose(0,2,1,4,3)
        result=[]
        for kernel in (xy,yx):
            mass=kernel.reshape(-1,9,9)
            active=area@mass.sum(axis=(1,2))
            vertical=-self.k[2]*(mass@normal.reshape(-1,9,1))
            force=area[:,None,None]*np.concatenate([horizontal,vertical],axis=2)
            result.append(np.r_[active,force.sum(axis=(0,1)),np.cross(local,force).sum(axis=(0,1))])
        return np.array(result)

    def cut(self,definition):
        axis="xy".index(definition["direction"])
        positive=definition["side"]=="high"
        position=definition["coordinate_m"]
        centre=np.array(definition["elastic_centre_pad_m"])
        length=self.size[axis]
        raw=[]
        actions=[]
        downward=[]
        for low,high,outboard in ((0.,position,not positive),(position,length,positive)):
            values=self.rectangle(axis,low,high)
            raw.append(values)
            centroid=self.size/2.
            centroid[axis]=(low+high)/2.
            # Both uniform gravity loads act vertically. Their heights
            # therefore have no effect on the moment resultant.
            load=_at_origin([0.,0.,-self.weight*(high-low)/length],centroid)
            downward.append(load)
            actions.append(values[:,1:]+load+(0. if outboard else self.column))
        left,right=raw
        ground=left[:,1:]+right[:,1:]-self.ground
        area=max(abs(left[:,0]+right[:,0]-self.contact))
        error=[]
        for values in (ground,actions[0]+actions[1]):
            error.extend(_shift(v,centre) for v in values)
        for result,values in zip(actions,raw):
            error.append(_shift(result[0]-result[1],centre))
            area=max(area,abs(values[0,0]-values[1,0]))
        residual=np.max(abs(np.array(error)),axis=0)
        index=int(positive)
        outward=raw[index].mean(axis=0)
        # On the low part the cut normal is +x. On the high part it is -x.
        sign=1. if positive else -1.
        local=_rotate(axes(axis),sign*_shift(actions[index].mean(axis=0),centre))
        return dict(action_N_Nm=local.tolist(),outboard_area_m2=float(self.size[1-axis]*(length-position if positive else position)),
                    outboard_contact_m2=float(outward[0]),ground_pad_N_Nm=_shift(outward[1:],centre).tolist(),
                    gravity_pad_N_Nm=_shift(downward[index],centre).tolist(),
                    error=dict(force_N=float(max(residual[:3])),moment_Nm=float(max(residual[3:])),contact_area_m2=float(area)))
