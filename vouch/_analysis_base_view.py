"""A2 base plate plan, anchor projection and concurrent demand schedule."""
from __future__ import annotations

from .analysis import AnalysisError,np
from ._analysis_loads import fingerprint
from ._analysis_views import _Sheet,_display_text


def base_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER

    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The base plate drawing is stale")
    d=report["result"]
    if d["status"]!="calculated":
        raise AnalysisError("Resolve the incomplete anchor trial before the base drawing")
    if selection is None:
        peak=d["peaks"]["tension_N"]
        case,key=peak["combination"],peak["support"]
    else:
        matches=[(c,s) for c,states in d["combinations"].items() for s in states if c+"/"+s==selection]
        if len(matches)!=1:
            raise AnalysisError("Choose a named base plate case and support, such as wind/F001/right_base")
        case,key=matches[0]
    row=d["basis"]["layouts"][key]
    state=d["combinations"][case][key]
    parts={v["id"]:v for v in d["detail_model"]["elements"]}
    a=request["input"]["definition"]["anchor"]
    W,H,t=parts[row["plate_id"]]["size"]
    Q=np.asarray(row["axes"])
    origin=np.asarray(row["origin_m"])
    sheet=_Sheet(report,"Trial base plate and rod forces. Review every anchor and connection.",canvas)
    line,text=sheet.line,sheet.text

    def rect(x,y,w,h,fill=PAPER,**tags):
        line([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],INK,LINE["edge"],fill=fill,**tags)

    rect(10,10,574,400)
    for y in (39,61,265,334,364,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    for x in (240,414):
        line([(x,61),(x,265)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Column base",8,bold=True)
    text(576,28,_display_text(case,29)+"   /   "+_display_text(key,35),6,anchor="end",bold=True)
    text(18,53,_display_text(row["plate_id"],44)+"    /    Plan",5.2,bold=True)
    text(248,53,"Side projection    /    mm",5.2,bold=True)
    text(422,53,"Anchor trial    /    mm",5.2,bold=True)
    s=min(192./W,146./H)
    xm,ym=125.,157.
    def plan(x,y):
        return xm+s*x,ym-s*y
    x0,y0=plan(-W/2.,H/2.)
    rect(x0,y0,s*W,s*H,**{"data-base":row["plate_id"]})
    text(xm,78,f"{W*1000.:.5g}",4.4,bold=True,anchor="middle")
    text(x0-4.,ym,f"{H*1000.:.5g}",4.4,bold=True,anchor="end")
    # Every displayed bar axis is clipped to the plate boundary.
    for bar in parts.values():
        if bar["type"]!="rebar" or bar.get("parent")!=row["footing_id"]:
            continue
        R=np.asarray(bar["axes"])
        x,y,length=bar["size"]
        start=np.asarray(bar["origin"])+np.array([x/2.,y/2.,0.])@R
        trail=(np.array([start,start+R[2]*length])-origin)@Q.T
        u,v=np.argmin(abs(trail[1,:2]-trail[0,:2])),np.argmax(abs(trail[1,:2]-trail[0,:2]))
        if abs(trail[0,u])>=(W,H)[u]/2.:
            continue
        trail[:,v]=np.clip(trail[:,v],-(W,H)[v]/2.,(W,H)[v]/2.)
        if abs(trail[0,v]-trail[1,v])<1.e-9:
            continue
        line([plan(x,y) for x,y,_ in trail],DIM,LINE["grid"],dashed=True,**{"data-bar":bar["id"]})
    for name in row["column_parts"]:
        part=parts[name]
        col=[]
        for i,j in ((0,0),(1,0),(1,1),(0,1)):
            p=np.array([i*part["size"][0],0.,j*part["size"][2]])@part["axes"]+part["origin"]
            col.append(plan(*((p-origin)@Q.T)[:2]))
        line(col,INK,LINE["edge"],fill=FILL,**{"data-column":name})
    for uid,bolt in state["bolts"].items():
        x,y=bolt["xy_m"]
        X,Y=plan(x,y)
        sheet.circle(X,Y,s*a["collar_outer_m"]/2.,DIM,LINE["edge"],FILL,**{"data-anchor":uid})
        sheet.circle(X,Y,s*a["hole_m"]/2.,INK,LINE["dimension"],PAPER)
        sheet.circle(X,Y,s*a["diameter_m"]/2.,DIM,LINE["grid"],PAPER)
        text(X,Y+1.2,uid[-2:],3.4,bold=True,anchor="middle")
    text(xm,247,"Local X right. Local Y up. Shading shows column and collars.",4.,colour=DIM,anchor="middle")
    text(xm,257,"Dashed lines show bar axes beneath the plate.",4.,colour=DIM,anchor="middle")
    e=a["embedment_m"]
    p=a["projection_m"]
    scale=min(143./W,119./(e+t+p))
    cx,base=327.,96.+scale*(p+t)
    xdist=row["offsets_m"][0]
    rect(cx-W*scale/2.,base-t*scale,W*scale,t*scale,FILL)
    line([(250,base),(404,base)],INK,LINE["edge"])
    text(cx,78,"View along local +Y",4.3,anchor="middle",colour=DIM)
    for sign in (-1.,1.):
        xx=cx+sign*scale*xdist
        for dia,z,h in ((a["diameter_m"],-e+a["head_height_m"],e-a["head_height_m"]+t+p),
                        (a["head_outer_m"],-e,a["head_height_m"]),
                        (a["collar_outer_m"],t,a["collar_height_m"])):
            rect(xx-dia*scale/2.,base-(h+z)*scale,dia*scale,h*scale,FILL)
    text(cx,base+scale*e*.43,f"{1000*e:.5g}",4.4,bold=True,anchor="middle")
    text(cx,base+scale*e*.43+7.,"embedment",3.9,anchor="middle",colour=DIM)
    text(cx,232,f"Plate    {1000*t:.5g}    /    Rod    {1000*a['diameter_m']:.5g}    /    Bore    {1000*a['hole_m']:.5g}",4.3,bold=True,anchor="middle")
    text(cx,245,f"Head diameter    {1000*a['head_outer_m']:.5g}    /    Projection    {1000*p:.5g}",4.2,anchor="middle")
    text(cx,256,"The side view combines the two rows.",4.,colour=DIM,anchor="middle")
    gx,gy=row["offsets_m"]
    limits=request["input"]["definition"]["search"]
    lines=[("Candidates checked",str(row["checked"])),("Within trial limits",str(row["feasible"])),
           ("Offset from centre in X",f"{1000*gx:.5g}"),("Offset from centre in Y",f"{1000*gy:.5g}"),
           ("Minimum requested",f"{1000*limits['minimum_clear_m']:.5g}"),
           *[(name.replace("_"," ").capitalize(),f"{1000*value:.6g}") for name,value in row["clearances_m"].items()],
           ("Least margin",f"{1000*row['margin_m']:.6g}")]
    for j,(label,value) in enumerate(lines):
        y=76.+12.4*j
        text(422,y,label,4.3,bold=j==len(lines)-1)
        text(576,y,value,4.3,bold=j==len(lines)-1,anchor="end")
        line([(422,y+4),(576,y+4)],FILL,LINE["grid"])
    normal=state["normal"]
    text(422,229,"Plate contact",4.3,bold=True)
    text(576,229,normal["mode"],4.3,bold=True,anchor="end")
    text(422,242,"Maximum pressure",4.3)
    text(576,242,f"{normal['max_pressure_Pa']/1000.:.5g} kPa",4.3,anchor="end")
    text(422,255,"Net contact fraction",4.3)
    text(576,255,f"{100*normal['contact_fraction']:.5g} %",4.3,anchor="end")
    heads=[(129,"Rod"),(172,"X (mm)"),(219,"Y (mm)"),(271,"Vx (kN)"),(322,"Vy (kN)"),(381,"Shear (kN)"),
           (437,"Tension (kN)"),(511,"Hole stress (MPa)"),(576,"Interaction")]
    for x,label in heads:
        text(x,277,label,4.3,bold=True,anchor="end")
    for j,(uid,bolt) in enumerate(state["bolts"].items()):
        y=289.+12.*j
        line([(16,y-7.),(578,y-7.)],FILL,LINE["grid"])
        values=[_display_text(uid,36),*[f"{v*1000.:.5g}" for v in bolt["xy_m"]],
                *[f"{v/1.e3:.5g}" for v in (*bolt["shear_xy_N"],bolt["shear_N"],bolt["tension_N"])],
                f"{bolt['nominal_hole_bearing_Pa']/1.e6:.5g}",f"{bolt['interaction_ratio']:.5g}" if "interaction_ratio" in bolt else "-"]
        for (x,_),value in zip(heads,values):
            text(x,y,value,4.3,bold=j==0,anchor="end")
    text(18,346,"Positive tension separates the faces. The local rod forces use the original support reaction and a rigid plate.",4.3)
    text(18,357,"Review the plate, column welds, threads, anchor heads, reinforcement, concrete and all unresolved brace ends.",4.3)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.9,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],36),4.2,anchor="end")
    text(18,400,"Trial only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    BASE-01",4.5,anchor="end")
    return sheet.finish()


