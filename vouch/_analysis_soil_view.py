"""Pressure and lift at the bottom face of an elastic foundation."""
from __future__ import annotations

from .analysis import np
from ._analysis_brick_mesh import shape


# VTK 28. Four corners, four edge midpoints in order, then the face centre.
ORDER=(0,6,8,2,3,7,5,1,4)


def soil_mesh(data):
    from ._analysis_views import Mesh
    view=Mesh(28,"gross_mean_pressure_Pa","Elastic support pressure","Pa",selection="contact")
    surface=data["contact"]["surface"]
    ground=data["ground"]
    rows=surface["surface_nodes"]
    model=data.get("mesh")
    physical=data.get("basis",{}).get("physical")
    origin,Q=np.zeros(3),np.eye(3)
    if physical:
        origin=np.array(physical["origin"])
        Q=np.array(physical["axes"])
    view.metadata=dict(local_origin_m=origin.tolist(),local_axes=Q.tolist(),
                       coordinate_system="warehouse" if physical else "solid",
                       id=physical["id"] if physical else "block",
                       vector_coordinates="model axes except local_traction_Pa",
                       normal_N_m3=ground["normal_N_m3"],ground_motion_local_m=ground["ground_motion_m"],
                       pressure_rule="Interpolate signed_pressure_Pa first. Set negative values to zero.")
    if "surface_fields" in data:
        compact=data["surface_fields"]
        xyz=np.array(compact["points_m"])@Q+origin
        u=np.array(compact["motion_m"])
        reactions=np.array(compact["reaction_N"])
    else:
        xyz=np.array(model["points_m"])[rows]@Q+origin
        u=np.array(model["motion_m"])[rows]
        reactions=np.array([data["support_nodes"][str(i)]["reaction_N"] for i in rows])
    v=u[:,2]-ground["ground_motion_m"][2]
    view.point_extra=dict(local_traction_Pa=surface["pressure_nodes_Pa"],
                          signed_pressure_Pa=(-ground["normal_N_m3"]*v).tolist(),
                          opening_m=np.maximum(v,0.).tolist(),reaction_N=(reactions@Q).tolist())
    for name,p,d in zip(rows,xyz.tolist(),(u@Q).tolist()):
        view.point(name,p,d)
    for i,cell in enumerate(surface["cells"]):
        view.element(surface["solid_indices"][i],[cell[j] for j in ORDER],surface["cell_mean_pressure_Pa"][i])
    view.extra=dict(contact_fraction=surface["cell_contact_fraction"],
                    pressure_upper_Pa=surface["cell_pressure_upper_Pa"])
    return view


def _samples(data,resolution=60):
    """Regular drawing pixels. Interpolate relative movement before clipping it."""
    axes=data["axes_m"]
    extent=max(a[-1] for a in axes[:2])
    values=data["contact"]["surface"]
    rows=values["surface_nodes"]
    if "surface_fields" in data:
        motion=np.array(data["surface_fields"]["motion_m"])[:,2]
    else:
        motion=np.array(data["mesh"]["motion_m"])[rows,2]
    z=motion-data["ground"]["ground_motion_m"][2]
    field=z[np.array(values["cells"])].reshape(-1,3,3)
    parts=[]
    for line in axes[:2]:
        n=max(2,round(resolution*line[-1]/extent))
        edges=np.linspace(0.,line[-1],n+1)
        x=.5*(edges[1:]+edges[:-1])
        idx=np.searchsorted(line,x,side="right")-1
        basis=shape((x-np.asarray(line)[idx])/np.diff(line)[idx])
        parts.append((edges,idx,basis))
    (x,i,A),(y,j,B)=parts
    ids=i[:,None]*(len(axes[1])-1)+j[None,:]
    d=np.einsum("ik,ijkl,jl->ij",A,field[ids],B)
    return x,y,np.maximum(-d,0.)*data["ground"]["normal_N_m3"],np.maximum(d,0.)


