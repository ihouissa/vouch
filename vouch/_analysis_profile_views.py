"""Review schedules for gross steel profiles, sharing the existing engineering sheet."""
from __future__ import annotations

import csv
from io import StringIO

from .analysis import AnalysisError
from ._analysis_loads import fingerprint
from ._analysis_views import _Sheet,_chosen,_display_text


def _data(request,report):
    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale warehouse profiles")
    physical=report["result"]["basis"].get("physical")
    if not physical:
        raise AnalysisError("Assign physical profiles before requesting the member schedule")
    return physical


def profile_pages(physical):
    groups=physical["groups"]
    order=sorted(groups,key=lambda k:(groups[k]["kind"],k))
    return [(name,groups[name]["members"][i:i+24]) for name in order
            for i in range(0,len(groups[name]["members"]),24)]


def _section(sheet,record):
    from .drawings import INK,PAPER,FILL,DIM,LINE
    w,h=record["size_m"]
    scale=130/max(w,h)
    for key,item in sorted(record["parts"].items(),key=lambda pair:pair[1]["material"] is None):
        y,z=item["centre_yz_m"]
        cx,cy=102-z*scale,145-y*scale
        colour=FILL if item["material"] is not None else PAPER
        tag={"data-section-part":key}
        if item["shape"]=="circle":
            sheet.circle(cx,cy,scale*item["diameter_m"]/2.,INK,LINE["cut"],colour,**tag)
        else:
            a,b=scale*item["width_m"]/2.,scale*item["depth_m"]/2.
            sheet.line([(cx-a,cy-b),(cx+a,cy-b),(cx+a,cy+b),(cx-a,cy+b)],INK,LINE["cut"],fill=colour,**tag)
    sheet.line([(28,145),(176,145)],DIM,LINE["grid"],dashed=True)
    sheet.line([(102,71),(102,219)],DIM,LINE["grid"],dashed=True)
    sheet.text(102,231,f"{1000*w:.6g} x {1000*h:.6g} mm",5.4,bold=True,anchor="middle")
    profile=record["section_profile"]
    if profile["shape"]=="i":
        detail=f"Web   {1000*profile['web_thickness_m']:.5g} mm    /    Flanges   {1000*profile['flange_thickness_m']:.5g} mm"
    else:
        detail=f"Wall   {1000*profile['wall_thickness_m']:.5g} mm"
    sheet.text(102,243,detail,4.6,anchor="middle")


def profile_sheet(request,report,page,canvas=None):
    from .drawings import INK,PAPER,DIM,LINE

    physical=_data(request,report)
    pages=profile_pages(physical)
    (name,members),label=_chosen(pages,page,"page")
    group=physical["groups"][name]
    first=physical["profiles"][members[0]]
    panel=_Sheet(report,"Gross sections and elastic stress. Independent review required.",canvas)
    line,text=panel.line,panel.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for v in (39,352,385):
        line([(10,v),(584,v)],DIM,LINE["edge"])
    line([(194,39),(194,352)],DIM,LINE["edge"])
    line([(194,74),(584,74)],DIM,LINE["grid"])
    text(18,28,"VOUCH   /   Warehouse sections",8,bold=True)
    text(576,27,_display_text(name,30)+"    /    "+label+" of "+str(len(pages)),6,anchor="end")
    shape=first["section_profile"]
    text(18,55,_display_text(shape.get("name",shape["shape"].upper()),31),5.5,bold=True)
    _section(panel,first)
    text(203,54,"Gross members     /     "+_display_text(group["material"],20),5.4,bold=True)
    text(576,54,f"{len(group['members'])} members    /    {group['length_m']:.6g} m    /    "
         f"{group['mass_kg']:.7g} kg",4.7,anchor="end")
    headings=[(203,"Member"),(335,"Length (m)"),(379,"Mass (kg)"),
              (423,"Peak (MPa)"),(466,"Station (m)"),(510,"Case")]
    for x,heading in headings:
        text(x,69,heading,4.5,bold=True,colour=DIM)
    for i,uid in enumerate(members):
        row=physical["profiles"][uid]
        peak=report["result"]["normal_extrema"][uid]["absolute_peak"]
        y=84+11*i
        vals=[_display_text(uid,43),f"{row['length_m']:.6g}",f"{row['mass_kg']:.6g}",
              f"{peak['normal_Pa']*1.e-6:.6g}",f"{peak['x_m']:.6g}",_display_text(peak["case"],19)]
        for (x,_),value in zip(headings,vals):
            text(x,y,value,4.3,bold=x==423)
        line([(203,y+3),(576,y+3)],DIM,LINE["grid"],
             **{"data-member":_display_text(uid,2048),"data-mass-kg":str(row["mass_kg"])})
    props=first["properties"]
    data=[("Area (mm2)",props["area_m2"]*1e6),("Line mass (kg/m)",props["mass_kg_m"]),
          ("Iy (mm4)",props["I_m4"]["yy"]*1.e12),("Iz (mm4)",props["I_m4"]["zz"]*1.e12)]
    for i,(title,value) in enumerate(data):
        y=264+15*i
        text(18,y,title,4.7,colour=DIM)
        text(185,y,f"{value:.8g}",4.7,anchor="end",bold=True)
        line([(18,y+4),(185,y+4)],DIM,LINE["grid"])
    text(18,331,"Elastic axial response only." if group["kind"]=="truss" else "Axial and biaxial normal stress.",4.4)
    text(18,342,"Check connection cuts and clearances.",4.4)
    text(18,365,"Gross centreline lengths. Peak normal stress is signed. Station starts at the analytical member start.",4.4,bold=True)
    text(576,365,f"All groups   {physical['total_mass_kg']:.8g} kg",4.7,bold=True,anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],28),3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Untrimmed members    /    SEC-01",anchor="end")
    return panel.finish()


def profile_csv(request,report):
    from ._ifc_civil import csv_label

    physical=_data(request,report)
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["input_sha256","physical_sha256","group","member","kind","material","shape","name",
                     "width_m","depth_m","web_m","flange_m","wall_m","start","end","gross_length_m",
                     "area_m2","Iy_m4","Iz_m4","volume_m3","mass_kg_m","mass_kg","case","station_m",
                     "fibre","normal_Pa","gross_joint_to_joint","issue_allowed"])
    for uid,row in sorted(physical["profiles"].items()):
        props=row["properties"]
        profile=row["section_profile"]
        peak=report["result"]["normal_extrema"][uid]["absolute_peak"]
        beam=report["result"]["basis"]["model"]["members"][uid]
        writer.writerow([report["input_sha256"],row["element_sha256"],csv_label(row["group"]),csv_label(uid),
                         row["kind"],csv_label(row["material"]),profile["shape"],csv_label(profile.get("name","")),
                         *row["size_m"],profile.get("web_thickness_m",""),profile.get("flange_thickness_m",""),
                         profile.get("wall_thickness_m",""),csv_label(beam["start"]),csv_label(beam["end"]),
                         row["length_m"],props["area_m2"],props["I_m4"]["yy"],props["I_m4"]["zz"],
                         row["volume_m3"],props["mass_kg_m"],row["mass_kg"],csv_label(peak["case"]),
                         peak["x_m"],csv_label(peak["fibre"]),peak["normal_Pa"],1,0])
    return stream.getvalue().encode("utf-8")
