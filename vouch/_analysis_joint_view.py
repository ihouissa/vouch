"""Orthogonal views of the selected cut knee and a whole-frame contact schedule."""
from __future__ import annotations

from .analysis import AnalysisError,np
from ._analysis_curvature import _clip
from ._analysis_loads import fingerprint
from ._analysis_views import _Sheet,_display_text
from ._exchange_geometry import solid


def joint_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale warehouse joint model")
    data=report["result"]
    joints=data["basis"]["joints"]
    uid=min(joints) if selection is None else selection
    if not isinstance(uid,str) or uid not in joints:
        raise AnalysisError("Select one known warehouse knee")
    records={row["kind"]:row for row in data["members"].values() if row["joint"]==uid}
    parts={p["id"]:p for p in data["detail_model"]["elements"]}
    side=records["column"]
    beam=records["rafter"]
    plate=solid(parts[uid+"-plate"])
    W,H,T=plate.size
    axes=np.array(plate.axes)
    def local(point):
        return axes@(np.array(point)-plate.origin)

    column={key:solid(parts[name]) for key,name in side["part_ids"].items()}
    far=local(column["outside"].origin)[2]
    face=column["inside"]
    top=local(face.origin)[1]+face.size[1]
    view_end=T+.6*max(-far,H)
    outlines={}
    for name,key in beam["part_ids"].items():
        body=solid(parts[key])
        outline=[(z,y) for _,y,z in map(local,body.vertices()[:len(body.profile)])]
        outlines[name]=_clip(outline,view_end,False)
    ymax=max(top,H,*(y for path in outlines.values() for x,y in path))
    ymin=min(0.,top-.20*H,*(y for path in outlines.values() for x,y in path))-.04*H
    scale=min(209./(ymax-ymin),119./max(W,face.size[0]),208./(view_end-far))
    def elevation(y):
        return 196.-scale*(y-(ymax+ymin)*.5)
    def front(x,y):
        return (86.+scale*(x-W/2),elevation(y))
    def cut(x,y):
        return (274.+scale*(x-(far+view_end)*.5),elevation(y))

    sheet=_Sheet(report,"Warehouse member fit. Independent review required.",canvas)
    line,text=sheet.line,sheet.text

    def rect(mapper,x,y,width,height,fill,**fields):
        line([mapper(x,y),mapper(x+width,y),mapper(x+width,y+height),mapper(x,y+height)],
             INK,LINE["edge"],fill=fill,**fields)

    rect(lambda x,y:(x,y),10,10,574,400,PAPER)
    for y in (39,63,318,355,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    for x in (160,392):
        line([(x,63),(x,318)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Warehouse member fit",8,bold=True)
    text(576,27,_display_text(uid,40),6,anchor="end",bold=True)
    text(18,53,"End plate and flange",5,bold=True)
    text(168,53,"Rafter end and near column face",5,bold=True)
    text(400,53,"Whole-frame contact comparison",5,bold=True)

    rect(front,0.,0.,W,H,FILL)
    a,b,_=local(face.origin)
    rect(front,a,max(b,ymin),face.size[0],top-max(b,ymin),"none",dashed=True)
    for key in ("outside","web","inside"):
        body=column[key]
        x,y,z=local(body.origin)
        rect(cut,z,max(y,ymin),body.size[2],top-max(y,ymin),PAPER if key=="web" else FILL)
    rect(cut,0.,0.,T,H,FILL)
    for name,path in sorted(outlines.items()):
        line([cut(x,y) for x,y in path],INK,LINE["edge"],fill=PAPER if name=="web" else FILL,
             **{"data-rafter-band":name})
    for item in plate.voids:
        x,y=item.centre
        shaft=solid(parts[item.item["filling"]])
        d,_,L=shaft.size
        sheet.circle(*front(x,y),item.size[0]*scale/2,INK,LINE["edge"],PAPER,**{"data-hole":item.id})
        sheet.circle(*front(x,y),d*scale/2,DIM,LINE["dimension"],DIM)
        rect(cut,local(shaft.origin)[2],y-d/2,L,d,DIM)
    text(86,77,"Dashed line shows the column edge",4.,anchor="middle")
    text(274,77,"Vertical cut at the plate surface",4.,anchor="middle")
    screen=data["contact"]
    for x,word in ((400,"Source pairs"),(530,"Before"),(574,"After")):
        text(x,77,word,4.4,anchor="start" if x==400 else "end",bold=True)
    stages=[screen[k]["source_counts"] for k in ("before","after")]
    kinds=sorted(set(stages[0])|set(stages[1]))
    for i,key in enumerate(kinds):
        y=89+11*i
        text(400,y,key.capitalize(),4.3)
        for x,current in zip((530,574),stages):
            count=current.get(key,0)
            text(x,y,str(count),4.4,anchor="end",bold=x==574 and count>0)
    line([(400,151),(576,151)],DIM,LINE["grid"])
    text(400,162,"Total",4.5,bold=True)
    for x,current in zip((530,574),stages):
        text(x,162,str(sum(current.values())),4.5,bold=True,anchor="end")
    data_rows=(("Column holes",str(data["totals"]["column_bores"])),
               ("Column steel removed",f"{data['totals']['removed_column_m3']:.6g} m3"),
               ("Rafter steel removed",f"{data['totals']['removed_rafter_m3']:.6g} m3"),
               ("Frame mass before cuts",f"{data['totals']['gross_frame_kg']:.2f} kg"),
               ("Frame mass after cuts",f"{data['totals']['trimmed_frame_kg']:.2f} kg"),
               ("Plates, ribs and bolt sets",f"{data['totals']['plate_and_bolt_sets_kg']:.2f} kg"),
               ("Weld metal",f"{data['totals']['weld_mass_kg']:.2f} kg"),
               ("Total nominal mass",f"{data['totals']['combined_nominal_kg']:.2f} kg"))
    line([(400,174),(576,174)],DIM,LINE["edge"])
    for i,(name,value) in enumerate(data_rows):
        text(400,188+12*i,name,4.4)
        text(574,188+12*i,value,4.4,bold=i==7,anchor="end")
    text(400,289,"Check all residual contacts at full brace lengths.",4.4,bold=True)
    text(400,303,"Analytical axes and source loads remain unchanged.",4.)
    text(18,332,f"Holes    {side['bore_count']} x {1000*side['bore_diameter_m']:.5g} mm",4.8,bold=True)
    text(168,332,f"Rafter centreline    {beam['gross_axis_m']:.5f} m to {beam['net_axis_m']:.5f} m",4.8,bold=True)
    text(400,332,f"Ridge gap    {beam['ridge_gap_m']*1.e3:.5g} mm",4.8,bold=True)
    text(18,346,"The views omit welds, stiffeners and braces. Lengths follow the source and specified planes. No stock allowances.",4.3)
    text(18,366,"Model SHA-256    "+data["model_sha256"],3.8,colour=DIM)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,376,"Review   /   "+_display_text(report["revision"],28),4.4,anchor="end")
    text(18,400,"Coordination only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    FIT-01",4.5,anchor="end")
    return sheet.finish()


def link_pages(data):
    rows=(sorted(data["links"].items()) if data["status"]=="calculated"
          else data["proof"]["blockers"])
    return [rows[i:i+24] for i in range(0,len(rows),24)]


def link_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER
    from ._analysis_views import _chosen

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale brace end study")
    data=report["result"]
    pages=link_pages(data)
    rows,label=_chosen(pages,1 if selection is None else selection,"page")
    sheet=_Sheet(report,"Warehouse brace end spaces. Independent review required.",canvas)
    line,text=sheet.line,sheet.text
    definition=request["input"]["definition"]
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,63,81,346,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Brace end spaces",8,bold=True)
    text(576,27,label+" of "+str(len(pages)),6,anchor="end",bold=True)
    text(18,53,f"Target    {definition['clearance_m']*1000:.6g} mm    /    Step    {definition['increment_m']*1000:.6g} mm"
         f"    /    Limit per end    {definition['maximum_end_m']*1000:.6g} mm",4.6,bold=True)
    if data["status"]=="calculated":
        totals=data["totals"]
        text(576,53,f"Projected lower bound    {data['clearance_bound_m']*1000:.5g} mm"
             f"    /    Unconnected ends    {totals['connection_ends']}",4.6,bold=True,anchor="end")
        for x,name in ((18,"Source brace"),(150,"Start cut (mm)"),(264,"End cut (mm)"),
                       (376,"Gross (m)"),(432,"Net (m)"),(483,"Kept (%)"),(531,"Net (kg)")):
            text(x,75,name,4.3,bold=True)
        scale=75/definition["maximum_end_m"]
        for j,(key,row) in enumerate(rows):
            y=89+10.7*j
            if j:
                line([(16,y-6.7),(578,y-6.7)],FILL,LINE["grid"])
            text(18,y,_display_text(key,48),4.2)
            for x,side in ((150,"start"),(264,"end")):
                width=row[side+"_m"]*scale
                line([(x,y-1.6),(x+75,y-1.6)],FILL,LINE["dimension"])
                if width>0.:
                    colour=INK if row[side+"_steps"]==data["proof"]["maximum_steps"] else DIM
                    line([(x,y-3.6),(x+width,y-3.6),(x+width,y+.4),(x,y+.4)],colour,LINE["grid"],fill=colour,
                         **{"data-end":side,"data-brace":key})
                text(x+103,y,f"{row[side+'_m']*1000:.5g}",4.2,anchor="end")
            for x,number in ((414,row["original_length_m"]),(465,row["net_length_m"]),
                             (515,100*row["retained_fraction"]),(573,row["mass_kg"])):
                text(x,y,f"{number:.6g}",4.2,anchor="end")
        text(18,358,f"Total length    {totals['original_length_m']:.4f} m to {totals['net_length_m']:.4f} m"
             f"    /    Removed    {totals['removed_kg']:.3f} kg    /    Largest end cut    {data['proof']['maximum_cut_m']*1000:.5g} mm",4.6,bold=True)
        text(18,369,"All bars use the limit per end as full scale. Each gap still requires an explicit connector.",4.4)
    else:
        text(576,53,f"Blocked    {len(data['proof']['blockers'])} unresolved product pairs",4.6,bold=True,anchor="end")
        for x,word in ((18,"First product"),(236,"Second product"),(448,"Projection at largest cuts (mm)")):
            text(x,75,word,4.4,bold=True)
        for j,row in enumerate(rows):
            y=89+10.7*j
            text(18,y,_display_text(row["elements"][0],64),4.2)
            text(236,y,_display_text(row["elements"][1],64),4.2)
            text(573,y,f"{row['projected_m']*1000:.6g}",4.4,bold=True,anchor="end")
        if len(rows)<=10:
            y0=122+10.7*len(rows)
            line([(10,y0-13),(584,y0-13)],DIM,LINE["edge"])
            text(18,y0,"Projected gap after the permitted cuts",5.4,bold=True)
            text(576,y0,"The right mark shows the requested separation.",4.3,anchor="end")
            bound=min(0.,*(r["projected_m"] for r in rows))
            scale=333./(definition["clearance_m"]-bound)
            left=151.-bound*scale
            for i,row in enumerate(rows):
                y=y0+26+i*min(35.,(300-y0)/len(rows))
                text(18,y,_display_text(row["elements"][0],46),4.3)
                x=min(484.,left+scale*row["projected_m"])
                line([(151,y-2),(484,y-2)],FILL,LINE["edge"])
                line([(left,y-2),(x,y-2)],DIM,4.)
                for edge in (left,484):
                    line([(edge,y-8),(edge,y+4)],INK,LINE["cut"])
                missing=definition["clearance_m"]-row["projected_m"]
                message=f"Short by {missing*1.e3:.5g} mm" if missing>0. else "Numerical margin"
                text(576,y,message,4.5,anchor="end",bold=True)
        text(18,358,"No cut schedule. Review the full section envelopes and the allowed connector lengths.",4.6,bold=True)
        text(18,369,"Negative projection indicates envelope penetration along the selected axis.",4.4)
    text(18,379,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(18,400,"Coordination only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Link envelopes    /    FIT-02",4.5,anchor="end")
    return sheet.finish()