def soil_sheet(report,canvas=None):
    from ._analysis_views import _Sheet,_interpolate,_display_text
    from .drawings import INK,PAPER,FILL,DIM,LINE
    data=report["result"]
    contact=data["contact"]
    basis=data.get("basis")
    sheet=_Sheet(report,"Ground pressure and separation. Review only.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Elastic foundation",8,bold=True)
    label="Rectangular block"
    if basis:
        action=basis["selection"]
        label=basis["physical"]["id"]+"   /   "+action["combination"]
    text(576,27,_display_text(label,55),6,anchor="end")
    xx,yy,p,w=_samples(data)
    a,b=xx[-1],yy[-1]
    scale=224./max(a,b)
    for col,(field,title,unit,limit) in enumerate((
            (p/1.e3,"Ground pressure","kPa",contact["pressure_upper_Pa"]/1.e3),
            (w*1.e3,"Gap below footing","mm",contact["opening_upper_m"]*1.e3))):
        x0=18+287*col
        cx=x0+135.5
        text(x0,54,title+" ("+unit+")",5.6,bold=True)
        text(x0+269,54,"Local X right   /   Y up",4.,anchor="end",colour=DIM)
        def pt(x,y):
            return cx+scale*(x-.5*a),184.-scale*(y-.5*b)
        def box(x1,y1,x2,y2):
            return [pt(x1,y1),pt(x2,y1),pt(x2,y2),pt(x1,y2)]
        # Adjacent zero samples form the blank face. Only positive cells need ink.
        for i,j in zip(*np.nonzero(field>0.)):
            t=float(field[i,j])/limit if limit else 0.
            shade=_interpolate(FILL,INK,min(1.,t))
            line(box(xx[i],yy[j],xx[i+1],yy[j+1]),shade,LINE["grid"],fill=shade)
        line(box(0.,0.,a,b),INK,LINE["cut"])
        if basis:
            polygon=[pt(x+.5*a,y+.5*b) for x,y in basis["rigid_polygon_xy_m"]]
            line(polygon,PAPER,2.*LINE["cut"],dashed=True)
            line(polygon,INK,LINE["edge"],dashed=True)
            patch=data["replay_study"]["input"]["tractions"]["column"]["bounds_m"]
            line(box(*patch),PAPER,2.*LINE["cut"])
            line(box(*patch),INK,LINE["cut"])
        x,y=pt(*contact["centre_xy_m"])
        sheet.circle(x,y,2.4,INK,LINE["edge"],PAPER)
        sheet.circle(x,y,.7,INK,LINE["dimension"],INK)
        text(cx,306,f"{a:.5g} x {b:.5g} m   /   {len(xx)-1} x {len(yy)-1} samples",4.,anchor="middle",colour=DIM)
        if limit:
            for i in range(90):
                tone=_interpolate(FILL,INK,i/89)
                l,r=cx-90+2*i,cx-88+2*i
                line([(l,316),(r,316),(r,321),(l,321)],tone,LINE["grid"],fill=tone)
            text(cx-90,330,"0+",4.)
            text(cx+90,330,f"{limit:.5g} {unit}",4.,anchor="end")
            text(cx,342,"White = zero   /   Scale ends at the calculated bound",4.2,anchor="middle")
        else:
            text(cx,328,"Zero throughout the base",4.5,anchor="middle")
    text(18,365,f"Contact   {contact['contact_area_m2']:.6g} m2   /   {100*contact['contact_fraction']:.4g}%"
                f"   /   Normal force   {contact['normal_force_N']/1.e3:.6g} kN",4.8,bold=True)
    text(576,365,"Spring support   /   No friction or soil resistance check",4.6,colour=DIM,anchor="end")
    detail="Circle = pressure centre"
    if basis:
        detail+="   /   Rectangle = column patch   /   Dashes = earlier rigid contact boundary"
    text(18,377,detail,4.4)
    text(18,400,"REVIEW ONLY   /   Independent engineering review required.",5,bold=True)
    text(260,400,"Revision   "+_display_text(str(report["revision"]),26),4.3,colour=DIM)
    text(576,400,"Input SHA-256   "+report["input_sha256"],4.,anchor="end",colour=DIM)
    return sheet.finish()


def _joint(data,key):
    """Recover one compact surface from a checked frame result."""
    info=data["basis"]["pads"][key]
    row=data["footings"][key]
    basis=dict(physical=info["physical"],selection=dict(combination=data["basis"]["combination"]),
               rigid_polygon_xy_m=row["rigid_polygon_xy_m"])
    return dict(surface_fields=row["surface_fields"],basis=basis,ground=info["input"]["ground"],
                replay_study=data["pad_studies"][key],contact=row["contact"],axes_m=info["input"]["axes_m"])


