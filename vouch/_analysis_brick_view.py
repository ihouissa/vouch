"""VTK triquadratic cells and visible surface subdivisions for gross solids."""
from __future__ import annotations

from itertools import product

from .analysis import AnalysisError,np


# VTK order: vertices, edge midpoints, face centres and volume centre.
# Local tensor-product index = 9 i + 3 j + k, i,j,k in 0..2.
ORDER=(0,18,24,6,2,20,26,8,9,21,15,3,11,23,17,5,1,19,25,7,4,22,10,16,12,14,13)


def brick_mesh(data,selection):
    from ._analysis_views import Mesh
    choices=dict(stress=("von_mises_Pa_upper","Gross von Mises stress bound","Pa"),
                 tension=("tension_Pa_upper","Principal tension bound","Pa"),
                 compression=("compression_Pa_upper","Principal compression bound","Pa"),
                 movement=("movement_m_upper","Displacement magnitude bound","m"),
                 strain=("absolute_principal_strain_upper","Elastic principal strain bound","1"),
                 energy=("strain_energy_J","Strain energy in each element","J"))
    if selection is None:
        selection="stress"
    if not isinstance(selection,str) or selection not in choices:
        raise AnalysisError("Select stress, tension, compression, movement, strain or energy")
    view=Mesh(29,*choices[selection],spatial=True,selection=selection)
    model=data["mesh"]
    physical=data.get("basis",{}).get("physical")
    origin,Q=np.zeros(3),np.eye(3)
    if physical:
        origin=np.array(physical["origin"])
        Q=np.array(physical["axes"])
    view.metadata=dict(local_origin_m=origin.tolist(),local_axes=Q.tolist(),
                       tensor_components=data["components"],strain_shear="engineering",
                       tensor_coordinates="element local axes",vector_coordinates="model axes",
                       coordinate_system="warehouse" if physical else "solid",
                       id=physical["id"] if physical else "block")
    xyz=np.array(model["points_m"])@Q+origin
    u=np.array(model["motion_m"])@Q
    reactions=np.zeros_like(xyz)
    fixed=np.zeros_like(xyz)
    for key,row in data["support_nodes"].items():
        reactions[int(key)]=row["reaction_N"]
        fixed[int(key)]=row["fixed"]
    view.point_extra=dict(applied_N=(np.array(model["applied_N"])@Q).tolist(),
                          reaction_N=(reactions@Q).tolist(),local_fixed_components=fixed.tolist(),
                          free_thermal_strain=model["free_thermal_strain"])
    for i,(p,motion) in enumerate(zip(xyz.tolist(),u.tolist())):
        view.point(i,p,motion)
    for i,ids in enumerate(model["elements"]):
        view.element(i,[ids[j] for j in ORDER],data["fields"][view.quantity][i])
    for field,rows in data["fields"].items():
        if field!=view.quantity:
            name=("local_"+field if field in ("centre_stress_Pa","centre_total_strain","centre_elastic_strain")
                  else field)
            view.extra[name]=rows
    return view


def facets(view):
    """Visible exterior of a structured block in a +X,+Y,+Z isometric view."""
    reverse=np.argsort(ORDER)
    points=np.array(view.points)
    face_map={}
    for index,cell in enumerate(view.cells):
        ids=np.array(cell)[reverse].reshape(3,3,3)
        for axis,side in product(range(3),(0,2)):
            face=ids.take(side,axis=axis)
            uid=int(face[1,1])
            if uid in face_map:
                del face_map[uid]
            else:
                face_map[uid]=(index,face,ids[1,1,1])
    visible=[]
    for uid,(index,face,centre) in face_map.items():
        if float(sum(points[uid]-points[centre]))<=0.:
            continue
        for i,j in product(range(2),repeat=2):
            quad=[int(face[m,n]) for m,n in ((i,j),(i+1,j),(i+1,j+1),(i,j+1))]
            visible.append((index,quad))
    return sorted(visible,key=lambda item:float(np.sum(points[item[1]])))


def outline(view):
    """Twelve original straight edges after the local-to-model transform."""
    origin=np.array(view.metadata["local_origin_m"])
    axes=np.array(view.metadata["local_axes"])
    xyz=(np.array(view.points)-origin)@axes.T
    corners={}
    for bits in product((0,1),repeat=3):
        point=np.max(xyz,axis=0)*np.array(bits)
        corners[bits]=int(np.argmin(np.sum((xyz-point)**2,axis=1)))
    for key,start in corners.items():
        for i in range(3):
            if key[i]==0:
                yield start,corners[(*key[:i],1,*key[i+1:])]
