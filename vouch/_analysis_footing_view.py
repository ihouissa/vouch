"""Physical pad cut plan and trial stress sheet in local pad coordinates."""
from __future__ import annotations

from .analysis import AnalysisError,np
from ._analysis_loads import fingerprint
from ._analysis_views import _Sheet,_display_text


def _selection(data,selection):
    if data["status"]!="calculated":
        raise AnalysisError("Resolve incomplete footing sections before the cut drawing")
    if selection is None:
        peak=data["peaks"]["flexure_Nm"]
        return peak["case"],peak["support"]
    matches=[(case,key) for case in data["combinations"] for key in data["basis"]["supports"]
             if selection==case+"/"+key]
    if len(matches)!=1:
        raise AnalysisError("Select a named footing case and support, such as wind/F001/right_base")
    return matches[0]


def pad_section_sheet(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER

    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("Stale footing section drawing")
    data=report["result"]
    case,key=_selection(data,selection)
    plan=data["basis"]["supports"][key]
    definitions=plan["sections"]
    actions=data["combinations"][case]["sections"][key]
    products={elem["id"]:elem for elem in data["detail_model"]["elements"]}
    host=products[plan["id"]]
    width,height,depth=host["size"]
    sheet=_Sheet(report,"Footing section forces and bar stress. Independent engineering review required.",canvas)
    line,text=sheet.line,sheet.text

    def rect(x,y,w,h,fill=PAPER,**tags):
        line([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],INK,LINE["edge"],fill=fill,**tags)

    def chosen(axis):
        return max((k for k,s in definitions.items() if s["direction"]==axis),
                   key=lambda k:abs(actions[k]["action_N_Nm"][4]))

    active=[chosen(k) for k in "xy"]
    rect(10,10,574,400)
    for y in (39,61,337,364,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(244,61),(244,337)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Footing sections",8,bold=True)
    text(576,28,_display_text(case,29)+"   /   "+_display_text(key,35),6,anchor="end",bold=True)
    text(18,53,_display_text(plan["id"],44)+"    /    Local plan",5.2,bold=True)
    text(252,53,"Cut forces and moments    /    kN, kNm",5.2,bold=True)
    text(576,53,"Bar surface stress    /    MPa",5.2,bold=True,anchor="end")
    scale=min(161./width,118./height)
    left=127.-.5*width*scale
    top=139.-.5*height*scale

    def X(value):
        return left+value*scale

    def Y(value):
        return top+(height-value)*scale

    rect(left,top,width*scale,height*scale,**{"data-pad":plan["id"]})
    bounds={}
    for direction in "xy":
        for side in ("low","high"):
            entry=definitions[direction+"-"+side+"-01"]
            bounds[direction,side]=entry["coordinate_m"]+(1. if side=="low" else -1.)*entry["offset_m"]
    x0,x1=bounds["x","low"],bounds["x","high"]
    y0,y1=bounds["y","low"],bounds["y","high"]
    rect(X(x0),Y(y1),(x1-x0)*scale,(y1-y0)*scale,FILL,**{"data-column":"patch"})
    for name,entry in definitions.items():
        p=entry["coordinate_m"]
        selected=name in active
        axis=entry["direction"]
        path=[(X(p),top-3),(X(p),Y(0.)+3)] if axis=="x" else [(left-3,Y(p)),(X(width)+3,Y(p))]
        line(path,INK if selected else DIM,LINE["cut" if selected else "dimension"],dashed=not selected,
             **{"data-cut":name,"data-position-m":str(p)})
        if selected:
            if axis=="x":
                text(X(p),top-7,name,4.2,bold=True,anchor="middle")
            else:
                text(X(width)+5,Y(p)+1.5,name,4.2,bold=True)
    text(127,211,f"X    {width*1000:.5g} mm     /     Y    {height*1000:.5g} mm     /     Z    {depth*1000:.5g} mm",
         4.3,anchor="middle")
    text(127,221,"Local X right. Local Y up. Shading marks the column patch.",4.,colour=DIM,anchor="middle")
    line([(10,228),(244,228)],DIM,LINE["edge"])
    for i,cut in enumerate(active):
        entry=definitions[cut]
        transverse=host["size"][1-i]
        s=min(157/transverse,33/depth)
        x=148-.5*s*transverse
        base=272+51*i
        text(18,base-21,cut,4.7,bold=True)
        text(18,base-11,str(entry["parallel_bars"])+" bars",4.,colour=DIM)
        text(18,base-2,"+Y right",4.,colour=DIM)
        rect(x,base-depth*s,s*transverse,depth*s)
        for uid in entry["outboard_length_m"]:
            bar=products[uid]
            r=bar["size"][0]/2.
            world=np.asarray(bar["origin"])+np.array([r,r])@np.asarray(bar["axes"][:2])
            local=np.asarray(host["axes"])@(world-host["origin"])
            across=local[1] if i==0 else transverse-local[0]
            sheet.circle(x+s*across,base-s*local[2],s*r,INK,LINE["dimension"],DIM,
                         **{"data-bar":uid,"data-section":cut})
    text(18,332,"Solid cuts show the largest absolute local Y moments for this pad.",3.9,colour=DIM)
    columns=[(290,"Section"),(322,"At (mm)"),(354,"N"),(384,"Vy"),(414,"Vz"),(444,"T"),
             (474,"My"),(504,"Mz"),(540,"Min"),(576,"Max")]
    for x,label in columns:
        text(x,74,label,4.2,bold=True,anchor="end")
    step=min(13.5,232./len(actions))
    for j,(name,entry) in enumerate(definitions.items()):
        y=80+j*step
        rec=actions[name]
        if name in active:
            line([(249,y),(580,y),(580,y+step),(249,y+step)],FILL,LINE["grid"],fill=FILL)
        else:
            line([(249,y),(580,y)],FILL,LINE["grid"])
        values=[name,f"{1000*entry['coordinate_m']:.5g}",*[f"{v/1.e3:.4g}" for v in rec["action_N_Nm"]],
                f"{rec['bar_min_Pa']/1.e6:.4g}",f"{rec['bar_max_Pa']/1.e6:.4g}"]
        for (x,_),value in zip(columns,values):
            text(x,y+.5*step+1.4,value,4.,bold=name in active,anchor="end")
    if len(actions)<=14:
        y=104+len(actions)*step
        text(252,y,"Selected sections    /    Geometric bar lengths",5.,bold=True)
        for j,k in enumerate(active):
            section=definitions[k]
            y+=13.
            text(252,y,k,4.4,bold=True)
            text(309,y,f"Shortest length beyond cut    {section['minimum_outboard_m']*1000:.5g} mm",4.4)
            text(576,y,f"Contact area    {actions[k]['outboard_contact_m2']:.5g} m2",4.4,anchor="end")
        if y+25.+9.*len(plan["schedule"])<319.:
            y+=19.
            for x,label in ((252,"Layer"),(322,"Count"),(364,"Dia. (mm)"),(409,"Pitch (mm)"),
                            (459,"Level (mm)"),(506,"Length (mm)"),(559,"Mass (kg)")):
                text(x,y,label,4.1,bold=True)
            for mark,row in plan["schedule"].items():
                y+=9.
                values=[_display_text(mark,20),str(row["bar_count"]),f"{row['diameter_m']*1000:.5g}",
                        f"{row['spacing_m']*1000:.5g}",f"{row['centre_level_m']*1000:.5g}",
                        f"{row['cut_length_m']*1000:.5g}",f"{row['mass_kg']:.5g}"]
                for x,value in zip((252,322,364,409,459,506,559),values):
                    text(x,y,value,4.1)
    text(252,327,f"Pad total    {plan['bar_count']} bars    /    {plan['bar_length_m']:.5g} m    /    {plan['steel_mass_kg']:.6g} kg",
         4.7,bold=True)
    text(18,348,"Cut +X follows the named pad axis. Cut +Z points up. Signed actions apply to the low side at the elastic centre.",4.3)
    text(18,358,"These bars replace concrete in an uncracked section. Check cover, bond, cracking, shear and anchorage separately.",4.3)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.9,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],36),4.2,anchor="end")
    text(18,400,"Trial only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    PAD-01",4.5,anchor="end")
    return sheet.finish()