def frame_mesh(data,selection):
    """One physical contact surface, all surface cells or one elastic body."""
    from .analysis import AnalysisError
    from ._analysis_views import Mesh,_space_frame
    if selection is None or selection=="frame":
        mesh=_space_frame(data["frame_study"]["input"]["nodes"],data["frame"])
        mesh.selection="frame"
        return mesh
    if selection=="contact":
        mesh=Mesh(28,"gross_mean_pressure_Pa","Elastic support pressure","Pa",selection="contact")
        mesh.metadata=dict(coordinate_system="warehouse",components={},
                           pressure_rule="Interpolate signed_pressure_Pa first. Set negative values to zero.")
        for key in sorted(data["footings"]):
            part=soil_mesh(_joint(data,key))
            first=len(mesh.points)
            mesh.metadata["components"][key]=part.metadata
            for name,x,u in zip(part.names,part.points,part.vectors):
                mesh.point(key+"/"+str(name),x,u)
            for name,indices,m in zip(part.elements,part.cells,part.values):
                mesh.element(key+"/"+str(name),[first+i for i in indices],m)
            for field,values in part.point_extra.items():
                mesh.point_extra.setdefault(field,[]).extend(values)
            for field,values in part.extra.items():
                mesh.extra.setdefault(field,[]).extend(values)
        return mesh
    item,_,key=(selection if isinstance(selection,str) else "").partition("/")
    if key not in data["footings"]:
        raise AnalysisError("Select frame, contact or a field and column base such as contact/F001/right_base")
    if item=="contact":
        mesh=soil_mesh(_joint(data,key))
    else:
        from ._analysis_soil_solid import foundation_contact
        from ._analysis_brick_view import brick_mesh
        replay=foundation_contact(**data["pad_studies"][key]["input"])
        replay["basis"]=dict(physical=data["basis"]["pads"][key]["physical"])
        mesh=brick_mesh(replay,item)
    mesh.selection=selection
    return mesh


def group_sheet(report,canvas=None):
    """Compare pressure and opening at each column on shared scales."""
    from ._analysis_views import _Sheet,_interpolate,_display_text
    from .drawings import INK,PAPER,FILL,DIM,LINE
    import math
    data=report["result"]
    sheet=_Sheet(report,"Elastic foundation set. Review only.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Coupled frame and footings",8,bold=True)
    basis=data["basis"]
    text(576,27,_display_text(basis["combination"],40)+f"   /   {basis['total_bricks']} solid elements",5.4,anchor="end")
    keys=sorted(data["footings"])
    columns=math.ceil(math.sqrt(len(keys)*4./3.))
    rows=math.ceil(len(keys)/columns)
    width,height=574./columns,313./rows
    dp=1 if len(keys)>30 else 2
    for i in range(1,rows):
        y=39+i*height
        line([(10,y),(584,y)],DIM,LINE["edge"])
    for i in range(1,columns):
        x=10+i*width
        line([(x,39),(x,352)],DIM,LINE["edge"])
    limits=(data["peaks"]["pressure_upper_Pa"]["value"]/1000.,data["peaks"]["opening_upper_m"]["value"]*1000.)
    for k,key in enumerate(keys):
        r,c=divmod(k,columns)
        x,y=10+c*width,39+r*height
        pad=_joint(data,key)
        state=pad["contact"]
        xx,yy,p,w=_samples(pad,24 if len(keys)<=16 else 15)
        a,b=xx[-1],yy[-1]
        scale=min(width*.40,height-26.)/max(a,b)
        text(x+4,y+8,_display_text(key,24),4.1,bold=True)
        text(x+width-4,y+8,f"{state['contact_fraction']*100.:.{dp}f}%",4.1,anchor="end",colour=DIM)
        for j,field in enumerate((p/1000.,w*1000.)):
            mx,my=x+width*(.25+.5*j),y+height*.5
            def point(u,v):
                return mx+scale*(u-.5*a),my-scale*(v-.5*b)
            def rect(left,bottom,right,top):
                return [point(left,bottom),point(right,bottom),point(right,top),point(left,top)]
            for i,l in zip(*np.nonzero(field>0.)):
                t=field[i,l]/limits[j] if limits[j] else 0.
                shade=_interpolate(FILL,INK,min(float(t),1.))
                line(rect(xx[i],yy[l],xx[i+1],yy[l+1]),shade,LINE["grid"],fill=shade)
            line(rect(0.,0.,a,b),INK,LINE["edge"])
            patch=pad["replay_study"]["input"]["tractions"]["column"]["bounds_m"]
            line(rect(*patch),PAPER,2*LINE["edge"])
            line(rect(*patch),INK,LINE["edge"])
            name=f"{state['pressure_upper_Pa']/1000.:.{dp}f} kPa" if j==0 else f"{state['opening_upper_m']*1000.:.3f} mm"
            text(mx,y+height-5,name,4.1,anchor="middle")
    for j,(name,unit) in enumerate((("Left   /   Pressure","kPa"),("Right   /   Gap","mm"))):
        x=18+287*j
        text(x,365,name,4.6,bold=True)
        for i in range(72):
            shade=_interpolate(FILL,INK,i/71)
            l=x+56+2*i
            if not limits[j]:
                shade=PAPER
            line([(l,360),(l+2,360),(l+2,365),(l,365)],shade,LINE["grid"],fill=shade)
        text(x+205,365,f"0 to {limits[j]:.5g} {unit}",4.5)
    text(18,378,"Local X right   /   Y up   /   White = zero   /   Rectangle = column patch",4.4)
    text(576,378,"Percent = contact area fraction. Values below the maps are upper bounds.",4.4,anchor="end")
    text(18,400,"REVIEW ONLY   /   Independent engineering review required.",5,bold=True)
    text(260,400,"Revision   "+_display_text(str(report["revision"]),26),4.3,colour=DIM)
    text(576,400,"Input SHA-256   "+report["input_sha256"],4.,anchor="end",colour=DIM)
    return sheet.finish()