def flexure_pages(data):
    """At most fourteen supports on one page. Preserve the case and page order."""
    pages={}
    for case,rows in data["combinations"].items():
        for i in range(0,len(rows),14):
            label=case if len(rows)<=14 else case+"/page-"+str(1+i//14)
            if label in pages:
                raise AnalysisError("Ambiguous case and page selector for the plate group")
            pages[label]=(case,list(rows)[i:i+14])
    return pages


def flexure_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("Stale flexible base sheet")
    data=report["result"]
    if data["status"]!="calculated":
        raise AnalysisError("Resolve all plate trials before the group diagram")
    pages=flexure_pages(data)
    if selection is None:
        peak=data["peaks"]["tension_N"]
        selection=next(k for k,(c,keys) in pages.items() if c==peak["combination"] and peak["support"] in keys)
    if not isinstance(selection,str) or selection not in pages:
        raise AnalysisError("Select a plate comparison case and page")
    case,keys=pages[selection]
    rows=data["combinations"][case]
    sheet=_Sheet(report,"Base plate tension comparison. Independent engineering review required.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,61,85,320,364,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Plate flexure",8,bold=True)
    text(576,28,_display_text(selection,45),6.3,bold=True,anchor="end")
    text(18,53,"Maximum tension at each base",5.2,bold=True)
    text(576,53,"Trial grids    /    "+"    ".join(str(nx)+" x "+str(ny) for nx,ny in data["basis"]["grids"]),
         4.7,bold=True,anchor="end")
    columns=[(258,"Rigid","kN"),(302,"Flexible","kN"),(352,"Change","kN"),(402,"Pressure","MPa"),
             (453,"Bending","MPa"),(497,"Motion","mm"),(539,"Ratio","index"),(576,"Grid","check")]
    text(18,76,"Physical plate",4.4,bold=True)
    pairs={}
    for key in keys:
        rods=rows[key]["bolts"].values()
        pairs[key]=[max(r[name] for r in rods)/1000. for name in ("rigid_tension_N","tension_N")]
    upper=max(v for pair in pairs.values() for v in pair)
    text(114,72,"Tension",4.3,bold=True)
    text(214,80,f"0 to {upper:.4g} kN",4.,anchor="end",colour=DIM)
    for x,title,unit in columns:
        text(x,72,title,4.3,bold=True,anchor="end")
        text(x,80,unit,3.9,colour=DIM,anchor="end")
    step=min(18.5,228./len(keys))
    for i,key in enumerate(keys):
        row=rows[key]
        a,b=pairs[key]
        y=88.+step*(i+.5)
        text(18,y+1.4,_display_text(row["plate_id"],30),4.2,**{"bold":not row["grid_checked"]})
        if upper:
            for j,value in enumerate((a,b)):
                x=114.+100.*value/upper
                yy=y+(j-.5)*4.5
                if value:
                    line([(114,yy),(x,yy)],DIM if j==0 else INK,LINE["cut"]*3.,close=False,
                         **{"data-plate":row["plate_id"],"data-kind":("rigid","flexible")[j]})
        limit=max((r["interaction_ratio"] for r in row["bolts"].values() if "interaction_ratio" in r),default=None)
        values=[f"{v:.5g}" for v in (a,b,b-a,row["pressure_upper_Pa"]/1.e6,row["peak_bending_Pa"]/1.e6,row["peak_abs_w_m"]*1.e3)]
        values.extend(("-" if limit is None else f"{limit:.4g}","met" if row["grid_checked"] else "review"))
        for (x,title,_),value in zip(columns,values):
            marked=title=="Ratio" and limit is not None and limit>1. or title=="Grid" and not row["grid_checked"]
            text(x,y+1.4,value,4.1,bold=marked,anchor="end")
        line([(16,y+step/2.),(578,y+step/2.)],FILL,LINE["grid"])
    text(18,332,"Each pair shows rigid tension above flexible tension. Change compares the largest force on each plate.",4.3)
    text(18,344,"Ratio uses concurrent rod tension and shear with the supplied limits. A missing ratio has no supplied interaction limits.",4.3)
    text(18,356,"The grid check needs two successive changes within tolerance. Review the contact area, local stresses and all anchor details.",4.3)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.9,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],36),4.2,anchor="end")
    text(18,400,"Trial only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    BASE-02",4.5,anchor="end")
    return sheet.finish()
