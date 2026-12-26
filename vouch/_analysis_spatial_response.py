"""Explicit output coordinates and signed dynamic force recovery for spatial frames."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_capacity import _COMPONENTS
from ._analysis_loads import _keys, _label
from ._analysis_spatial import _field
from ._analysis_spatial_modes import _offset


def direction(value,name):
    vec=np.array(_vector(value,3,name+" global direction"))
    size=math.hypot(*vec)
    if abs(size-1.)>1.e-9:
        raise AnalysisError("Specify a global unit direction for "+name)
    return vec/size


def _section(spec,system,values):
    _keys(spec,("source","kind","member","fraction","side","component"))
    member=_label(spec["member"],"physical member")
    x=_number(spec["fraction"],"member fraction")
    side=spec["side"]
    if member not in system.segments or not 0.<=x<=1. or side not in ("left","right"):
        raise AnalysisError("Choose a physical member, a fraction in [0,1] and a section side")
    shown=system.segments[member]
    boundaries=sorted({v for bounds in shown.values() for v in bounds})
    nearest=min(boundaries,key=lambda b:abs(b-x))
    if abs(x-nearest)<=1.e-14:
        x=nearest
    if (x==0. and side=="left") or (x==1. and side=="right"):
        raise AnalysisError("Select the inside face at a member end")
    selected=next(k for k,(a,b) in shown.items() if a<x<b or
                  (a==x and side=="right") or (b==x and side=="left"))
    a,b=shown[selected]
    t=(x-a)/(b-a)
    element=system.elements[selected]
    beam=element.beam
    column=spec["component"]
    if column not in _COMPONENTS["axial" if beam.bar else "spatial"]:
        raise AnalysisError("Unsupported signed section component")
    local=element.transform @ values[element.dofs]
    q=beam.stiffness @ local
    if beam.bar:
        observation=q[1]
    else:
        _,_,force,moment=_field(beam,local,q,t)
        observation=(*force,*moment)[_COMPONENTS["spatial"].index(column)]
    return observation,dict(spec,segment=selected,segment_fraction=t,
                            unit="Nm" if column.endswith("_Nm") else "N")


def observations(system,info,probes,values):
    """Each column is one complete displacement state. Form signed scalar outputs first."""
    _ids(probes,"response probes")
    if len(probes)>96:
        raise AnalysisError("Request up to 96 physical response probes")
    original={uid for uid in system.indices if not uid.startswith("@")}
    metadata={}
    vectors=[]
    for key,row in sorted(probes.items()):
        if not isinstance(row,dict):
            raise AnalysisError("Expected a signed response probe")
        _label(row.get("source"),"response probe source")
        kind=row.get("kind")
        if kind=="section":
            quantity,details=_section(row,system,values)
        elif kind in ("translation","equipment","difference"):
            axis=direction(row.get("direction"),key)
            if kind=="equipment":
                _keys(row,("kind","source","equipment","direction"))
                uid=_label(row["equipment"],"attached mass")
                if uid not in info["points"]:
                    raise AnalysisError("Choose equipment from the pinned mass inventory")
                point=info["points"][uid]
                i=system.indices[point["node"]]
                quantity=axis@(values[i:i+3]+_offset(point["offset_m"])@values[i+3:i+6])
            elif kind=="difference":
                _keys(row,("kind","source","start","end","direction","reference_length_m"))
                a,b=(_label(row[k],"probe end") for k in ("start","end"))
                if a not in original or b not in original or a==b:
                    raise AnalysisError("Use two distinct original nodes for the displacement difference")
                _number(row["reference_length_m"],"reference length",positive=True)
                i,j=system.indices[a],system.indices[b]
                quantity=axis@(values[j:j+3]-values[i:i+3])
            else:
                _keys(row,("kind","source","node","direction"))
                uid=_label(row["node"],"probe node")
                if uid not in original:
                    raise AnalysisError("Use an original physical node for each translation probe")
                i=system.indices[uid]
                quantity=axis@values[i:i+3]
            details=dict(row,unit="m")
        else:
            raise AnalysisError("Choose a translation, equipment, difference or section probe")
        vectors.append(quantity)
        metadata[key]=details
    return metadata,np.array(vectors) if vectors else np.zeros((0,values.shape[1]))


def support_nodes(system):
    return [key for key,i in system.indices.items() if key in system.springs or any(system.fixed[i:i+6])]


def reactions(system,displacements,residual):
    """Recover forces applied to the structure by fixed and spring supports."""
    result=np.zeros_like(displacements)
    result[system.fixed]=residual[system.fixed]
    for node,spring in system.springs.items():
        i=system.indices[node]
        result[i:i+6]-=spring@displacements[i:i+6]
    return result


def selected_components(system,vector,names):
    return {key:[float(vector[i+d]) if system.active[i+d] else None for d in range(6)]
            for key in names for i in [system.indices[key]]}