def refinement_sheet(report,canvas=None):
    """Compare the last two changes against all ten declared mesh tolerances."""
    import math
    from .drawings import INK,PAPER,DIM,FILL,LINE
    from ._analysis_views import _Sheet,_display_text
    data=report["result"]
    series=data["series"]
    final=series[-2:]
    labels={
        "frame_translation_m":"Frame translation (m)","frame_rotation_rad":"Frame rotation (rad)",
        "column_force_N":"Column force (N)","column_moment_Nm":"Column moment (N m)",
        "patch_translation_m":"Patch translation (m)","patch_rotation_rad":"Patch rotation (rad)",
        "opening_upper_m":"Gap bound (m)","total_energy_J":"Total energy (J)",
        "contact_area_m2":"Contact area (m2)","pressure_upper_Pa":"Pressure bound (Pa)",
    }
    sheet=_Sheet(report,"Footing mesh sensitivity. Independent review required.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,75,349,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Footing mesh changes",8,bold=True)
    text(576,27,_display_text(data["combination"],42)+f"   /   {data['support_count']} supports",5.4,anchor="end")
    text(18,54,"Bricks in each trial",4.8,bold=True)
    text(18,65,"   /   ".join(str(s["bricks"]) for s in series),4.3)
    for i,rec in enumerate(final):
        x=123+232*i
        a=series[i-3]["bricks"]
        b=rec["bricks"]
        status="Within limits" if rec["within_limits"] else "Outside limits"
        text(x,54,f"{a} to {b} bricks   /   {status}",5.2,bold=True)
        text(x,65,"Largest ratio   /   Change per tolerance",4.3,colour=DIM)
        text(x+220,65,"Critical object",4.3,anchor="end",colour=DIM)
        line([(x-5,39),(x-5,349)],DIM,LINE["edge"])
    for j,(key,title) in enumerate(labels.items()):
        y=81+27*j
        text(18,y+9,title,4.9,bold=True)
        if j!=len(labels)-1:
            line([(10,y+21),(584,y+21)],DIM,LINE["grid"])
        for i,rec in enumerate(final):
            x=123+232*i
            a=rec["changes"][key]
            r=a["ratio"]
            text(x,y+3,f"{r:.4g} x",4.8,bold=True)
            text(x+38,y+3,f"{a['change']:.5g} / {a['tolerance']:.5g}",4.3)
            text(x+220,y+3,_display_text(a["object_id"],26),4.3,anchor="end",colour=DIM)
            length=184.
            line([(x,y+13),(x+length,y+13)],FILL,4.)
            v=min(1.,max(0.,(math.log10(max(1.e-12,r))+4.)/8.))
            if v:
                line([(x,y+13),(x+length*v,y+13)],DIM if a["within_limit"] else INK,4.)
            line([(x+length/2,y+7),(x+length/2,y+18)],INK,LINE["cut"])
            text(x+220,y+15,"Within" if a["within_limit"] else "Outside",4.4,anchor="end",bold=not a["within_limit"])
    text(18,363,"Bars use a log scale from 0.0001 to 10000. Centre mark = tolerance. The numbers show the full ratio.",4.4)
    text(18,376,"The last two grid changes must both meet every tolerance. Directional contact checks apply on each grid.",4.4)
    verdict="All selected checks met" if data["selected_checks_within_limits"] else "Review mesh changes"
    text(576,369,verdict,5.6,anchor="end",bold=True)
    text(18,400,"REVIEW ONLY   /   Independent engineering review required.",5,bold=True)
    text(576,400,"Input SHA-256   "+report["input_sha256"],4.,anchor="end",colour=DIM)
    return sheet.finish()
