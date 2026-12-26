"""Exchange a review centreline separately from the triangulated surface."""
from __future__ import annotations

import csv
from io import StringIO
from math import atan2, dist, fsum
from xml.etree import ElementTree as ET

from ._dxf import dxf
from .civil_alignment import Alignment
from .civil_geometry import cross, require
from .civil_sections import section_files
from .civil_survey import LAND_NS


def alignment_xml(root,code,road):
    alignment=ET.SubElement(ET.SubElement(root,"Alignments",name="Review"),"Alignment",
                            name=code,length=str(road["plan_length_m"]),staStart="0")
    geometry=ET.SubElement(alignment,"CoordGeom")
    controls=iter(road["horizontal_control_xy"][1:-1])
    for leg in road["horizontal"]:
        attrs=dict(length=str(leg["end_m"]-leg["start_m"]))
        points={"Start":leg["start_xy"]}
        if leg["kind"]=="arc":
            attrs.update(radius=str(leg["radius_m"]),rot="ccw" if leg["turn"]=="left" else "cw",
                         chord=str(dist(leg["start_xy"],leg["end_xy"])),crvType="arc")
            points.update(Center=leg["centre_xy"],End=leg["end_xy"],PI=next(controls))
            row=ET.SubElement(geometry,"Curve",**attrs)
        else:
            points.update(End=leg["end_xy"])
            row=ET.SubElement(geometry,"Line",**attrs)
        for name,(east,north) in points.items():
            ET.SubElement(row,name).text=f"{north!r} {east!r}"
    profile=ET.SubElement(ET.SubElement(alignment,"Profile",name=code),"ProfAlign",name=code)
    for p in road["profile_controls"]:
        if "length_m" in p:
            node=ET.SubElement(profile,"ParaCurve",length=str(p["length_m"]))
        else:
            node=ET.SubElement(profile,"PVI")
        node.text=f'{p["station_m"]} {p["level_m"]}'
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


def check_xml(xml,road):
    """Recompute arc lengths and restore stations from the emitted PI records."""
    ns="{"+LAND_NS+"}"
    root=ET.fromstring(xml)
    alignment=root.find(ns+"Alignments/"+ns+"Alignment")
    require(alignment is not None and alignment.get("staStart")=="0","Missing zero-station alignment")
    control,radii,lengths=[],[],[]
    end=None
    for part in alignment.find(ns+"CoordGeom"):
        def read(key):
            north,east=map(float,part.findtext(ns+key).split())
            return east,north
        start=read("Start")
        if end is None:
            control.append(start)
        else:
            require(dist(end,start)<1e-7,"Broken horizontal alignment")
        end=read("End")
        if part.tag==ns+"Curve":
            radius=float(part.attrib["radius"])
            c=read("Center")
            require(max(abs(dist(c,p)-radius) for p in (start,end))<1e-7,
                    "Curve radii do not meet the tangent points")
            angle=atan2(cross(c,start,end),fsum((x-z)*(y-z) for x,y,z in zip(start,end,c)))
            require(part.get("rot")==("ccw" if angle>0 else "cw"),"Incorrect rotation")
            length=abs(angle)*radius
            radii.append(radius)
            control.append(read("PI"))
        else:
            require(part.tag==ns+"Line","Unexpected centreline element")
            length=dist(start,end)
        lengths.append(length)
        require(abs(length-float(part.attrib["length"]))<1e-7,"Incorrect horizontal element length")
    control.append(end)
    require(abs(fsum(lengths)-float(alignment.attrib["length"]))<1e-6,"Incorrect total length")
    profile=[]
    for p in alignment.find(ns+"Profile/"+ns+"ProfAlign"):
        s,z=map(float,p.text.split())
        require(p.tag in (ns+"PVI",ns+"ParaCurve"),"Unexpected vertical alignment element")
        spec=dict(station_m=s,level_m=z)
        if p.tag==ns+"ParaCurve":
            spec["length_m"]=float(p.attrib["length"])
        profile.append(spec)
    path=Alignment(dict(source="alignment replay",control=control,radii_m=radii,
                        profile=profile,**road["discretisation"]),
                   road["width_m"]/2+(road.get("batter") or {}).get("max_run_m",0.))
    worst=max(dist(path.sample(min(path.length,s["chainage_m"]))[0],s["left_centre_right_m"][1])
              for s in road["stations"])
    require(worst<=1e-7,"Centreline station positions changed after LandXML export")
    return dict(max_station_difference_m=worst,arcs=len(radii),vertical_controls=len(profile),
                calculated_plan_length_m=fsum(lengths))


def station_files(root,code,road):
    xml=alignment_xml(root,code,road)
    checks=check_xml(xml,road)
    body=StringIO()
    writer=csv.writer(body)
    writer.writerow(["station_m","offset_left_m","east_m","north_m","proposed_m",
                     "ground_m","cut_m","ground_face","centre_grade"])
    layers=["LEFT","CENTRE","RIGHT"]
    lines=[]
    previous=None
    for s in road["stations"]:
        row=s["left_centre_right_m"]
        for i,p in enumerate(row):
            ground=s["ground_m"][i]
            writer.writerow([s["chainage_m"],(1-i)*road["width_m"]/2,*p,ground,
                             ground-p[2],s["ground_faces"][i],s["grade"]])
            if previous is not None:
                lines.append(("LINE",layers[i],[previous[i],p]))
        previous=row
    runs=[dict(start_m=p["stations_m"][0],end_m=p["stations_m"][1],proposed_m=p["proposed_m"],
               ground_m=p["ground_m"],ground_face=p["ground_face"]) for p in road["centre_profile"]]
    profile_dxf,profile_csv=section_files(dict(segments=runs))
    files={code+".xml":xml,code+".csv":body.getvalue().encode(),code+".dxf":dxf(layers,len(lines),lines),
           code+"-profile.dxf":profile_dxf,code+"-profile.csv":profile_csv}
    return files,dict(stations=len(road["stations"]),checks=checks,
                      plan="Analytic LandXML centreline and 3D DXF chords at sampled offsets.",
                      profile="Horizontal station linearly apportioned over each ground chord.",
                      schema_validation=False)
