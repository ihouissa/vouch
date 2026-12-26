"""Guarded red-pen wall sections. Sketch geometry checks stated measurements.

The sketch never supplies a pixel-to-metre scale. Text establishes all lengths.
All image coordinates reference the original image from its upper left corner.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from math import atan2, cos, degrees, dist, radians, sin
from pathlib import Path
import re

from ._dxf import dxf
from .civil_geometry import (CivilError, bounds, count, label, mapping, named, number,
                             pairs, require, sequence, xy)
from .civil_sections import PAPERS

MAX_IMAGE=16*1024*1024
MIN_SCORE=80
FIELDS=("height","embed","pile","drop","tie","dip","level")
_NAMES={"height":"height","wall height":"height","retained height":"height",
        "embed":"embed","embedment":"embed","pile":"pile","diameter":"pile",
        "pile diameter":"pile","drop":"drop","head drop":"drop",
        "tie":"tie","tie length":"tie","anchor":"tie","anchor length":"tie",
        "dip":"dip","angle":"dip","low rl":"level","low level":"level"}
_NOTE=re.compile(r"([a-z ]+?)\s*[:=]?\s*([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))\s*(.*?)$")


def _box(raw):
    box=[number(c,"normalised image coordinate",0,1) for c in sequence(raw,"image box",4,4)]
    require(box[0]<box[2] and box[1]<box[3],"Image box is empty or reversed")
    return box


def _stroke_center(profile,np):
    # Detect one dominant axis-aligned stroke. Do not average distinct candidates.
    peak=profile.max()
    require(peak>=18,"Missing or too few red stroke pixels")
    selected=np.flatnonzero(profile>=peak*.65)
    require(int(selected[-1])-int(selected[0])<max(12,.055*len(profile)),
            "Multiple red strokes compete for one section line")
    return int(round(float(np.median(selected)))),max(4,2*len(selected))


def _extract_lines(ink,np):
    """One vertical stem, two levels and one oblique ray on the retained side."""
    y,x=np.nonzero(ink)
    require(100<=len(y)<=ink.size*.18,"Expected isolated red lines on a clear background")
    height,width=ink.shape
    require(min(x)>1 and min(y)>1 and max(x)<width-2 and max(y)<height-2,
            "Red strokes touch the crop boundary")
    stem_x,margin=_stroke_center(ink.sum(axis=0),np)
    stem_y=np.unique(y[abs(x-stem_x)<=margin])
    top,bottom=map(int,(stem_y[0],stem_y[-1]))
    require(bottom-top>=70 and len(stem_y)>.9*(bottom-top),"Red stem is broken or too short")
    def horizontal(sign):
        region=sign*(x-stem_x)>margin
        index,thickness=_stroke_center(np.bincount(y[region],minlength=height),np)
        span=np.unique((x-stem_x)[region & (abs(y-index)<=thickness)]*sign)
        require(len(span)>max(35,.8*span[-1]) and span[0]<margin*2,
                "Ground line is broken, oblique or detached from the pile")
        return index,int(stem_x+sign*span[-1]),thickness
    left,right=horizontal(-1),horizontal(1)
    side=1 if right[0]<left[0] else -1
    upper,lower=(right,left) if side>0 else (left,right)
    high,far,band=upper
    low,near,_=lower
    rise=low-high
    require(rise>=45 and bottom-low>.05*rise and abs(top-high)<.08*rise,
            "Check the upper ground, lower ground and pile tip")
    u=(x-stem_x)*side
    zone=(u>margin) & (y>high+band)
    u,v=u[zone].astype(float),y[zone].astype(float)
    require(len(u)>60,"No inclined red tie line")
    left,right=float(u.min()),float(u.max())
    require(left<margin*2.5 and right-left>max(45,.2*rise)
            and len(np.unique(u))>.85*(right-left),"Inclined tie is detached or broken")
    du,dv=u-u.mean(),v-v.mean()
    slope=float((du*dv).sum()/(du*du).sum())
    head=float(v.mean()-slope*u.mean())
    rms=float(np.sqrt(((v-(head+slope*u))**2).mean()/(1+slope*slope)))
    require(rms<max(3,rise*.025) and slope>0 and high<head<low,
            "Expected one straight red tie descending from the retained face")
    return dict(stem=[[stem_x,high],[stem_x,bottom]],upper=[[stem_x,high],[far,high]],
                lower=[[stem_x,low],[near,low]],
                tie=[[stem_x,head],[stem_x+side*right,head+right*slope]]),rms


def read_sketch(data:bytes,window=None):
    """Read one bounded PNG or JPEG region. The API works on bytes only."""
    require(isinstance(data,bytes) and 0<len(data)<=MAX_IMAGE,"Use a sketch up to 16 MiB")
    region=_box(window if window is not None else [0,0,1,1])
    try:
        import numpy as np
        from PIL import Image
        from .intake import lines,run
    except ImportError as exc:
        raise CivilError("Install the Python requirements to read sketch images") from exc
    try:
        with Image.open(BytesIO(data),formats=["PNG","JPEG"]) as image:
            w,h=image.size
            require(w*h<=10000000 and getattr(image,"n_frames",1)==1,"Use a single image up to ten megapixels")
            require(image.getexif().get(274,1)==1,"Resolve the image orientation before marking sections")
            x0,y0,x1,y1=[round(v*n) for v,n in zip(region,(w,h,w,h))]
            require(min(x1-x0,y1-y0)>=180 and (x1-x0)*(y1-y0)<=5000000,
                    "Choose a readable section crop up to five megapixels")
            cropped=image.crop((x0,y0,x1,y1)).convert("RGBA")
            white=Image.new("RGBA",cropped.size,"white")
            rgb=Image.alpha_composite(white,cropped).convert("RGB")
        arr=np.asarray(rgb).astype("int16")
        red,green,blue=arr[:,:,0],arr[:,:,1],arr[:,:,2]
        ink=(red>green+25)&(red>blue+25)
        geometry,rms=_extract_lines(ink,np)
        arr[ink]=255
        clean=BytesIO()
        Image.fromarray(arr.astype("uint8")).convert("L").save(clean,format="PNG")
        notes=lines(run(["tesseract","stdin","stdout","--psm","11","tsv"],clean.getvalue()))
    except CivilError:
        raise
    except Exception as exc:
        raise CivilError(f"Could not read the section sketch. {exc}") from exc

    def normal(p):
        return [(x0+p[0])/w,(y0+p[1])/h]
    for row in notes:
        u,v,p,q=row["box"]
        row["box"]=normal((u*(x1-x0),v*(y1-y0)))+normal((p*(x1-x0),q*(y1-y0)))
    return dict(sha256=sha256(data).hexdigest(),pixels=[w,h],window=region,
                method="Red stroke projection and Tesseract sparse text",
                geometry={k:list(map(normal,segment)) for k,segment in geometry.items()},
                red_pixels=int(ink.sum()),tie_rms_px=rms,notes=notes)


def load_sketches(request,directory,*,partial=False):
    """Restrict local raster lookup to the CLI. Replace files by replayable observations."""
    def expand(spec):
        drawing=spec.get("drawing")
        if not isinstance(drawing,dict) or "file" not in drawing:
            return spec
        try:
            mapping(drawing,"sketch file","file window")
            name=Path(label(drawing["file"],"sketch file"))
            require(not name.is_absolute() and len(name.parts)==1 and name.name not in (".",".."),
                    "Keep each sketch beside its request")
            path=directory/name
            require(path.is_file() and not path.is_symlink() and path.stat().st_size<=MAX_IMAGE,
                    "Expected a regular sketch file up to 16 MiB")
            drawing=read_sketch(path.read_bytes(),drawing.get("window"))
        except (OSError,CivilError) as exc:
            if not partial:
                raise
            reason=str(exc) if isinstance(exc,CivilError) else "Cannot read the local sketch"
            drawing={"unavailable":" ".join(reason.split())[:512]}
        return spec|{"drawing":drawing}
    return request|{"wall_sections":[expand(item) for _,item in
                                    named(request["wall_sections"],"wall sections",12)]}


def _note(text):
    note=" ".join(label(text,"sketch note",240).lower().split())
    match=_NOTE.fullmatch(note)
    require(match is not None and match[1] in _NAMES,"Unresolved dimension note "+note)
    key=_NAMES[match[1]]
    value=float(match[2])
    unit=match[3].replace("°","deg")
    if key=="dip":
        require(unit in {"deg below horizontal","deg from downward vertical"},
                "State the dip below horizontal or from downward vertical")
        value=90-value if unit.endswith("vertical") else value
        number(value,"dip below horizontal",1,80)
    else:
        require(unit in {"mm","m"},"State metres or millimetres for "+key)
        value=value/1000 if unit=="mm" else value
        if key=="level":
            number(value,"low ground level",-12000,12000)
        else:
            number(value,key,.005,100)
    return key,value


def _dimensions(drawing,corrections):
    raw=sequence(drawing.get("notes"),"OCR notes",0,120)
    rows=[]
    for i,row in enumerate(raw):
        mapping(row,"OCR note","box text score")
        rows.append(dict(box=_box(row.get("box")),text=label(row.get("text"),"OCR text",240),
                         method="OCR",line=i,score=number(row.get("score"),"OCR score",-1,100)))
    modified=set()
    for entry in sequence(corrections,"corrections",0,30):
        mapping(entry,"correction","line box text reason")
        text=label(entry.get("text"),"corrected dimension",240)
        reason=label(entry.get("reason"),"review reason")
        require(("line" in entry)!=("box" in entry),"Correct a line or locate a missing note")
        if "line" in entry:
            i=count(entry["line"],"OCR index",0,len(raw)-1)
            require(i not in modified,"Repeated correction")
            modified.add(i)
            rows[i].update(text=text,reason=reason,method="review",original=raw[i]["text"])
        else:
            rows.append(dict(box=_box(entry["box"]),text=text,reason=reason,method="review"))
    marks={}
    x0,y0,x1,y1=_box(drawing.get("window"))
    for row in rows:
        a,b,c,d=row["box"]
        require(x0<=a<c<=x1 and y0<=b<d<=y1,"Dimension mark lies outside the section")
        if not any(ch.isdigit() for ch in row["text"]):
            require(row["method"]=="OCR","Review must include a dimension")
            continue
        key,value=_note(row["text"])
        require(row["method"]=="review" or row["score"]>=MIN_SCORE,
                f"Review low-confidence {key} at OCR line {row.get('line')}")
        require(key not in marks,"Conflicting or repeated "+key+" note")
        marks[key]=row|dict(value=value,unit="deg" if key=="dip" else "m")
    missing=[k for k in FIELDS if k not in marks]
    require(not missing,"Missing sketch dimensions "+", ".join(missing))
    return marks


def _evidence(drawing):
    mapping(drawing,"wall drawing","sha256 pixels window method geometry red_pixels tie_rms_px notes unavailable")
    if "unavailable" in drawing:
        raise CivilError(label(drawing["unavailable"],"sketch error",512))
    require(re.fullmatch("[0-9a-f]{64}",label(drawing.get("sha256"),"sketch hash")),
            "Invalid sketch fingerprint")
    w,h=[count(n,"image size",180,100000) for n in sequence(drawing.get("pixels"),"image size",2,2)]
    require(w*h<=10000000,"Oversize sketch image")
    x0,y0,x1,y1=_box(drawing.get("window"))
    geometry=mapping(drawing.get("geometry"),"sketch geometry","stem upper lower tie")
    count(drawing.get("red_pixels"),"red ink pixels",100,w*h)
    line_rms=number(drawing.get("tie_rms_px"),"tie fit residual",0,1000)
    def endpoints(key):
        coords=[]
        for point in sequence(geometry.get(key),key,2,2):
            u,v=xy(point,key)
            require(x0<=u<=x1 and y0<=v<=y1,"Line outside image region")
            coords.append((u*w,v*h))
        return coords
    stem,upper,lower,tie=map(endpoints,("stem","upper","lower","tie"))
    side=1 if upper[1][0]>upper[0][0] else -1
    high,low=upper[0][1],lower[0][1]
    rise=low-high
    require(rise>=45 and stem[0]==upper[0] and high<tie[0][1]<low<stem[1][1]
            and all(abs(p[0]-stem[0][0])<1e-5 for p in (lower[0],stem[1],tie[0]))
            and side*(lower[1][0]-lower[0][0])<0
            and all(abs(line[1][1]-line[0][1])<1e-5 for line in (upper,lower)),
            "Retaining wall topology is inconsistent")
    dx,dy=(tie[1][i]-tie[0][i] for i in (0,1))
    require(dx*side>0 and dy>0 and line_rms<max(3,rise*.025),"Check the tie direction or fit")
    return dict(side=side,height_px=rise,embed_ratio=(stem[1][1]-low)/rise,
                drop_ratio=(tie[0][1]-high)/rise,tie_ratio=dist(*tie)/rise,
                dip_deg=degrees(atan2(dy,abs(dx))))


def wall(spec):
    mapping(spec,"wall section","id drawing level_source paper scale corrections")
    key=label(spec.get("id"),"wall section id",100)
    paper=label(spec.get("paper"),"wall paper")
    require(paper in PAPERS,"Use A1, A2 or A3 for a wall section")
    scale=count(spec.get("scale"),"wall scale denominator",1,10000)
    source=label(spec.get("level_source"),"level source")
    drawing=spec.get("drawing")
    evidence=_evidence(drawing)
    marks=_dimensions(drawing,spec.get("corrections",[]))
    h,e,pile,drop,tie,angle,low=(marks[k]["value"] for k in FIELDS)
    require(drop<h and pile<h,"Check drop and pile diameter against retained height")
    for name,value,tolerance in (("embed",e,.14),("drop",drop,.08),("tie",tie,.18)):
        require(abs(evidence[name+"_ratio"]-value/h)<=tolerance,
                f"Red geometry conflicts with the stated {name} relative to height")
    require(abs(evidence["dip_deg"]-angle)<=4,"Red tie angle conflicts with the labelled dip")
    top=low+h
    tip=low-e
    c,s=cos(radians(angle)),sin(radians(angle))
    side=evidence["side"]
    head=[0,top-drop]
    end=[side*tie*c,head[1]-tie*s]
    require(abs(end[0])>pile/2,"Tie terminates inside the pile")
    footprint=[[-pile/2,tip],[pile/2,tip],[pile/2,top],[-pile/2,top]]
    upper=[[side*pile/2,top],[end[0]+side*h*.35,top]]
    lower=[[-side*pile/2,low],[-side*(pile/2+h*.55),low]]
    geometry=dict(pile=footprint,upper=upper,lower=lower,tie=[head,end])
    extents=bounds([*footprint,*upper,*lower,end])
    width,height=PAPERS[paper]
    require((extents[2]-extents[0])*1000/scale<=width-260 and
            (extents[3]-extents[1])*1000/scale<=height-188,
            "Wall section cannot fit the selected paper and scale")
    require(all(value*1000/scale>=minimum for value,minimum in
                ((h,35),(e,12),(drop,5),(tie,35),(pile,2))),
            "Use a larger view for readable wall dimensions")
    endpoints=dict(height=[[0,low],[0,top]],embed=[[0,tip],[0,low]],
                   pile=[footprint[0],footprint[1]],drop=[head,[0,top]],tie=[head,end],
                   dip=[head,[end[0],head[1]],end],level=[lower[0]])
    for field,points in endpoints.items():
        marks[field]["section_xy_m"]=points
    return dict(id=key,level_source=source,paper=paper,scale=scale,measurements=marks,
                sketch_sha256=drawing["sha256"],observed=evidence,geometry=geometry,
                lower_level_m=low,upper_level_m=top,pile_tip_level_m=tip,
                tie_end_level_m=end[1],bounds_m=list(extents),
                review_required=True,issue_allowed=False,
                assumptions=["One vertical pile with its head at upper ground and the tie on its centreline.",
                             "Line lengths at both ground levels are symbolic.",
                             "Check all transcriptions and confirm surveyed levels and subsurface conditions.",
                             "No soil properties, stability, pile strength or anchorage design inferred."])


def wall_dxf(result):
    g=result["geometry"]
    segments=[("PILE",edge) for edge in pairs(g["pile"])]
    segments.extend((name.upper(),g[name]) for name in ("upper","lower","tie"))
    return dxf(["PILE","UPPER","LOWER","TIE"],len(segments),
               [("LINE",layer,[(x,y,0) for x,y in edge]) for layer,edge in segments])
