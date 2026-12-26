"""Review sheets in the project's existing print palette and line conventions."""
from __future__ import annotations

from collections import defaultdict
from io import BytesIO
from math import ceil, cos, expm1, floor, log10, radians, sin, sqrt

from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from .typography import BODY, TITLE
from .civil_geometry import bounds, pairs, require, split
from .civil_ortho import RasterMap
from .civil_sections import PAPERS
from .drawings import DIM, FILL, INK, LINE, MM, PAPER


def _nice(value):
    power = 10**floor(log10(value))
    return next(n*power for n in (1,2,2.5,5,10) if n*power>=value-1e-12)


def _ticks(low,high,step):
    return [i*step for i in range(ceil(low/step),floor(high/step)+1)]


class _Sheet:
    """Page primitives work in millimetres. Model geometry stays in metres."""
    def __init__(self,c,report,paper,code,title,scale):
        self.c = c
        self.paper = paper
        self.w,self.h = PAPERS[paper]
        self.scale = scale
        c.setPageSize((self.w*MM,self.h*MM))
        c.scale(MM,MM)
        self.frame(10,10,self.w-10,self.h-10)
        self.line([(10,42),(self.w-10,42)])
        self.line([(10,self.h-35),(self.w-10,self.h-35)])
        self.text(18,self.h-26,title,7,bold=True,width=self.w-182)
        self.text(self.w-152,self.h-25,report["id"],4.5,bold=True,width=132)
        self.text(18,28,"VOUCH   /   CIVIL STUDY",5.6,bold=True)
        self.text(18,17,"Review only. Verify survey control before use.",3.5)
        for x in (self.w-270,self.w-147,self.w-79):
            self.line([(x,10),(x,42)])
        self.text(self.w-263,29,report["frame"]["crs"]+"   /   "+report["frame"]["vertical_datum"],4)
        self.text(self.w-263,17,"Input SHA-256   "+report["input_sha256"][:20],3.5)
        if scale is None:
            self.text(self.w-140,29,"AXES AS SHOWN",4,bold=True)
            self.text(self.w-140,17,paper+"   /   Time and SI units",3.5)
        else:
            self.text(self.w-140,29,"SCALE  1:"+f"{scale:g}",4,bold=True)
            self.text(self.w-140,17,paper+" at 100%   /   metres",3.5)
        self.text(self.w-70,22,code,7,bold=True,width=53)

    def text(self,x,y,msg,size=3.5,*,bold=False,align="left",width=None,colour=INK,halo=False):
        font = TITLE if bold else BODY
        value = str(msg).encode("latin1","replace").decode("latin1")
        if width is not None and self.c.stringWidth(value,font,size)>width:
            while value and self.c.stringWidth(value+"...",font,size)>width:
                value=value[:-1]
            value += "..."
        self.c.setFont(font,size)
        if halo:
            span=self.c.stringWidth(value,font,size)
            origin={"left":x,"right":x-span,"centre":x-span/2}[align]
            self.c.setFillColor(HexColor(PAPER))
            self.c.rect(origin-.8,y-size*.27,span+1.6,size*1.14,fill=1,stroke=0)
        self.c.setFillColor(HexColor(colour))
        fn = {"left":self.c.drawString,"right":self.c.drawRightString,"centre":self.c.drawCentredString}
        fn[align](x,y,value)

    def path(self,pts,closed=False):
        p = self.c.beginPath()
        p.moveTo(*pts[0])
        for point in pts[1:]:
            p.lineTo(*point)
        if closed:
            p.close()
        return p

    def line(self,pts,style="edge",colour=INK,dash=False):
        self.c.setLineWidth(LINE[style])
        self.c.setStrokeColor(HexColor(colour))
        self.c.setDash([2.,1.5] if dash else [])
        self.c.drawPath(self.path(pts),fill=0,stroke=1)

    def frame(self,x0,y0,x1,y1):
        self.line([(x0,y0),(x1,y0),(x1,y1),(x0,y1),(x0,y0)])

    def shade(self,pts,cut):
        self.c.saveState()
        path = self.path(pts,closed=True)
        self.c.setFillColor(HexColor(PAPER if cut else FILL))
        self.c.drawPath(path,fill=1,stroke=0)
        if cut:
            self.c.clipPath(path,stroke=0)
            left,bottom,right,top = bounds(pts)
            for intercept in range(floor((left-top)/2),ceil((right-bottom)/2)+1):
                self.line([(intercept*2+bottom,bottom),(intercept*2+top,top)],"dimension",DIM)
        self.c.restoreState()

    def ruler(self,x,y):
        metres = _nice(16*self.scale/1000)
        length = metres*1000/self.scale
        self.line([(x,y),(x+length,y)],"cut")
        for j in range(3):
            xx=x+j*length/2
            self.line([(xx,y-1.3),(xx,y+1.3)])
        self.text(x+length+3,y-1,f"{metres:g} m",3.4)

    def legend(self,x,y):
        for i,(word,cut) in enumerate((("CUT",True),("FILL",False))):
            left = x+i*34
            self.shade([(left,y),(left+10,y),(left+10,y+5),(left,y+5)],cut)
            self.frame(left,y,left+10,y+5)
            self.text(left+13,y+.9,word,3.6,bold=True)


def _boundaries(mesh,zones):
    edges = defaultdict(list)
    for face,zone in zip(mesh.faces,zones):
        for a,b in pairs(face):
            edges[tuple(sorted((a,b)))].append(zone)
    for (a,b),uses in edges.items():
        if len(uses)==1 or len(set(uses))>1:
            yield mesh.points[a][:2],mesh.points[b][:2],len(uses)==1


def _rounded_rows(rows,totals):
    """Distribute whole litres by largest remainder so the PDF columns add."""
    out=[r.copy() for r in rows]
    for key in ("cut_m3","fill_m3"):
        values=[r[key]*1000 for r in rows]
        units=[floor(v) for v in values]
        target=int(f'{totals[key]:.3f}'.replace(".",""))
        missing=target-sum(units)
        require(0<=missing<=len(units),"Printed earthwork subtotals differ from the total")
        order=sorted(range(len(rows)),key=lambda i:units[i]-values[i])
        for i in order[:missing]:
            units[i]+=1
        for r,q in zip(out,units):
            r[key]=q/1000
    return out


def _plan(c,report,terrain,design,mesh,zones,code):
    x0,y0,x1,y1 = bounds(terrain.points)
    scale = _nice(max((x1-x0)*1000/264,(y1-y0)*1000/164,1))
    if design.kind=="site" and scale==1000 and x1-x0<=198 and y1-y0<=123:
        scale=750
    page = _Sheet(c,report,"A3",code,"GRADING PLAN   /   "+design.identifier,scale)
    factor = 1000/scale
    def project(p):
        return 162+(p[0]-x0-(x1-x0)/2)*factor,156+(p[1]-y0-(y1-y0)/2)*factor
    def shape(poly):
        return list(map(project,poly))
    page.line([(310,42),(310,262)])
    page.text(20,251,"Grid north up    /    Ground contours dashed    /    Proposed edges solid",3.6)
    page.text(290,251,"N",4,bold=True,align="centre")
    page.line([(290,240),(290,249),(288,245),(292,245),(290,249)])
    for patch in design.patches:
        if max(abs(patch.depth(p)) for p in patch.polygon)<1e-10:
            continue
        positive,negative = split(patch.polygon,patch.depth,0)
        for part,cut in ((positive,True),(negative,False)):
            if part:
                page.shade(shape(part),cut)
    for contour in report.get("contours",[]):
        for line in contour["lines"]:
            page.line(shape(line),"grid",DIM,True)
    if design.kind=="site":
        previous=-1.
        markers=[]
        for contour in report.get("contours",[]):
            for line in contour["lines"]:
                for point in (line[0],line[-1]):
                    if abs(point[1]-y1)<=1e-7:
                        markers.append((*project(point),contour["level_m"]))
        for xx,yy,z in sorted(markers):
            if xx-previous>=22:
                page.text(xx,yy+3,f"{z:g}",3.2,align="centre",width=20)
                previous=xx
    for a,b,outer in _boundaries(terrain,["ground"]*len(terrain.faces)):
        if outer:
            page.line(shape([a,b]),"dimension",DIM)
    if terrain.breaklines is not None:
        page.text(20,242,"Survey breaklines shown in blue with line endpoints marked.",3.4,colour=DIM)
        for line in terrain.breaklines["lines"]:
            path=shape(line["xyz_m"])
            page.line(path,"edge",DIM)
            for xx,yy in (path[0],path[-1]):
                page.line([(xx-.9,yy-.9),(xx+.9,yy+.9)],"edge",DIM)
                page.line([(xx-.9,yy+.9),(xx+.9,yy-.9)],"edge",DIM)
    for a,b,outer in _boundaries(mesh,zones):
        page.line(shape([a,b]),"cut" if outer else "edge")
    if design.kind=="site":
        stations=design.details["access"]["stations"]
        page.line(shape([r["left_centre_right_m"][1] for r in stations]),"dimension",DIM,True)
        for s,text in ((stations[0],"START"),(stations[-1],"END")):
            xx,yy=project(s["left_centre_right_m"][1])
            page.line([(xx-1,yy),(xx+1,yy)],"edge")
            page.line([(xx,yy-1),(xx,yy+1)],"edge")
            page.text(xx,yy-7,text,3.2,bold=True,align="centre",halo=True)
    for profile in report.get("sections",{}).values():
        if profile["design"]!=design.identifier:
            continue
        ends = shape([profile["start_xy"],profile["end_xy"]])
        page.line(ends,"edge",DIM,True)
        x,y = ends[0]
        page.text(x,y+3,profile["id"],3.5,bold=True,width=28)
    page.ruler(22,55)
    page.text(100,54,f"Survey extent   E {x0:.3f} to {x1:.3f}    N {y0:.3f} to {y1:.3f}",3.4,width=200)
    item = report["designs"][design.identifier]
    totals = item["quantities"]
    page.text(317,249,"EARTHWORKS",4.5,bold=True)
    page.legend(317,236)
    measures = [("Plan area",totals["plan_m2"],"m²"),("Cut",totals["cut_m3"],"m³"),
                ("Fill",totals["fill_m3"],"m³"),("Net cut",totals["net_cut_m3"],"m³"),
                ("Max cut",totals["max_cut_m"],"m"),("Max fill",totals["max_fill_m"],"m")]
    for i,(title,value,unit) in enumerate(measures):
        y = 224-10*i
        page.text(317,y,title)
        page.text(402,y,f"{value:z,.3f} {unit}",3.8,bold=True,align="right",width=54)
    page.line([(317,167),(402,167)],"dimension",DIM)
    page.text(317,157,"ZONE",3.5,bold=True)
    page.text(377,157,"CUT",3.5,bold=True,align="right")
    page.text(402,157,"FILL",3.5,bold=True,align="right")
    entries = list(item["zones"].items())
    digits=2
    if "volume_rows" in item:
        digits=3
        entries = [(row["name"],row) for row in _rounded_rows(item["volume_rows"],totals)]
    for i,(zone,data) in enumerate(entries[:5]):
        y = 148-8*i
        page.text(317,y,zone.replace("_"," ").title(),3.3,width=33)
        for x,key in ((377,"cut_m3"),(402,"fill_m3")):
            page.text(x,y,f"{data[key]:z,.{digits}f}",3.3,align="right",width=23)
    if "volume_rows" in item:
        page.text(317,106,"Rounded rows reconcile to the totals.",3.2)
    if len(entries)>5:
        page.text(317,107,"First five zones. See report.json for all.",3.2)
    if item["kind"]=="pad" and len(entries)<=3:
        page.text(317,122,f'First point level   {item["elevation_m"]:.4f} m',3.6,bold=True,width=84)
        east,north=item["grade"]
        page.text(317,114,f'Grade E {100*east:+.3f}%    N {100*north:+.3f}%',3.3,width=84)
        if "fixed_area_net_sensitivity_m3" in item:
            page.text(317,106,f'Fixed-area test   ±{item["fixed_area_net_sensitivity_m3"]:.3f} m³',3.3,width=84)
    page.line([(317,101),(402,101)],"dimension",DIM)
    page.text(317,91,"BASIS",3.5,bold=True)
    page.text(317,82,"Volumes in place. No bulk adjustment.",3.3)
    if item["kind"]=="site":
        page.text(317,74,f'Platform level   {item["elevation_m"]:.4f} m',3.3)
        error=terrain.uncertainty
        message=f"Ground uncertainty   {error:g} m" if error is not None else "Unknown ground uncertainty."
        page.text(317,66,message,3.3)
    elif "level_change" in report:
        change=report["level_change"]
        page.text(317,74,change["from_datum"]+" to "+change["to_datum"],3.3)
        page.text(317,66,"Height changes in level-transfer.csv",3.3)
    else:
        page.text(317,74,"Verify breaklines, levels and tie-ins.",3.3)
        page.text(317,66,"Ground faces   "+str(len(item["ground_faces"])),3.3)
    page.text(317,55,report["frame"]["source"],3.3,width=84)
    c.showPage()


def _road_sheet(c,report,code,key,road):
    """Station ordinate diagram of the same chords used in the surface."""
    length=road["plan_length_m"]
    pieces=road["centre_profile"]
    values=[z for p in pieces for z in p["ground_m"]+p["proposed_m"]]
    lo,hi=min(values),max(values)
    horizontal=_nice(max(1,length*1000/259))
    vertical=_nice(max(1,(hi-lo)*1000/85,horizontal/25))
    page=_Sheet(c,report,"A3",code,"ACCESS PROFILE   /   "+key,horizontal)
    page.line([(302,42),(302,262)])
    page.text(20,251,"Horizontal 1:"+f"{horizontal:g}    /    Vertical 1:{vertical:g}    /    "
              "Dashed ground and solid proposed centreline",3.6,bold=True)
    page.text(20,242,"Ground follows the exported chords. Stations follow the horizontal arcs.",3.5)
    def x(s):
        return 162+(s-length/2)*1000/horizontal
    def y(z):
        return 180+(z-(lo+hi)/2)*1000/vertical
    bottom,top=132,228
    for z in _ticks((lo+hi)/2-48*vertical/1000,(lo+hi)/2+48*vertical/1000,_nice(vertical*14/1000)):
        page.line([(x(0),y(z)),(x(length),y(z))],"grid",DIM,True)
        page.text(x(0)-2,y(z)-1,f"{z:g}",3.2,align="right",width=19)
    for s in _ticks(0,length,_nice(horizontal*24/1000)):
        page.line([(x(s),bottom),(x(s),top)],"grid",DIM,True)
        page.text(x(s),bottom-6,f"{s:g}",3.2,align="centre",width=21)
    for name,style,colour,dash in (("ground_m","edge",DIM,True),("proposed_m","cut",INK,False)):
        trace=[(x(p["stations_m"][0]),y(p[name][0])) for p in pieces]
        trace.append((x(length),y(pieces[-1][name][-1])))
        page.line(trace,style,colour,dash)
    page.frame(x(0),bottom,x(length),top)
    page.line([(18,117),(294,117)],"dimension",DIM)
    page.text(19,107,"STATIONS   /   CENTRE",3.6,bold=True)
    page.text(294,107,"m    /    Positive difference is cut",3.3,align="right")
    for i,name in enumerate(("Station","Current","Design","Difference","Grade")):
        page.text(19,97-i*8,name,3.5,bold=True)
    rows=road["stations"]
    n=min(len(rows),9)
    for i in range(n):
        s=rows[round(i*(len(rows)-1)/(n-1))]
        col=67+i*226/(n-1)
        vals=(s["chainage_m"],s["ground_m"][1],s["left_centre_right_m"][1][2],s["centre_cut_m"])
        for j,v in enumerate(vals):
            page.text(col,97-j*8,f"{v:z,.3f}",3.3,align="right",width=23)
        page.text(col,65,f'{s["grade"]:z.2%}',3.3,align="right",width=23)
    page.text(19,51,f"Selected {n} of {len(rows)} positions. See the station file for all three offsets.",
              3.5,width=270)
    page.text(309,249,"ROAD GEOMETRY",4.2,bold=True)
    data=(("Plan length",f'{length:.3f} m'),("Slope length",f'{road["centreline_length_m"]:.3f} m'),
          ("Strip width",f'{road["width_m"]:g} m'),("Crossfall to left",f'{road["crossfall"]:.2%}'),
          ("Max |grade|",f'{road["max_abs_grade"]:.2%}'),
          ("Outer chord gap",f'{1000*road["max_outer_chord_error_m"]:.2f} mm'),
          ("Vertical chord gap",f'{1000*road["max_profile_chord_error_m"]:.2f} mm'))
    for i,(label,value) in enumerate(data):
        y0=238-i*9
        page.text(309,y0,label,3.5)
        page.text(402,y0,value,3.5,align="right",bold=True,width=51)
    page.line([(309,176),(402,176)],"dimension",DIM)
    page.text(309,166,"CIRCULAR ARCS   /   m",3.6,bold=True)
    for xp,title in ((327,"Turn"),(351,"Radius"),(376,"Start"),(402,"End")):
        page.text(xp,157,title,3.3,align="right",bold=True)
    arcs=[leg for leg in road["horizontal"] if leg["kind"]=="arc"]
    if not arcs:
        page.text(309,148,"Straight alignment",3.5)
    for i,arc in enumerate(arcs[:6]):
        y0=148-i*8
        page.text(327,y0,arc["turn"].title(),3.4,align="right")
        for xp,k in ((351,"radius_m"),(376,"start_m"),(402,"end_m")):
            page.text(xp,y0,f"{arc[k]:.3f}",3.4,align="right",width=23)
    if len(arcs)>6:
        page.text(309,99,"First six arcs. See report.json for all.",3.2)
    page.line([(309,94),(402,94)],"dimension",DIM)
    page.text(309,84,"REVIEW",3.6,bold=True)
    page.text(309,76,road["source"],3.3,width=92)
    checks=road["checks"]
    if checks:
        page.text(309,68,"Grade or end limits exceeded" if any(checks.values())
                  else "No supplied limit exceeded",3.3,bold=True)
    else:
        page.text(309,68,"No grade or end limits supplied",3.3,bold=True)
    page.text(309,60,"Check sight distance, vehicle paths and",3.3)
    page.text(309,53,"terrain control before design use.",3.3)
    c.showPage()


def _profile(c,report,record,code):
    scale = record["scale"]
    page = _Sheet(c,report,record["paper"],code,"SECTION   /   "+record["id"],scale)
    width,height = page.w,page.h
    k = 1000/scale
    x0 = (width-record["plotted_length_mm"])/2
    z0,z1 = record["min_level_m"],record["max_level_m"]
    length = record["length_m"]
    bottom,top = 126,height-54
    segments = record["segments"]
    def panel(low,high,vertical):
        centre = (low+high)/2
        vz = 1000/vertical
        def project(s,z):
            return x0+k*s,centre+vz*(z-(z0+z1)/2)
        step = _nice((high-low)/vz/(3 if high-low<90 else 6))
        for z in _ticks((low-centre)/vz+(z0+z1)/2,(high-centre)/vz+(z0+z1)/2,step):
            a,b = project(0,z),project(length,z)
            page.line([a,b],"grid",FILL)
            page.text(a[0]-3,a[1]-1.2,f"{z:.3f}",3.5,align="right")
        step = _nice(32/k)
        stations = [s for s in _ticks(0,length,step) if (length-s)*k>22]+[length]
        for s in stations:
            x = project(s,z0)[0]
            page.line([(x,low),(x,high)],"grid",FILL)
            page.text(x,low-6,f"{s:g}",3.7,align="centre")
        for s in segments:
            left,right = s["start_m"],s["end_m"]
            ga,gb = s["ground_m"]
            ground = [project(left,ga),project(right,gb)]
            if s["proposed_m"]:
                da,db = s["proposed_m"]
                design = [project(left,da),project(right,db)]
                if abs(ga+gb-da-db)>1e-9:
                    page.shade(ground+design[::-1],ga+gb>da+db)
                page.line(design,"cut")
            page.line(ground,"edge",DIM,True)
        page.line([(x0,low),(x0+k*length,low)],"edge")
    page.legend(width-95,height-48)
    page.text(20,height-46,f"SECTION   /   1:{scale} both axes    /    Ground dashed    /    Proposal solid",
              3.6,bold=True)
    detail=record["detail_vertical_scale"]
    if detail is None:
        panel(bottom,top,scale)
    else:
        middle=(bottom+top)/2
        panel(middle+16,top,scale)
        page.line([(10,middle+5),(width-10,middle+5)],"dimension",DIM)
        page.text(20,middle-3,
                  f"VERTICAL DETAIL   /   Horizontal 1:{scale}    /    Vertical 1:{detail}    /    Heights enlarged {scale/detail:g} times",
                  3.6,bold=True)
        panel(bottom,middle-9,detail)
    page.text(width/2,bottom-14,"Chainage (m)",3.6,align="centre")
    page.line([(10,105),(width-10,105)])
    page.text(19,94,"PROFILE DATA",4.3,bold=True)
    page.text(19,84,"Design   "+(record["design"] or "Existing only"),3.6,width=110)
    for i,key in enumerate(("start_xy","end_xy")):
        x,y = record[key]
        page.text(19,75-i*8,f"{('Start','End')[i]}    E {x:.3f}    N {y:.3f}",3.5)
    page.ruler(19,54)
    page.text(143,94,"SECTION AREAS",4.3,bold=True)
    for i,field in enumerate(("cut_m2","fill_m2")):
        value = record[field]
        page.text(143,84-9*i,("Cut    ","Fill    ")[i]+("n/a" if value is None else f"{value:.4f} m²"),3.8)
    page.text(143,65,f"Horizontal run   {length:.3f} m")
    page.text(143,55,"No volume inferred from this section.",3.2)
    page.text(240,94,"LEVELS AT SELECTED BREAKS",4.3,bold=True)
    count = min(1+len(segments),int((width-283)//22))
    for i,msg in enumerate(("Station","Ground","Design")):
        page.text(240,84-9*i,msg,3.6,bold=True)
    samples = [(s["start_m"],s["ground_m"][0],s["proposed_m"][0] if s["proposed_m"] else None) for s in segments]
    end = segments[-1]
    samples.append((length,end["ground_m"][-1],end["proposed_m"][-1] if end["proposed_m"] else None))
    for i in range(count):
        sample = samples[round(i*(len(samples)-1)/(count-1))]
        for j,value in enumerate(sample):
            page.text(277+22*i,84-9*j,"-" if value is None else f"{value:.3f}",3.4,align="right",width=21)
    page.text(240,55,"Full station and face references appear in the section CSV.",3.2)
    c.showPage()


def _wall(canvas,report,record,code):
    """Render a single vertical pile, two levels and a tie in section coordinates."""
    scale=record["scale"]
    page=_Sheet(canvas,report,record["paper"],code,"RETAINING WALL   /   "+record["id"],scale)
    divider=page.w-138
    k=1000/scale
    x0,z0,x1,z1=record["bounds_m"]
    g=record["geometry"]
    side=record["observed"]["side"]
    def point(p):
        return ((10+divider)/2+k*(p[0]-(x0+x1)/2),
                (116+page.h-72)/2+k*(p[1]-(z0+z1)/2))
    upper,lower,pile,tie=[list(map(point,g[key])) for key in ("upper","lower","pile","tie")]
    x=point([0,0])[0]
    high,low,tip=upper[0][1],lower[0][1],pile[0][1]
    angle=record["measurements"]["dip"]["value"]
    length=record["measurements"]["tie"]["value"]
    marks=record["measurements"]
    page.line([(divider,42),(divider,page.h-35)])
    page.text(19,page.h-49,"SECTION   /   Dimensions in metres    /    Levels in project datum",4,bold=True)
    page.line([(10,89),(divider,89)],"dimension",DIM)
    page.text(19,78,"LEVEL SOURCE",3.6,bold=True)
    page.text(19,69,record["level_source"],3.5,width=divider-34)
    page.text(19,57,"Ground lines have symbolic extents. Verify levels and all sketch dimensions.",3.4,
              width=divider-115)
    page.ruler(divider-82,58)
    # The hatch denotes retained material, with no implied ground type or rock level.
    page.shade([*upper,(upper[1][0],low),(upper[0][0],low)],True)
    page.line(upper,"cut")
    page.line(lower,"cut")
    page.line([(upper[0][0],low),(upper[1][0],low)],"dimension",DIM,True)
    page.shade(pile,False)
    page.line([*pile,pile[0]],"cut")
    page.line([(x,tip-3),(x,high+7)],"dimension",DIM,True)
    page.line(tie,"cut")
    canvas.setFillColor(HexColor(INK))
    for pt in tie:
        canvas.circle(*pt,1.4,stroke=0,fill=1)
    for line,key in ((upper,"upper_level_m"),(lower,"lower_level_m")):
        page.text((line[0][0]+line[1][0])/2,line[0][1]+4,
                  f"RL {record[key]:.3f}",3.6,bold=True,align="centre")

    def dimension(start,end,base,indent,caption):
        xx=base+indent*13
        page.line([(xx,start),(xx,end)],"dimension",DIM)
        for y in (start,end):
            page.line([(base,y),(xx+indent*2,y)],"dimension",DIM)
            page.line([(xx-1.5,y-1.5),(xx+1.5,y+1.5)],"edge",DIM)
        page.text(xx+indent*3,(start+end)/2-1,caption,3.5,bold=True,
                  align="right" if indent<0 else "left")
    dimension(low,high,lower[1][0],-side,f"Height {marks['height']['value']:.3f}")
    dimension(tip,low,lower[1][0],-side,f"Embed {marks['embed']['value']:.3f}")
    dimension(tie[0][1],high,upper[1][0],side,f"Drop {marks['drop']['value']:.3f}")
    for ordinate in (high,tip):
        page.line([(lower[1][0],ordinate),(lower[0][0]-side*1.5,ordinate)],"dimension",DIM)
    page.line([(upper[0][0],tie[0][1]),(upper[1][0],tie[0][1])],"dimension",DIM,True)
    page.line([(pile[0][0],tip-9),(pile[1][0],tip-9)],"dimension",DIM)
    for u,v in pile[:2]:
        page.line([(u,v),(u,v-11)],"dimension",DIM)
        page.line([(u-1.5,v-10.5),(u+1.5,v-7.5)],"edge",DIM)
    page.text(x,tip-17,f"Pile Ø {marks['pile']['value']:.3f}",3.6,bold=True,align="centre")
    # Dip references the horizontal through the tie head.
    first,last=tie
    radius=min(length*k*.25,22)
    reference=[(first[0]+side*s,first[1]) for s in (0,radius+12)]
    page.line(reference,"dimension",DIM,True)
    arc=[(first[0]+side*radius*cos(radians(angle*i/24)),
          first[1]-radius*sin(radians(angle*i/24))) for i in range(25)]
    page.line(arc,"edge",DIM)
    page.text(reference[-1][0]+side*2,first[1]+1,f"{angle:g}°",3.7,bold=True,halo=True,
              align="left" if side==1 else "right")
    canvas.saveState()
    canvas.translate((first[0]+last[0])/2,(first[1]+last[1])/2)
    canvas.rotate(-side*angle)
    page.text(0,-7,f"Tie {length:.3f} m",4,bold=True,align="centre",halo=True)
    canvas.restoreState()

    left=divider+8
    right=page.w-18
    y=page.h-49
    page.text(left,y,"SOURCE MEASUREMENTS",4.2,bold=True)
    page.text(left,y-10,"Dimension",3.4,bold=True)
    page.text(right-36,y-10,"Value",3.4,bold=True,align="right")
    page.text(right,y-10,"Source",3.4,bold=True,align="right")
    for i,key in enumerate(("height","embed","pile","drop","tie","dip","level")):
        mark=marks[key]
        line=y-20-i*10
        title={"level":"Low RL","tie":"Tie length","dip":"Dip below horizontal",
               "pile":"Pile diameter"}.get(key,key.title())
        page.text(left,line,title)
        page.text(right-36,line,f"{mark['value']:.3f} {mark['unit']}",3.5,bold=True,align="right")
        origin=f"OCR {mark['score']:.0f}" if mark['method']=="OCR" else "Review"
        page.text(right,line,origin,3.5,align="right")
    page.line([(left,y-86),(right,y-86)],"dimension",DIM)
    page.text(left,y-97,"SKETCH CHECK",3.8,bold=True)
    page.text(left,y-107,f"Observed dip   {record['observed']['dip_deg']:.2f}°")
    page.text(left,y-117,"Retained side   "+("right" if side==1 else "left"))
    page.text(left,y-127,"Image SHA-256   "+record["sketch_sha256"][:20])
    page.text(left,y-137,"See report.json for source boxes and corrections.",3.4)
    if page.h>=420:
        sketch=report["sketch_observations"][record["id"]]
        w,h=sketch["pixels"]
        visible=[[(u*w,v*h) for u,v in line] for line in sketch["geometry"].values()]
        a,b,c,d=bounds([p for line in visible for p in line])
        ratio=min((right-left-8)/(c-a),68/(d-b))
        page.line([(left,y-149),(right,y-149)],"dimension",DIM)
        page.text(left,y-160,"OBSERVED STROKES   /   Unscaled",3.8,bold=True)
        for segment in visible:
            page.line([((left+right)/2+ratio*(u-(a+c)/2),y-202-ratio*(v-(b+d)/2))
                       for u,v in segment],"cut",DIM)
        page.text(left,y-246,"Printed notes establish the final dimensions.",3.4)
        page.text(left,y-256,"The tie starts on the pile centreline.",3.4)
    page.line([(left,89),(right,89)],"dimension",DIM)
    page.text(left,78,"REVIEW REQUIRED",3.7,bold=True)
    page.text(left,68,"Confirm ground conditions and anchor details.",3.4)
    page.text(left,58,"No structural or stability check on this sheet.",3.4)
    canvas.showPage()


def _photo(canvas,report,terrain,photo,preview):
    record=report["orthophoto"]
    corners=record["image_corners_xy_m"]
    x0,y0,x1,y1=bounds(corners)
    scale=_nice(max(1,(x1-x0)*1000/254,(y1-y0)*1000/173))
    factor=1000/scale
    def plan(p):
        return 151+factor*(p[0]-(x0+x1)/2),246+factor*(p[1]-(y0+y1)/2)
    page=_Sheet(canvas,report,"A2","CI-001","SURVEY IMAGE   /   REGISTRATION CHECK",scale)
    page.line([(297,42),(297,385)])
    page.line([(10,134),(584,134)])
    page.text(19,370,"IMAGE PLAN",5.2,bold=True)
    page.text(19,360,"Grid north up    /    Measured boundary solid    /    Ground contours dashed",3.5)
    page.text(306,370,"TERRAIN VIEW   /   Unscaled",5.2,bold=True)
    page.text(306,360,"Same image on the measured ground faces    /    No vertical enlargement",3.5)
    grid=RasterMap.read(record["world"],record["image"]["pixels"])
    a,d,b,e,_,_=grid.world
    # The world map starts at a pixel centre, top left. PDF images start at the bottom left edge.
    start=plan(grid.grid(-.5,grid.height-.5))
    canvas.saveState()
    canvas.transform(a*grid.width*factor,d*grid.width*factor,-b*grid.height*factor,
                     -e*grid.height*factor,*start)
    canvas.drawImage(ImageReader(BytesIO(photo)),0,0,width=1,height=1)
    canvas.restoreState()
    for contour in report.get("contours",[]):
        for line in contour["lines"]:
            page.line(list(map(plan,line)),"dimension",INK,True)
    for a,b,outer in _boundaries(terrain,["ground"]*len(terrain.faces)):
        if outer:
            page.line([plan(a),plan(b)],"edge")
    controls=record["controls"]
    for row in controls["points"]:
        u,v=plan(row["expected_xy"])
        page.line([(u-2.4,v),(u+2.4,v)],"cut")
        page.line([(u,v-2.4),(u,v+2.4)],"cut")
        page.line([(u-2,v),(u+2,v)],"edge",PAPER)
        page.line([(u,v-2),(u,v+2)],"edge",PAPER)
    page.ruler(19,146)
    page.text(95,145,f"Measured TIN   {record['vertices']} points    /    {record['faces']} triangles",3.5)
    if preview is not None:
        canvas.drawImage(ImageReader(BytesIO(preview)),307,156,width=267,height=267*760/1160)
    else:
        msg=report["exchange"]["orthophoto"].get("preview_unavailable","Review the model in terrain.glb")
        page.text(306,240,msg,4.2,width=264)
    page.text(306,145,"The image supplies colour only. Check surface levels against independent survey points.",3.5)
    page.text(19,121,"IMAGE CONTROLS",4.4,bold=True)
    labels=(("Mark",19),("Column",88),("Row",126),("Easting",183),("Northing",240),("Error (mm)",284))
    for text,x in labels:
        page.text(x,109,text,3.6,bold=True,align="left" if x==19 else "right")
    for i,row in enumerate(controls["points"][:4]):
        y=99-i*10
        page.text(19,y,row["id"],3.6,width=39)
        for value,(_,x) in zip([*row["pixel"],*row["expected_xy"],1000*row["error_m"]],labels[1:]):
            page.text(x,y,f"{value:.3f}",3.6,align="right")
    page.text(19,55,f"First {min(4,len(controls['points']))} of {len(controls['points'])} controls. "
              f"Maximum residual {controls['maximum_m']*1000:.3f} mm. "
              f"Project limit {controls['tolerance_m']*1000:.3f} mm.",3.6)
    page.text(306,121,"SOURCE AND PLACEMENT",4.4,bold=True)
    page.text(306,109,record["source"],3.6,width=263)
    page.text(306,99,"Image SHA-256   "+record["image"]["source_sha256"],3.5)
    page.text(306,89,f"Raster   {grid.width} × {grid.height} pixels    /    Pixel coordinates start at the first centre.",3.6)
    page.text(306,79,"Survey source   "+report["frame"]["source"],3.6,width=263)
    page.text(306,69,"Model origin in metres   "+"    ".join(f"{v:.4f}" for v in record["origin_m"]),3.6)
    page.text(306,55,"Confirm the capture date, control positions and the right to use the image.",3.6,bold=True)
    canvas.showPage()


def _site_plan(page,site,focus,parts,project):
    """Plan of the chosen case. One model metre always has the same paper length."""
    page.text(19,371,"SITE   /   "+focus["id"],4.7,bold=True,width=185)
    page.text(211,371,"Grid north up. Verify the parcel and levels.",3.6,width=111)
    page.text(329,373,"N",4,bold=True,align="centre")
    page.line([(329,362),(329,371),(327,367),(331,367),(329,371)])
    def shape(ring):
        return list(map(project,ring))
    def perimeter(ring,style="edge",dash=False):
        pts=shape(ring)
        page.line([*pts,pts[0]],style,DIM if dash else INK,dash)
    # Draw all disjoint fragments with one fill operation, without internal lines.
    if site["envelope"]["plan"]:
        path=page.c.beginPath()
        for poly in site["envelope"]["plan"]:
            start,*rest=shape(poly)
            path.moveTo(*start)
            for pt in rest:
                path.lineTo(*pt)
            path.close()
        page.c.setFillColor(HexColor(FILL))
        page.c.drawPath(path,fill=1,stroke=0)
    for part in parts:
        for ring in (part["boundary"],*part.get("holes",[])):
            perimeter(ring)
    for block in site["baseline"]["buildings"]:
        if block["id"] in focus["removed"]:
            perimeter(block["footprint"],"dimension",True)
    labels=[]
    critical=[]
    for j,block in enumerate(focus["buildings"],1):
        ring=block["footprint"]
        outline=shape(ring)
        page.c.setFillColor(HexColor(PAPER))
        page.c.drawPath(page.path(outline,True),fill=1,stroke=0)
        for zone in block.get("height_breach",{}).get("zones",[]):
            page.shade(shape(zone["limit_m"]),True)
        perimeter(ring,"cut")
        if block.get("height_excess_m",0)>1e-8:
            critical.append(project(block["critical_xy"]))
        a,b,u,v=bounds(outline)
        x,y=sum(p[0] for p in outline)/len(ring),sum(p[1] for p in outline)/len(ring)
        if min(u-a,v-b)>=10 and not any(abs(x-i)<12 and abs(y-k)<8 for i,k,_ in labels):
            labels.append((x,y,j))
    for x,y,j in labels:
        if any(abs(x-i)<9 and abs(y-k)<6 for i,k in critical):
            y+=7
        page.text(x,y-1.6,str(j),4.2,bold=True,align="centre",halo=True)
    for x,y in critical:
        for sign in (-1,1):
            page.line([(x-2,y+sign*2),(x+2,y-sign*2)],"cut")
    page.ruler(20,172)
    for x,kind,legend in [(84,"zone","After limits"),(133,"building","Block"),(174,"old","Removed"),
                          (222,"height","Above limit"),(281,"cross","Critical point")]:
        if kind=="cross":
            for sign in (-1,1):
                page.line([(x+2,172+sign*2),(x+6,172-sign*2)],"cut")
        elif kind=="old":
            page.line([(x,172),(x+9,172)],"dimension",DIM,True)
        elif kind=="building":
            page.line([(x,172),(x+9,172)],"cut")
        else:
            page.shade([(x,169),(x+9,169),(x+9,175),(x,175)],kind=="height")
            page.frame(x,169,x+9,175)
        page.text(x+12,171,legend,3.45)


def _site_checks(page,site,focus):
    parcel=site["parcel"]
    limits=site["rules"]
    envelope=site["envelope"]
    page.text(354,371,"PROJECT LIMITS   /   "+site["jurisdiction"],4.7,bold=True,width=215)
    page.text(354,360,f"Parcel   {parcel['id']}    /    Zone   {parcel['zone']}",3.8,width=215)
    page.text(354,350,f"Rule   {limits['id']}    /    Revision   {limits['revision']}    /    {limits['as_of']}",
              3.8,width=215)
    page.text(354,340,limits["source"],3.5,width=215)
    far=limits.get("max_floor_area_ratio")
    values=[("Parcel area",f"{parcel['area_m2']:,.2f} m²"),("After limits",f"{envelope['allowed_area_m2']:,.2f} m²"),
            ("Max height",f"{limits['max_height_m']:.2f} m"),("Coverage cap",f"{limits['coverage_ratio']:.2%}"),
            ("Exclusion",f"{envelope['exclusion_m2']:,.2f} m²"),("Max floor ratio",f"{far:.3f}" if far is not None else "-")]
    for i,(title,value) in enumerate(values):
        x,y=354+75*(i%3),327-19*(i//3)
        page.text(x,y,title,3.4,colour=DIM)
        page.text(x,y-8,value,4.7,bold=True,width=64)
    page.line([(346,290),(584,290)],"dimension",DIM)
    for x,caption in [(354,"No."),(370,"BLOCK"),(459,"STOREYS"),(500,"ROOF m"),(538,"LIMIT m"),(574,"OVER m")]:
        page.text(x,279,caption,3.5,bold=True,align="left" if x<430 else "right")
    blocks=focus["buildings"]
    for j,block in enumerate(blocks[:8]):
        y=269-9*j
        page.text(354,y,j+1,3.6)
        page.text(370,y,block["id"],3.6,width=56)
        page.text(459,y,block["storeys"],3.7,align="right")
        for x,key in [(500,"roof_m"),(538,"roof_limit_m"),(574,"height_excess_m")]:
            value=f"{block[key]:,.3f}" if key in block else "-"
            page.text(x,y,value,3.7,align="right",width=31,bold=(x==574 and block.get(key,0)>1e-8))
    if len(blocks)>8:
        page.text(354,196,f"First 8 of {len(blocks)} blocks. Full list in report.json.",3.4)
    if not blocks:
        page.text(354,260,"No blocks in this case.",3.6)
    search=next((s for s in site["layout_searches"] if s["id"]==focus["id"]),None)
    if search:
        line=(f"Grid search   {search['status']}    /    {search['eligible_count']} eligible variants of "
              f"{search['candidate_count']}    /    {search['nodes']} nodes")
        detail=(f"Additional units   {search['additional_units']} estimated    /    "
                f"Eligible upper bound   {search['upper_bound_additional_units']}    /    "
                f"Minimum gap   {search['basis']['gap_m']:.2f} m")
    else:
        excess=[b for b in blocks if b.get("height_excess_m",0)>1e-8]
        if excess:
            worst=max(excess,key=lambda b:b["height_excess_m"])
            zone=worst["height_breach"]
            affected=zone["affected_storeys"]
            levels="roof allowance only"
            if affected:
                levels=f"storey {affected[0]}" if len(affected)==1 else f"storeys {affected[0]} to {affected[-1]}"
            line=(f"Height excess   {worst['id']}    /    {zone['plan_m2']:,.2f} m² in plan    /    "
                  f"{zone['volume_m3']:,.2f} m³    /    {levels}")
        else:
            line="The lowest terrain limit controls each flat roof."
        detail="The hatched area uses vertical limits only. Check all affected storeys in report.json."
    page.text(354,181,line,3.7,bold=True,width=219)
    page.text(354,170,detail,3.5,width=219)


def _site_compare(page,site,rows,focus,index,total):
    basis=site["basis"]
    page.text(19,147,f"OPTION COMPARISON   /   {index} OF {total}",4.7,bold=True)
    if basis:
        page.text(153,147,f"Rates   {basis['as_of']}   /   {basis['source']}",3.6,width=287)
    page.text(574,147,"Estimates only. Review all criteria.",3.6,bold=True,align="right")
    currency=basis["currency"] if basis else "COST"
    headers=[(19,"OPTION"),(117,"GROSS m²"),(156,"COVER"),(193,"RATIO"),(230,"UNITS"),
             (276,"NEW m²"),(321,"REMOVE m²"),(380,currency),(418,"SHIFTS"),(465,"FINISH"),(477,"FLAGS")]
    for x,caption in headers:
        page.text(x,135,caption,3.5,bold=True,align="left" if x in (19,477) else "right")
    page.line([(19,132),(574,132)],"dimension",DIM)
    for i,row in enumerate(rows):
        y=124-8*i
        bold=row is focus
        cost=row.get("comparison",{})
        labels=[f"{row['gross_floor_m2']:,.2f}",f"{row['coverage_ratio']:.2%}",f"{row['floor_area_ratio']:.3f}",
                row.get("estimated_units","-"),f"{row['additional_floor_m2']:,.2f}",f"{row['demolished_m2']:,.2f}",
                f"{cost['total']:,.2f}" if cost else "-",cost.get("shifts","-"),cost.get("finish","-")]
        page.text(19,y,row["id"],3.7,bold=bold,width=60)
        for ((x,_),(previous,_),value) in zip(headers[1:],headers,labels):
            page.text(x,y,value,3.6,align="right",bold=bold,width=min(34,x-previous-4) if x==117 else x-previous-4)
        flags=row["flags"]
        label=(flags[0]+(f" (+{len(flags)-1})" if len(flags)>1 else "")) if flags else "None recorded"
        page.text(477,y,label,3.6,bold=bold,width=97)
    if any(not s["exhausted"] or s["unresolved_heights"] for s in site["layout_searches"]):
        message="Incomplete search. Check the bound and missing heights in report.json."
    elif site["best_option"]:
        message="Best evaluated option   "+site["best_option"]+"    /    "+site["objective"]
    else:
        message="No eligible option. Check the input, survey, zone and criteria."
    page.text(19,49,message,3.7,bold=True,width=340)
    note="a module fit" if "apartments" in site else "area allowances"
    page.text(574,49,f"Units use {note}. Confirm title, design and rules separately.",3.6,align="right")


def _site_pages(canvas,report):
    """One scaled view and up to nine comparison rows per A2 review sheet."""
    site=report["planning"]
    parcel=site["parcel"]
    parts=parcel.get("parts",[parcel])
    rows=[site["baseline"]]+list(site["options"])
    winner=next((r for r in rows if r["id"]==site["best_option"]),rows[0])
    def maximum(row):
        return max([0]+[b.get("height_excess_m",0) for b in row["buildings"]])
    partial=[r for r in rows if any(0<b.get("height_breach",{}).get("plan_m2",0)<b["footprint_m2"]-1e-7
                                     for b in r["buildings"])]
    worst=max(partial or rows,key=maximum)
    leaders=[winner]
    if worst is not winner and maximum(worst)>1e-8:
        leaders.append(worst)
    total=max(len(leaders),ceil(len(rows)/9))
    groups=[[r] for r in leaders]+[[] for i in range(total-len(leaders))]
    remaining=[r for r in rows if all(r is not v for v in leaders)]
    for row in remaining:
        min(groups,key=len).append(row)
    for index,group in enumerate(groups,1):
        focus=group[0]
        extent=[v for part in parts for v in part["boundary"]]
        for row in [site["baseline"],focus]:
            extent.extend(v for b in row["buildings"] for v in b["footprint"])
        x,y,u,v=bounds(extent)
        scale=_nice(max((u-x)*1000/290,(v-y)*1000/165,1))
        def project(p):
            return 178+(p[0]-x-(u-x)/2)*1000/scale,271+(p[1]-y-(v-y)/2)*1000/scale
        page=_Sheet(canvas,report,"A2",f"CP-{index:03d}","DEVELOPMENT STUDY   /   "+focus["id"],scale)
        page.line([(10,157),(584,157)])
        page.line([(346,157),(346,385)])
        _site_plan(page,site,focus,parts,project)
        _site_checks(page,site,focus)
        _site_compare(page,site,group,focus,index,total)
        canvas.showPage()
    return total


def _hydrograph(timeline):
    """Interior samples of the analytical solution. Retain all event boundaries."""
    limit=min(36,max(2,60000//len(timeline)))
    for row in timeline:
        start,dt=row["start_s"],row["duration_s"]
        h=row["slope_per_s"]*dt
        last=min(1.,12/h) if h else 1.
        n=min(limit,max(1,ceil(4*min(h,12))))
        for j in range(n):
            fraction=last*j/n
            transition=expm1(-h*fraction)/expm1(-h) if h else fraction
            q0,q1=row["initial_outflow_m3_s"],row["final_outflow_m3_s"]
            z0,z1=row["initial_level_m"],row["final_level_m"]
            yield (start+dt*fraction,q0+(q1-q0)*transition,z0+(z1-z0)*transition)
        if last<1:
            yield start+last*dt,q1,z1
    end=timeline[-1]
    yield end["end_s"],end["final_outflow_m3_s"],end["final_level_m"]


def _storm_axes(page,bottom,top,finish,axis_low,axis_high,title):
    left,right=53,354
    divisor,unit=(3600,"hours") if finish>86400 else (60,"minutes") if finish>=120 else (1,"seconds")
    def x(t):
        return left+(right-left)*t/finish
    def y(value):
        return bottom+(top-bottom)*(value-axis_low)/(axis_high-axis_low)
    step=_nice(finish/divisor/9)
    for tick in _ticks(0,finish/divisor,step):
        u=x(tick*divisor)
        page.line([(u,bottom),(u,top)],"grid",FILL)
        page.text(u,bottom-6,f"{tick:g}",3.5,align="centre",colour=DIM)
    for j in range(6):
        value=axis_low+(axis_high-axis_low)*j/5
        v=y(value)
        page.line([(left,v),(right,v)],"grid",FILL)
        page.text(left-3,v-1.4,f"{value:.7g}",3.6,align="right",colour=DIM,width=34)
    page.frame(left,bottom,right,top)
    page.text(left,top+7,title,4.1,bold=True)
    page.text(right,top+7,"Elapsed time in "+unit,3.6,align="right")
    return x,y


def _scheme_pages(c,report):
    """Comparison sheets share one calendar axis and one currency."""
    from datetime import date,timedelta
    study=report["schemes"]
    options=study["options"]
    start=date.fromisoformat(study["calendar"]["start"])
    end=max(date.fromisoformat(o["programme"]["finish"]) for o in options.values())
    span=(end-start).days+1
    left,right=430,575
    def day(i):
        return left+(right-left)*i/span
    n=0
    for key,item in options.items():
        plan=item["programme"]
        delta=item.get("difference")
        costs={r["activity"]:r for r in item["lines"]}
        batches=ceil(len(plan["tasks"])/13)
        for index in range(batches):
            n+=1
            title="SCHEME COMPARISON   /   "+key
            if batches>1:
                title+=f"    {index+1}/{batches}"
            sheet=_Sheet(c,report,"A2",f"CC-{n:03d}",title,None)
            cols=(19,157,291,455)
            summary=[("MEASURED COST   /   "+study["currency"],f'{item["total"]:,.2f}'),
                     ("CHANGE FROM "+study["baseline"].upper(),f'{delta["cost"]:+,.2f}' if delta else "Unavailable"),
                     ("FIRST AND LAST SHIFT",plan["first_shift"]+"   /   "+plan["finish"]),
                     ("FINISH CHANGE   /   DAYS",f'{delta["finish_calendar_days"]:+d}' if delta else "Unavailable")]
            for x,(name,value) in zip(cols,summary):
                sheet.text(x,372,name,3.8,bold=True,width=118,colour=DIM)
                sheet.text(x,359,value,6.4,bold=True,width=118)
            sheet.line([(10,351),(584,351)])
            sheet.line([(315,126),(315,351)])
            sheet.text(19,339,"MEASURED WORK",4.4,bold=True)
            sheet.text(306,339,"Price date   "+study["as_of"],3.7,align="right")
            sheet.text(323,339,"CREW PROGRAMME",4.4,bold=True)
            sheet.text(575,339,"Dark bars show zero float. Gaps show days without work.",3.5,align="right")
            for x,label,align in ((19,"Activity","left"),(116,"Measure","left"),(202,"Quantity","right"),
                                  (250,"Rate","right"),(306,"Line total","right"),(323,"Crew","left"),
                                  (407,"Shifts","right"),(423,"Float","right")):
                sheet.text(x,326,label,3.6,bold=True,align=align)
            sheet.line([(19,321),(306,321)],"dimension",DIM)
            sheet.line([(323,321),(575,321)],"dimension",DIM)
            tasks=plan["tasks"][index*13:(index+1)*13]
            step=max(1,int(_nice(span/5)))
            for i in range(0,span,step):
                d=start+timedelta(days=i)
                sheet.text(day(i),326,d.isoformat(),3.1,align="left" if i==0 else "centre")
                sheet.line([(day(i),320),(day(i),143)],"grid",DIM,True)
            gap=min(28,155/max(1,len(tasks)-1))
            for i,task in enumerate(tasks):
                y=311-i*gap
                if i:
                    sheet.line([(19,y+gap/2),(575,y+gap/2)],"grid",DIM,True)
                sheet.text(19,y,task["title"],3.7,bold=True,width=94)
                sheet.text(19,y-4.6,task["id"],3.1,width=94,colour=DIM)
                if task["hold"]:
                    sheet.text(116,y,"Hold",3.6)
                    sheet.text(306,y,"No cost",3.6,align="right")
                else:
                    row=costs[task["id"]]
                    sheet.text(116,y,row["rate_id"],3.5,width=40)
                    sheet.text(116,y-4.6,row["metric"],3.1,colour=DIM,width=40)
                    sheet.text(202,y,f'{row["quantity"]:,.3f} '+row["unit"],3.6,align="right",width=43)
                    sheet.text(250,y,f'{float(row["unit_cost"]):,.4f}',3.6,align="right",width=44)
                    sheet.text(306,y,f'{row["cost"]:,.2f}',3.7,align="right",width=54)
                sheet.text(323,y,task["crew"],3.6,width=60)
                if task["crew_links"]:
                    sheet.text(323,y-4.6,"After "+", ".join(task["crew_links"]),3.1,colour=DIM,width=60)
                if gap>=18:
                    sheet.text(323,y-9,task["start"]+"   /   "+task["end"],3.1,colour=DIM,width=68)
                for x,k in ((407,"duration"),(423,"float_days")):
                    sheet.text(x,y,task[k],3.5,align="right",width=15)
                colour=INK if task["critical"] else DIM
                c.setFillColor(HexColor(colour if task["critical"] else FILL))
                c.setStrokeColor(HexColor(colour))
                c.setLineWidth(LINE["grid"])
                c.setDash([])
                days=[(date.fromisoformat(d)-start).days for d in task["shifts"]]
                first=previous=days[0]
                for d in days[1:]+[None]:
                    if d!=previous+1:
                        c.rect(day(first),y-1.4,day(previous+1)-day(first),5.4,fill=1,stroke=1)
                        first=d
                    previous=d
            sheet.line([(19,143),(306,143)],"dimension",DIM)
            sheet.line([(323,143),(575,143)],"dimension",DIM)
            sheet.text(19,132,"Whole scheme   /   "+study["currency"],3.7,bold=True)
            sheet.text(306,132,f'{item["total"]:,.2f}',3.8,bold=True,align="right")
            sheet.text(323,132,f'{plan["crew_shifts"]} crew shifts   /   '
                       f'{plan["crew_delay_calendar_days"]} calendar days added by crew availability',3.6)
            sheet.line([(10,126),(584,126)])
            sheet.text(19,114,"TRADE",3.7,bold=True)
            sheet.text(215,114,"COST",3.7,bold=True,align="right")
            sheet.text(306,114,"CHANGE",3.7,bold=True,align="right")
            trade_cost=item["trade_cents"]
            differences=(delta or {}).get("trade_cents",{})
            entries=sorted(set(trade_cost)|set(differences))
            for i,trade in enumerate(entries[:6]):
                y=104-i*8
                sheet.text(19,y,trade,3.6,width=140)
                sheet.text(215,y,f'{trade_cost.get(trade,0)/100:,.2f}',3.6,align="right")
                amount=f'{differences[trade]/100:+,.2f}' if delta else "Unavailable"
                sheet.text(306,y,amount,3.6,align="right")
            if len(entries)>6:
                sheet.text(19,53,"First six trades. See the workbook for the full comparison.",3.3)
            sheet.text(323,114,"BASIS AND EXCLUSIONS",3.7,bold=True)
            sheet.text(323,104,study["source"],3.6,width=251)
            sheet.text(323,95,item["source"],3.6,width=251)
            sheet.text(323,85,"Included    "+", ".join(study["scope"]),3.6,width=251)
            sheet.text(323,76,"Excluded    "+", ".join(study["exclusions"]),3.6,width=251)
            sheet.text(323,64,"Check component sizes, scope, rates, access, holds and sequence before use.",3.5)
            sheet.text(323,54,"See report.json for all exclusions, exact costs and calendar exceptions.",3.5,bold=True)
            c.showPage()
    return n


def _catchment_sheet(c,report,terrain,record):
    """Full cell footprints, D8 arrows and one line per measured outlet path."""
    from .civil_watershed import Raster
    grid=Raster(record["grid"])
    scale=_nice(max(grid.width*grid.dx*1000/248,grid.height*grid.dy*1000/166,1))
    page=_Sheet(c,report,"A3","CD-001","DRAINAGE AREAS   /   EIGHT NEIGHBOURS",scale)
    page.line([(303,42),(303,262)])
    h,v=grid.dx*1000/scale,grid.dy*1000/scale
    size=min(h,v)
    x0,y0=163-grid.width*h/2,157-grid.height*v/2
    x1,y1=x0+h*grid.width,y0+v*grid.height
    arrays=record["raster"]
    counts=arrays["accumulated_cells"]
    levels=arrays["conditioned_m"]
    targets=arrays["downstream_index"]
    def at(k):
        i,j=grid.cell(k)
        return x0+h*(i+.5),y0+v*(j+.5)
    if size>=4:
        for k,z in enumerate(levels):
            x,y=at(k)
            cells=[(x-h/2,y-v/2),(x+h/2,y-v/2),(x+h/2,y+v/2),(x-h/2,y+v/2)]
            if counts[k]*grid.area>=record["stream_area_m2"]:
                page.shade(cells,False)
            if z>terrain.points[k][2]:
                page.shade(cells,True)
        for i in range(1,grid.width):
            page.line([(x0+i*h,y0),(x0+i*h,y1)],"grid",DIM)
        for j in range(1,grid.height):
            page.line([(x0,y0+j*v),(x1,y0+j*v)],"grid",DIM)
    page.frame(x0,y0,x1,y1)
    page.text(19,251,"Grid north up   /   Arrows point downstream   /   Bold paths meet the stream area limit.",3.4)
    page.text(19,244,"Top value is the routing level in m. Bottom value counts contributing cells, including this cell.",
              3.3,width=278)
    for i,k in enumerate(targets):
        if k is None:
            continue
        major=counts[i]*grid.area>=record["stream_area_m2"]
        if size<4:
            if major:
                page.line([at(i),at(k)],"edge",DIM)
            continue
        x,y=at(i)
        xx,yy=at(k)
        dx,dy=xx-x,yy-y
        length=sqrt(dx*dx+dy*dy)
        dx,dy=dx/length,dy/length
        a=min(8,size*.22)
        tip=x+dx*a,y+dy*a
        wing=min(2.2,.45*a)
        colour=INK if major else DIM
        page.line([(x-dx*a,y-dy*a),tip],"cut" if major else "edge",colour)
        page.line([(tip[0]-wing*(dx-.6*dy),tip[1]-wing*(dy+.6*dx)),tip,
                   (tip[0]-wing*(dx+.6*dy),tip[1]-wing*(dy-.6*dx))],"edge",colour)
    if size>=18:
        for i in range(grid.n):
            x,y=at(i)
            page.text(x,y+v*.33-1,f"{levels[i]:.2f}",3.3,align="centre",width=h-2,halo=True)
            page.text(x,y-v*.33-1,counts[i],3.4,bold=True,align="centre",width=h-2,halo=True)
    for row in record["outlets"].values():
        x,y=at(row["index"])
        if size>=7:
            page.text(x,y-1,"O"+str(row["code"]),3.6,bold=True,align="centre",width=h-1,halo=True)
        else:
            page.line([(x-1,y),(x+1,y)],"edge")
            page.line([(x,y-1),(x,y+1)],"edge")
    if size>=22:
        for i in range(grid.width):
            page.text(x0+(i+.5)*h,y0-5,f"{grid.x+i*grid.dx:.2f}",3.1,align="centre",width=h-1)
        for j in range(grid.height):
            page.text(x0-3,y0+(j+.5)*v-1,f"{grid.y+j*grid.dy:.2f}",3.1,align="right",width=22)
    page.ruler(19,54)
    note="Blue cells meet the stream limit. Hatching shows a level adjustment."
    if size<18:
        note="See watershed.csv for cell values. Fine grids show stream paths only."
    page.text(95,53,note,3.3,width=199)
    page.text(310,249,"DRAINAGE BASIS",4.2,bold=True)
    metrics=[("Grid",f"{grid.width} x {grid.height}"),("Cell area",f"{grid.area:,.2f} m²"),
             ("Total area",f'{record["raster_footprint_m2"]:,.2f} m²'),
             ("Unnamed exits",f'{record["unassigned_edge_area_m2"]:,.2f} m²'),
             ("Adjusted cells",str(record["adjusted_cells"])),("Maximum raise",f'{record["max_raise_m"]:.3f} m'),
             ("Stream area limit",f'{record["stream_area_m2"]:,.2f} m²')]
    for i,(key,value) in enumerate(metrics):
        page.text(310,238-9*i,key,3.5)
        page.text(402,238-9*i,value,3.5,align="right",bold=True,width=45)
    page.line([(310,176),(402,176)],"dimension",DIM)
    for x,key in ((310,"OUTLET"),(380,"AREA m²"),(402,"PATH m")):
        page.text(x,166,key,3.3,bold=True,align="left" if x==310 else "right")
    for i,(key,row) in enumerate(list(record["outlets"].items())[:6]):
        y=156-9*i
        page.text(310,y,"O"+str(row["code"])+"   "+key,3.5,width=40)
        page.text(380,y,f'{row["area_m2"]:,.2f}',3.4,align="right",width=26)
        page.text(402,y,f'{row["longest_path_m"]:,.2f}',3.4,align="right",width=20)
    if len(record["outlets"])>6:
        page.text(310,102,"First six outlets. See report.json.",3.3)
    page.line([(310,96),(402,96)],"dimension",DIM)
    page.text(310,86,"REVIEW",3.6,bold=True)
    page.text(310,77,"All perimeter cells drain out" if record["boundary"]=="perimeter"
              else "Only the named outlets drain out",3.4,bold=True)
    page.text(310,69,"Raise limit exceeded" if record["flags"] else "Within the stated raise limit",3.4)
    page.text(310,61,"Check culverts and offsite inflows.",3.4)
    page.text(310,53,record["source"],3.2,width=91)
    c.showPage()


def _storm_sheet(canvas,report,event,basin,name,code):
    page=_Sheet(canvas,report,"A2",code,"STORMWATER STORAGE   /   "+name,None)
    page.line([(371,42),(371,385)])
    peak=basin["peak_controlled_release_m3_s"]
    highest=max(event["peak_m3_s"],peak)
    finish=event["end_s"]
    x,flow=_storm_axes(page,228,352,finish,0,_nice(max(highest/5,1e-8))*5 if highest else 1,"FLOW   /   m³ per second")
    timeline=basin["timeline"]
    for item in timeline:
        if item["uncontained_m3"]>0:
            a,b=x(item["start_s"]),x(item["end_s"])
            top,base=flow(item["inflow_m3_s"]),flow(item["initial_outflow_m3_s"])
            page.shade([(a,base),(b,base),(b,top),(a,top)],True)
    inflow=[(x(t),flow(item["inflow_m3_s"])) for item in event["blocks"]
            for t in (item["start_s"],item["end_s"])]
    samples=list(_hydrograph(timeline))
    page.line(inflow,"edge",DIM,True)
    page.line([(x(t),flow(q)) for t,q,z in samples],"cut")
    page.text(53,215,"Dashed   Inflow      /      Solid   Controlled release      /      Hatched   Uncontained water",
              3.6)
    minimum=basin["rating"][0]["level_m"]
    rim=basin["rim_m"]
    limit=rim-basin["required_freeboard_m"]
    x,elevation=_storm_axes(page,71,186,finish,min(minimum,limit),rim,"WATER LEVEL   /   m")
    page.line([(x(0),elevation(limit)),(x(finish),elevation(limit))],"edge",DIM,True)
    page.line([(x(t),elevation(z)) for t,q,z in samples],"cut")
    page.text(53,56,"Dashed   Level for required freeboard      /      Solid   Basin level      /      Top frame   Rim",
              3.6)
    page.text(380,369,"EVENT AND RATING",4.7,bold=True)
    page.text(380,357,event["source"],3.6,width=192)
    page.text(380,348,basin["source"],3.6,width=192)
    basis=basin.get("terrain_storage")
    label="Survey storage" if basis else "Supplied storage"
    page.text(380,339,f"{label}    /    {len(basin['rating'])} rating levels    /    {len(timeline)} intervals",
              3.6,width=192)
    def field(y,title,value):
        page.text(380,y,title,3.8,width=91)
        page.text(575,y,value,4,bold=True,align="right",width=92)
    page.line([(371,330),(584,330)],"dimension",DIM)
    page.text(380,318,"PEAKS AND PROJECT LIMITS",4.5,bold=True)
    field(307,"Inflow",f"{event['peak_m3_s']:,.6f} m³/s")
    field(297,"Controlled release",f"{peak:,.6f} m³/s")
    field(287,"Maximum release criterion",f"{basin['max_release_m3_s']:,.6f} m³/s")
    field(277,"Time of peak storage",f"{basin['peak_at_s']:,.3f} s")
    field(267,"Peak level",f"{basin['peak_level_m']:,.4f} m")
    field(257,"Rim",f"{rim:,.4f} m")
    field(247,"Freeboard at peak",f"{basin['freeboard_at_peak_m']:,.4f} m")
    field(237,"Required freeboard",f"{basin['required_freeboard_m']:,.4f} m")
    field(227,"Peak storage",f"{basin['peak_storage_m3']:,.4f} m³")
    field(217,"Capacity at rim",f"{basin['capacity_m3']:,.4f} m³")
    page.line([(371,207),(584,207)],"dimension",DIM)
    page.text(380,195,"WATER BALANCE",4.5,bold=True)
    for i,(title,value) in enumerate([
        ("Initial water",basin["opening_storage_m3"]),("Total inflow",event["inflow_m3"]),
        ("Released",basin["release_m3"]),("Uncontained",basin["uncontained_m3"]),
        ("Remaining water",basin["closing_storage_m3"])]):
        field(183-10*i,title,f"{value:,.5f} m³")
    field(133,"Balance residual",f"{basin['volume_residual_m3']:.3g} m³")
    page.line([(371,124),(584,124)],"dimension",DIM)
    page.text(380,112,"REVIEW",4.5,bold=True)
    page.text(380,101,", ".join(basin["flags"]) or "No supplied limit exceeded.",4.1,bold=True,width=193)
    page.text(380,89,"Assumed level pool. Verify connected storage and the outlet rating.",3.6)
    page.text(380,80,"Water above the rim needs a separate downstream flow assessment.",3.6)
    page.text(380,71,"The model omits tailwater, seepage and evaporation.",3.6)
    if basis:
        page.text(380,58,f"Static volume interpolation bound   {basis['maximum_interpolation_bound_m3']:.6g} m³",3.6)
    else:
        page.text(380,58,"Verify the storage and flow values between the supplied levels.",3.6)
    canvas.showPage()


def _slip_sheet(canvas,report,record):
    best=record["lowest_computed_id"]
    trial=record["trials"][best]
    selected=record["lowest_trial_slices"]
    ground=record["profile"]
    water=record["material"].get("water",{}).get("profile",[])
    source=record["section"]["id"] if record["section"] else "SUPPLIED PROFILE"
    ranked=sorted(record["trials"].items(),key=lambda item:item[1]["factor_of_safety"])
    x0,y0,x1,y1=bounds(ground+water)
    all_arcs=[]
    for key,candidate in ranked:
        centre,level=candidate["centre_m"]
        radius=candidate["radius_m"]
        start,finish=candidate["span_m"]
        points=[]
        for i in range(81):
            x=start+(finish-start)*i/80
            z=level-sqrt(max(0,radius**2-(x-centre)**2))
            points.append((x,z))
            y0=min(y0,z)
        all_arcs.append(points)
    minimum=max((x1-x0)*1000/284,(y1-y0)*1000/132,1)
    multiple=10**floor(log10(minimum))
    scale=next(a*multiple for a in (1,1.25,1.5,2,2.5,4,5,7.5,10) if a*multiple>=minimum)
    page=_Sheet(canvas,report,"A2","CG-001","FINITE SLOPE STUDY   /   "+source,scale)
    page.line([(10,172),(584,172)])
    page.line([(370,172),(370,385)])
    xmid,ymid=(x0+x1)/2,(y0+y1)/2
    def x(t):
        return 196+(t-xmid)*1000/scale
    def y(t):
        return 277+(t-ymid)*1000/scale
    def project(poly):
        return [(x(a),y(b)) for a,b in poly]
    page.text(19,371,"SECTION   /   True vertical scale",4.6,bold=True)
    page.text(19,361,"Heavy lines   Ground and selected trial     /     Thin curves   Other trials     /     Dashed   Water",
              3.6)
    for tick in _ticks(x0,x1,_nice((x1-x0)/8)):
        page.line([(x(tick),205),(x(tick),348)],"grid",FILL)
        page.text(x(tick),198,f"{tick:g}",3.5,align="centre")
    for tick in _ticks(y0,y1,_nice((y1-y0)/5)):
        page.line([(44,y(tick)),(351,y(tick))],"grid",FILL)
        page.text(40,y(tick)-1.4,f"{tick:g}",3.5,align="right",width=22)
    for curve in all_arcs[1:]:
        page.line(project(curve),"dimension",DIM)
    top=[(selected[0]["start_m"],selected[0]["top_m"][0])]
    base=[(selected[0]["start_m"],selected[0]["base_m"][0])]
    for row in selected:
        top.append((row["end_m"],row["top_m"][1]))
        base.append((row["end_m"],row["base_m"][1]))
    page.shade(project(top+base[::-1]),False)
    stride=max(1,ceil(len(selected)/50))
    for i in range(1,len(selected),stride):
        page.line(project([top[i],base[i]]),"grid",DIM)
    page.line(project(base),"cut")
    page.line(project(ground),"cut")
    if water:
        page.line(project(water),"edge",DIM,True)
    page.ruler(21,182)
    spacing="All slice boundaries." if stride==1 else f"Vertical line every {stride} slices."
    page.text(91,181,"Station and elevation in metres. "+spacing,3.6)
    page.text(380,371,"LOWEST COMPUTED TRIAL   /   "+best,4.5,bold=True,width=192)
    page.text(380,359,record["source"],3.5,width=190)
    material=record["material"]
    values=[("Direction",record["direction"]+" station"),
            ("Centre",f"{trial['centre_m'][0]:,.3f}, {trial['centre_m'][1]:,.3f} m"),
            ("Radius",f"{trial['radius_m']:,.4f} m"),
            ("Factor of safety",f"{trial['factor_of_safety']:.6f}"),
            ("Absolute change on refinement",f"{trial['absolute_change']:.6g}"),
            ("Net driving moment",f"{trial['driving_moment_kNm_m']:,.3f} kNm/m"),
            ("Moment residual",f"{trial['moment_residual_kNm_m']:.3g} kNm/m"),
            ("Maximum vertical residual",f"{trial['max_vertical_residual_kN_m']:.3g} kN/m")]
    for i,(title,value) in enumerate(values):
        yy=346-10*i
        page.text(380,yy,title,3.8)
        page.text(575,yy,value,4,bold=True,align="right",width=91)
    page.line([(370,267),(584,267)],"dimension",DIM)
    page.text(380,254,"MATERIAL AND ACTIONS",4.5,bold=True)
    page.text(380,243,material["source"],3.6,width=191)
    page.text(380,233,f"Total unit weight   {material['unit_weight_kN_m3']:g} kN/m³"
              f"     /     Surcharge   {material['surcharge_kPa']:g} kPa",3.7,width=191)
    page.text(380,223,f"Cohesion   {material['cohesion_kPa']:g} kPa     /     Friction   {material['friction_deg']:g}°",
              3.7,width=191)
    page.text(380,213,"Water   "+(material["water"]["source"] if water else "Dry assumption"),3.7,width=191)
    summary=f"Flags on {len(record['flagged_trials'])} trials. Unresolved trials   {len(record['errors'])}"
    if not record["flagged_trials"] and not record["errors"]:
        summary="No flags in the supplied trials."
    page.text(380,198,summary,3.8,bold=True)
    page.text(380,184,"Static example. Check soil, water, seismic actions and other slip shapes.",3.6,width=190)
    page.text(19,160,"SIMPLIFIED BISHOP   /   ORDERED BY COMPUTED FACTOR",4.5,bold=True)
    page.text(574,160,f"First {min(9,len(ranked))} of {len(ranked)} calculated trials. Full results in report.json.",
              3.6,align="right")
    headings=[(19,"TRIAL"),(121,"CENTRE X"),(165,"CENTRE Z"),(209,"RADIUS"),(253,"START"),(297,"END"),
              (346,"AREA m²"),(380,"SLICES"),(422,"COARSE"),(466,"REFINED"),(482,"FLAGS")]
    for xloc,title in headings:
        page.text(xloc,147,title,3.5,bold=True,align="left" if xloc in (19,482) else "right")
    page.line([(19,144),(574,144)],"dimension",DIM)
    for i,(key,item) in enumerate(ranked[:9]):
        yy=135-9*i
        page.text(19,yy,key,3.7,width=57,bold=i==0)
        values=[*item["centre_m"],item["radius_m"],*item["span_m"],item["ground_area_m2"]]
        fields=[f"{v:,.3f}" for v in values]+[item["actual_slices"],f"{item['coarse_factor']:.6f}",
                                              f"{item['factor_of_safety']:.6f}"]
        for (xloc,_),value in zip(headings[1:],fields):
            page.text(xloc,yy,value,3.7,bold=i==0,align="right",width=39)
        page.text(482,yy,", ".join(item["flags"]) or "None recorded",3.6,width=92)
    page.text(19,49,"The minimum covers the supplied trials only. No design threshold or certification applies.",
              3.8,bold=True)
    canvas.showPage()


def sheets(report,terrain,designs,meshes,photo=None,preview=None):
    event=report.get("stormwater",{})
    slope=report.get("stability",{})
    require(terrain is not None or report.get("wall_sections") or report.get("planning")
            or event.get("basins") or slope.get("lowest_trial_slices") or report.get("schemes",{}).get("options")
            or report.get("penetrations",{}).get("checks") or report.get("rainwater")
            or "series" in report.get("hydraulics",{}) or report.get("survey_support")
            or report.get("traffic_network",{}).get("plans") or report.get("groundwater",{}).get("wells")
            or report.get("cadastre") or report.get("geoid",{}).get("points"),
            "Civil drawings require an available review or survey")
    buffer = BytesIO()
    canvas = Canvas(buffer,invariant=1)
    canvas.setTitle("Vouch | Civil review sheets")
    count = 0
    if "cadastre" in report:
        count+=1
        _csd_sheet(canvas,report,report["cadastre"])
    if report.get("geoid",{}).get("points"):
        count+=1
        _geoid_sheet(canvas,report,report["geoid"])
    if "survey_support" in report:
        count+=1
        _support_sheet(canvas,report,report["survey_support"])
    heads=report.get("groundwater")
    if heads and heads["wells"]:
        for i,tri in enumerate(list(heads["triangles"].values()) or [None],1):
            count+=1
            _head_sheet(canvas,report,heads,tri,i)
    for code,item in report["exchange"]["surfaces"].items():
        if code=="existing":
            continue
        count += 1
        _plan(canvas,report,terrain,designs[item["id"]],*meshes[code],f"C-{count:03d}")
    for i,item in enumerate(report["exchange"].get("alignments",{}).values(),1):
        choice=report["designs"][item["id"]]
        count+=1
        _road_sheet(canvas,report,f"CA-{i:03d}",item["id"],choice.get("access",choice))
    tracks=report.get("swept_path",{})
    for i,(key,run) in enumerate(tracks.get("vehicles",{}).items(),1):
        count+=1
        _sweep_sheet(canvas,report,tracks,key,run,i)
    for i,profile in enumerate(report.get("sections",{}).values(),1):
        count += 1
        _profile(canvas,report,profile,f"CS-{i:03d}")
    for i,section in enumerate(report.get("wall_sections",{}).values(),1):
        count += 1
        _wall(canvas,report,section,f"CW-{i:03d}")
    if photo is not None:
        count += 1
        _photo(canvas,report,terrain,photo,preview)
    if "planning" in report:
        count+=_site_pages(canvas,report)
        plates=report["planning"].get("apartments",{}).get("plates",[])
        for i,plate in enumerate(plates,1):
            count+=1
            _apartment_sheet(canvas,report,plate,f"CU-{i:03d}")
    if report.get("schemes",{}).get("options"):
        count+=_scheme_pages(canvas,report)
    for i,check in enumerate(report.get("penetrations",{}).get("checks",{}).values(),1):
        count+=1
        _penetration_sheet(canvas,report,check,f"CP-{i:03d}")
    for index,(key,plan) in enumerate(report.get("traffic_network",{}).get("plans",{}).items(),1):
        count+=1
        _traffic_sheet(canvas,report,key,plan,index)
    if "rainwater" in report:
        count+=1
        _rainwater_sheet(canvas,report,report["rainwater"])
    if "series" in report.get("hydraulics",{}):
        count+=1
        _network_sheet(canvas,report,report["hydraulics"])
    if "watershed" in report:
        count+=1
        _catchment_sheet(canvas,report,terrain,report["watershed"])
    for i,(key,basin) in enumerate(event.get("basins",{}).items(),1):
        count+=1
        _storm_sheet(canvas,report,event["event"],basin,key,f"CH-{i:03d}")
    if slope.get("lowest_trial_slices"):
        count+=1
        _slip_sheet(canvas,report,slope)
    require(count,"There are no valid civil sheets to draw")
    canvas.save()
    return buffer.getvalue()


def _pipe_plot(row):
    """Resolve a face projection and two vertical limits in host coordinates."""
    from math import atan2,degrees,hypot
    x,y,u,v=row["bounds_m"]
    a,b=row["ellipse_semiaxes_m"]
    angle=atan2(row["slope_uv"][1],row["slope_uv"][0])
    cs,sn=cos(angle),sin(angle)
    unit=[(cos(radians(deg)),sin(radians(deg))) for deg in range(0,361,3)]
    cap=[[(cx+a*i*cs-b*j*sn,cy+a*i*sn+b*j*cs) for i,j in unit]
         for cx,cy in row["centres_uv_m"]]
    if row["shape"]=="circle":
        border=[((x+u+(u-x)*i)/2,(y+v+(v-y)*j)/2) for i,j in unit]
        direction=row["radial_uv"]
        axis_title=f'RADIAL   {degrees(atan2(direction[1],direction[0])):+.1f} deg FROM U'
        origin=((x+u)/2,(y+v)/2)
        window=[(x-u)/2,(u-x)/2]
        # A diameter through the opening centre defines a section of the
        # host. The pipe silhouette uses its projection onto this plane.
        intervals=[sorted((-p/d,(limit-p)/d)) for p,d,limit in zip(origin,direction,row["host_size_m"])
                   if abs(d)>1e-12]
        extent=[max(p[0] for p in intervals),min(p[1] for p in intervals)]
    else:
        border=[(x,y),(u,y),(u,v),(x,v),(x,y)]
        axis=1 if row["controlling_side"].startswith("v") else 0
        direction=(0.,1.) if axis else (1.,0.)
        origin=(0.,0.)
        axis_title="V RIGHT" if axis else "U RIGHT"
        window=[row["bounds_m"][i] for i in (axis,axis+2)]
        extent=[0.,row["host_size_m"][axis]]
    left,bottom,right,top=bounds(border+cap[0]+cap[1])
    def project(point):
        return sum((v-p)*d for v,p,d in zip(point,origin,direction))
    radius=b*hypot(1,sum(d*k for d,k in zip(direction,row["slope_uv"])))
    positions=list(map(project,row["centres_uv_m"]))
    start=min(window[0],min(positions)-radius)
    finish=max(window[1],max(positions)+radius)
    required=max((right-left)/230,(top-bottom)/126,(finish-start)/230,row["host_thickness_m"]/47)*1000
    return dict(scale=required,centre=[(left+right)/2,(bottom+top)/2],cap=cap,axis_title=axis_title,
                border=border,half_width=radius,window=window,extent=extent,project=project,
                section_centre=(start+finish)/2)


def _penetration_sheet(canvas,report,check,code):
    """Host-local face cuts and orthographic projections at a common scale."""
    rows=[check["before"],check["after"]]
    plots=[_pipe_plot(row) for row in rows]
    scale=max(1,_nice(max(p["scale"] for p in plots)))
    factor=1000./scale
    title="SERVICE THROUGH OPENING   /   "+check["id"]+"   /   "+rows[0]["service_id"]
    sheet=_Sheet(canvas,report,"A2",code,title,scale)
    sheet.line([(297,103),(297,385)])
    sheet.line([(10,103),(584,103)])
    for x,phase,row,plot in zip((19,306),("ORIGINAL","REVISED"),rows,plots):
        middle=x+130
        sheet.text(x,372,phase,5,bold=True)
        sheet.text(x+269,372,row["status"].upper(),5,align="right",bold=True,width=165)
        sheet.text(x,361,row["host_id"]+"   /   "+row["opening_id"],3.7,bold=True,width=158)
        sheet.text(x+269,361,f'Normal margin   {1000*row["normal_margin_m"]:+.1f} mm',
                   4.1,align="right",bold=True,width=108)
        sheet.line([(x,355),(x+269,355)])
        sheet.text(x,346,"HOST FACE   /   U RIGHT, V UP",3.5,bold=True)
        sheet.text(x+269,346,f'In-plane margin   {1000*row["in_plane_margin_m"]:+.1f} mm',
                   3.8,align="right",width=118)
        cx,cy=plot["centre"]
        def face(uv):
            return (middle+factor*(uv[0]-cx),272+factor*(uv[1]-cy))
        near,far=[list(map(face,curve)) for curve in plot["cap"]]
        sheet.shade(near,False)
        sheet.line(near,"edge")
        if row["angle_from_normal_deg"]>1e-8:
            sheet.line(far,"edge",DIM,True)
            sheet.line(list(map(face,row["centres_uv_m"])),"dimension",DIM,True)
        for u,v in map(face,row["centres_uv_m"]):
            sheet.line([(u-1.2,v),(u+1.2,v)],"dimension")
            sheet.line([(u,v-1.2),(u,v+1.2)],"dimension")
        sheet.line(list(map(face,plot["border"])),"cut")
        sheet.ruler(x+6,203)
        x0,y0,x1,y1=row["bounds_m"]
        dimensions=(f'{1000*(x1-x0):.1f} mm diameter' if row["shape"]=="circle"
                    else f'{1000*(x1-x0):.1f} x {1000*(y1-y0):.1f} mm')
        sheet.text(x+269,202,"Opening   "+dimensions,3.5,align="right",width=128)
        sheet.line([(x,197),(x+269,197)])
        sheet.text(x,188,"PROJECTED ELEVATION   /   "+plot["axis_title"],3.5,bold=True,width=163)
        sheet.text(x+269,188,f'Axis angle from normal   {row["angle_from_normal_deg"]:.2f} degrees',3.5,align="right")
        def sx(u):
            return middle+factor*(u-plot["section_centre"])
        def sz(t):
            return 148+factor*(t-row["host_thickness_m"]/2)
        bottom,top=sz(0),sz(row["host_thickness_m"])
        project=plot["project"]
        low,high=map(sx,plot["window"])
        start,finish=map(sx,plot["extent"])
        host_cut=[]
        for left,right in ((max(x+4,start),low),(high,min(x+265,finish))):
            if right>left:
                plate=[(left,bottom),(right,bottom),(right,top),(left,top)]
                sheet.shade(plate,True)
                host_cut.append(plate+[plate[0]])
        centres=[(sx(project(uv)),z) for uv,z in zip(row["centres_uv_m"],(bottom,top))]
        w=plot["half_width"]*factor
        corners=[(a+sign*w,b) for sign in (-1,1) for a,b in (centres if sign<0 else reversed(centres))]
        sheet.shade(corners,False)
        sheet.line(corners+[corners[0]],"edge")
        sheet.line(centres,"dimension",DIM,True)
        for part in host_cut:
            sheet.line(part,"edge")
        witness=row["nearest_witness"]
        if witness:
            a,b=witness["pipe_surface_m"],witness["rim_m"]
            # Keep the true normal segment only when both ends are in view.
            if 115<sz(a[2])<183 and x+3<sx(project(a))<x+266:
                sheet.line([(sx(project(a)),sz(a[2])),(sx(project(b)),sz(b[2]))],"dimension",INK,True)
                u,v=centres[row["controlling_face"]]
                edge=u-w if row["controlling_side"].endswith("min") else u+w
                if abs(v-sz(a[2]))>1e-6:
                    sheet.line([(edge,v),(sx(project(a)),sz(a[2]))],"edge")
        sheet.text(x,110,f'Host   {row["host_thickness_m"]*1000:.1f} mm    /    Pipe diameter   {row["diameter_m"]*1000:.1f} mm',
                   3.5,width=144)
        sheet.text(x+269,110,f'Controlling edge   {row["controlling_side"]}    /    face {row["controlling_face"]}',
                   3.5,align="right",width=121)
    sheet.text(19,92,"REVIEW TARGET",3.9,bold=True)
    sheet.text(19,80,f'{1000*rows[0]["required_clearance_m"]:.1f} mm clear between the pipe and the opening.',3.8)
    sheet.text(19,70,"Blue shows the pipe at face 0. Dashes show face 1 when offset.",3.5)
    sheet.text(19,60,"The normal margin accounts for inclination. A negative value indicates encroachment.",3.5)
    sheet.text(19,50,"Check fire treatment, services and structure independently.",3.5)
    sheet.text(306,92,"LOCAL ISSUE   /   "+(check["bcf_topic"] or "No baseline topic"),3.9,bold=True,width=265)
    sheet.text(306,80,("Assigned to   " if check["assignment_recorded"] else "Proposed reviewer   ")+
               check["assigned_to"],3.8,bold=True,width=265)
    sheet.text(306,70,check["comment"],3.5,width=265)
    sheet.text(306,60,"Source   "+check["source"],3.5,width=265)
    sheet.text(306,50,"The revised geometry does not close the issue.",3.5)
    canvas.showPage()


def _axis_plot(page,low,high,title,units,maximum,span,x_axis):
    left,right=50.,351.
    page.text(left,high+7,title,4.3,bold=True,width=195)
    page.text(right,high+7,units,3.6,align="right",width=100)
    def x(value):
        return left+(right-left)*value/span
    def y(value):
        return low+(high-low)*value/maximum
    increment=max(1,round(_nice(span/7)))
    ticks=[i for i in range(0,span,increment) if i==0 or span-i>=increment*.6]
    ticks.append(span)
    for mark in ticks:
        page.text(x(mark),low-6,f"{mark:,}",3.4,align="centre",width=36,colour=DIM)
        page.line([(x(mark),low),(x(mark),high)],"grid",FILL)
    for i in range(5):
        mark=maximum*i/4
        page.line([(left,y(mark)),(right,y(mark))],"grid",FILL)
        page.text(left-3,y(mark)-1.3,f"{mark:,.6g}",3.4,width=28,align="right")
    page.frame(left,low,right,high)
    page.text(right,low-13,x_axis,3.6,align="right")
    return x,y


def _rainwater_sheet(canvas,report,result):
    page=_Sheet(canvas,report,"A2","CR-001","DAILY WATER BALANCE   /   "+result["station"],None)
    page.text(19,375,result["source"],3.5,width=343)
    days=result["days"]
    phases=[result["modes"][k] for k in ("deferred","same_day")]
    series=[phase["selected"] for phase in phases]
    samples=series[0]["daily"]
    step=ceil(days/62)
    blocks=[(i,min(days,i+step),sum(row["rain_mm"] for row in samples[i:i+step])) for i in range(0,days,step)]
    unit="daily total" if step==1 else f"up to {step} days per bar"
    x,y=_axis_plot(page,277,356,"RAINFALL","mm   /   "+unit,max(1,max(d for _,_,d in blocks)),days,
                   "Elapsed days from first record")
    for i,j,rain in blocks:
        if rain:
            a,b=x(i+.1*(j-i)),x(j-.1*(j-i))
            shape=[(a,y(0)),(b,y(0)),(b,y(rain)),(a,y(rain))]
            page.shade(shape,False)
            page.line(shape+[shape[0]],"dimension")
    x,y=_axis_plot(page,173,242,"END STORAGE",f'{result["selected_l"]:,} L tank',result["selected_l"],days,
                   "Elapsed days from first record")
    for i,row in enumerate(series):
        points=[(x(0),y(row["opening_l"]))]+[(x(end),y(row["daily"][end-1]["closing_l"])) for _,end,_ in blocks]
        page.line(points,"cut" if not i else "edge",DIM if i else INK,bool(i))
    options=phases[0]["options"]
    x,y=_axis_plot(page,69,138,"SHARE OF DEMAND SUPPLIED","Percent",100,options[-1]["capacity_l"],
                   "Usable capacity in litres   /   discrete options")
    for i,phase in enumerate(phases):
        points=[(x(v["capacity_l"]),y(v["supply_fraction"]*100)) for v in phase["options"]]
        if len(points)>1:
            page.line(points,"cut" if not i else "edge",DIM if i else INK,bool(i))
        for u,v in points:
            page.frame(u-1,v-1,u+1,v+1)
    page.line([(371,42),(371,385)])
    page.text(380,369,"RECORD AND COLLECTION",4.5,bold=True)
    page.text(380,358,result["first_date"]+"   to   "+result["last_date"]+
              f'    /    {days:,} days    /    {result["rain_days"]:,} wet days',3.8,width=192)
    roof=result["roof"]
    page.text(380,348,f'{roof["area_m2"]:,.2f} m² roof    /    {roof["daily_loss_mm"]:g} mm daily loss'
              f'    /    coefficient {roof["coefficient"]:g}',3.8,width=192)
    page.text(380,338,f'{result["rain_mm"]:,.2f} mm    /    {result["gross_roof_l"]:,.1f} L gross'
              f'    /    {result["collected_l"]:,.1f} L collected',3.8,width=192)
    page.line([(371,329),(584,329)])
    page.text(380,316,f'{result["selected_l"]:,} L EXAMPLE',4.5,bold=True,width=187)
    for i,(x,title) in enumerate(((510,"Deferred"),(575,"Same day"))):
        page.text(x,304,title,4.1,align="right",bold=True)
        page.line([(x-33,305),(x-24,305)],"cut" if not i else "edge",DIM if i else INK,bool(i))
    for i,(title,key) in enumerate((("Opening storage","opening_l"),("Total demand","demand_l"),
                                    ("Supplied","supply_l"),("Shortfall","unmet_l"),("Overflow","overflow_l"),
                                    ("Closing storage","closing_l"),("Share supplied","supply_fraction"),
                                    ("Days fully supplied","full_days"),("Longest shortfall","longest_shortfall_days"))):
        v=289-11*i
        page.text(380,v,title,3.8)
        for u,row in zip((510,575),series):
            amount=row[key]
            value=(f"{amount:,.1f} L" if key.endswith("_l") else f"{amount:.1%}"
                   if key=="supply_fraction" else f'{amount:,} of {row["demand_days"]:,}'
                   if key=="full_days" else f"{amount:,} days")
            page.text(u,v,value,4,align="right",width=55,bold=True)
    page.line([(371,191),(584,191)])
    page.text(380,179,"CAPACITY CHECK",4.5,bold=True)
    if "search" in phases[0]:
        goals=phases[0]["search"]["targets"]
        page.text(380,167,f'Targets   {goals["volume_fraction"]:.1%} by volume    /    '
                  f'{goals["full_days_fraction"]:.1%} of demand days fully supplied',3.7,width=190)
        page.text(380,157,f'Grid   {goals["minimum_l"]:,} to {goals["maximum_l"]:,} L    /    '
                  f'{goals["step_l"]:,} L steps',3.7,width=190)
        for i,(name,k) in enumerate((("First match","first_match"),("Prior failure","preceding_failure"))):
            page.text(380,144-i*11,name,3.8)
            for u,item in zip((510,575),phases):
                detail=item["search"][k]
                msg=f'{detail["capacity_l"]:,} L' if detail else "No match" if i==0 else "None"
                page.text(u,144-i*11,msg,4,bold=True,align="right",width=55)
    else:
        page.text(380,163,"No minimum coverage targets supplied.",3.8)
    page.line([(371,122),(584,122)])
    page.text(380,109,"SCOPE OF THE EXERCISE",4.5,bold=True)
    for i,txt in enumerate(("Deferred supply uses the opening storage only.",
                            "Same-day supply can also use water collected that day.",
                            "Only days with demand count towards the full-day target.",
                            "Review the connected roof area, losses and demand.",
                            "The dates do not establish long-term reliability.",
                            "Peak flow and water quality need separate studies.")):
        page.text(380,97-8*i,txt,3.7,width=191)
    canvas.showPage()


def _network_sheet(canvas,report,result):
    """One A2 overview with a small schematic, link schedule and hydraulic series."""
    page=_Sheet(canvas,report,"A2","CN-001","WATER NETWORK   /   HEADS, FLOWS AND STORAGE",None)
    series=result["series"]
    rows=series["states"]
    summary=series["summary"]
    first=rows[0]
    page.text(19,375,result["source"],3.6,width=333)
    page.line([(361,42),(361,385)])
    coords=series["diagram_coordinates"]
    links=first["pipes"]|first["pumps"]
    positions={}
    if coords and len(coords)<=16:
        lo,bottom,hi,top=bounds(coords.values())
        factor=min(284/max(1e-9,hi-lo),75/max(1e-9,top-bottom))
        positions={k:(191+(a-(lo+hi)/2)*factor,307+(b-(bottom+top)/2)*factor)
                   for k,(a,b) in coords.items()}
    show=positions and all((a-c)**2+(b-d)**2>25**2
                           for key,(a,b) in positions.items() for other,(c,d) in positions.items() if key!=other)
    if show:
        page.text(20,360,"INITIAL FLOW   /   UNSCALED DIAGRAM",4.3,bold=True)
        page.text(351,360,"Box   Node ID      /      Label   Link ID",3.6,align="right")
        for key,item in links.items():
            a,b=positions[item["start"]]
            c,d=positions[item["end"]]
            page.line([(a,b),(c,d)],"edge",INK,dash=key in first["pumps"])
            length=sqrt((c-a)**2+(d-b)**2)
            dx,dy=(c-a)/length,(d-b)/length
            x,y=(a+c)/2,(b+d)/2
            page.text(x-5*dy,y+5*dx-1,key,3.6,width=17,align="centre",halo=True)
            if abs(item["flow_l_s"])>1e-7:
                sign=1 if item["flow_l_s"]>0 else -1
                page.line([(x-1.5*dx*sign+1.3*dy,y-1.5*dy*sign-1.3*dx),
                           (x+1.5*dx*sign,y+1.5*dy*sign),
                           (x-1.5*dx*sign-1.3*dy,y-1.5*dy*sign+1.3*dx)])
        for key,(x,y) in positions.items():
            box=[(x-6,y-4),(x+6,y-4),(x+6,y+4),(x-6,y+4)]
            page.c.setFillColor(HexColor(FILL if key in first["fixed_head_supply_l_s"] else PAPER))
            page.c.drawPath(page.path(box,closed=True),stroke=0,fill=1)
            page.frame(x-6,y-4,x+6,y+4)
            page.text(x,y-1.4,key,4,bold=True,align="centre",width=10)
        page.text(20,252,"A dashed link is a pump. A shaded node has a specified head.",3.6)
        page.text(351,252,"Arrows show flow at time zero.",3.6,align="right")
    else:
        page.text(20,360,"INITIAL HEADS   /   FIRST 10 NODES",4.3,bold=True)
        for i,(key,head) in enumerate(list(first["heads_m"].items())[:10]):
            y=346-i*10
            page.text(21,y,key,3.8,bold=True,width=65)
            page.text(119,y,f"{head:,.3f} m",3.8,align="right",width=44)
            value=first["pressure_heads_m"].get(key)
            page.text(145,y,"Fixed head" if value is None else f"Pressure head   {value:,.3f} m",3.8,width=114)
    page.line([(18,245),(352,245)])
    duration=series["duration_s"]
    if duration:
        unit=3600 if duration%3600==0 else 60
        axis="Elapsed hours" if unit==3600 else "Elapsed minutes"
        demand=[sum(row["demand_l_s"].values()) for row in rows]
        x,y=_axis_plot(page,156,225,"JUNCTION DEMAND","L/s   /   all junctions",
                       4*_nice(max(.01,max(demand)*1.05)/4),duration//unit,axis)
        path=[]
        for q,row in zip(demand,rows):
            path.extend([(x(t/unit),y(q)) for t in (row["time_s"],row["time_s"]+row["interval_s"])])
        page.line(path)
        if series["tanks"]:
            key=next(iter(series["tanks"]))
            label="TANK LEVEL   /   "+key
            values=[row["tank_level_m"][key] for row in rows]
            units="m above base"
        else:
            label="HYDRAULIC POWER"
            values=[sum(p["hydraulic_power_kW"] for p in row["pumps"].values()) for row in rows]
            units="kW   /   all pumps"
        x,y=_axis_plot(page,64,128,label,units,4*_nice(max(.01,max(values)*1.05)/4),duration//unit,axis)
        points=[(x(row["time_s"]/unit),y(value)) for row,value in zip(rows,values)]
        page.line(points)
        for u,v in points[::max(1,len(points)//32)]:
            page.frame(u-.75,v-.75,u+.75,v+.75)
    else:
        page.text(20,226,"SINGLE STEADY STATE   /   NO EXTENDED PERIOD",4.4,bold=True)
        for i,(key,pressure) in enumerate(list(first["pressure_heads_m"].items())[:15]):
            page.text(22,211-10*i,key,3.8,width=83)
            page.text(162,211-10*i,f"{pressure:,.3f} m pressure head",3.8,align="right",width=69)
            page.text(340,211-10*i,f'{first["demand_l_s"][key]:,.4f} L/s demand',3.8,align="right",width=90)
    page.text(370,371,"WATER BALANCE",4.8,bold=True)
    page.text(575,371,f'{len(rows)} states   /   {duration/3600:g} h',3.8,align="right")
    for i,(title,value) in enumerate([
        ("Net reservoir supply",f'{summary["reservoir_m3"]:,.4f} m³'),
        ("Junction demand",f'{summary["demand_m3"]:,.4f} m³'),
        ("Change in storage",f'{summary["storage_change_m3"]:,.4f} m³'),
        ("Balance error",f'{summary["mass_residual_m3"]:.3g} m³'),
        ("Hydraulic work at pumps",f'{summary["hydraulic_kWh"]:,.3f} kWh'),
        ("Nodes with negative pressure head",str(len(summary["negative_pressure_nodes"]))) ]):
        page.text(371,356-11*i,title,3.9)
        page.text(575,356-11*i,value,4.2,bold=True,align="right",width=88)
    page.line([(369,293),(576,293)])
    page.text(370,281,"INITIAL LINKS   /   FIRST 12",4.6,bold=True)
    page.text(575,281,"Signed in input direction",3.6,align="right")
    for i,title in enumerate(["Link","From","To","L/s","Loss m"]):
        page.text([371,415,449,524,575][i],269,title,3.8,bold=True,align="right" if i>2 else "left")
    page.line([(369,265),(576,265)])
    for i,(key,link) in enumerate(list(links.items())[:12]):
        y=256-i*9
        page.text(371,y,key,3.7,width=38)
        page.text(415,y,link["start"],3.7,width=30)
        page.text(449,y,link["end"],3.7,width=30)
        page.text(524,y,f'{link["flow_l_s"]:,.3f}',3.7,align="right",width=39)
        page.text(575,y,f'{link["head_loss_m"]:,.3f}',3.7,align="right",width=42)
    page.line([(369,149),(576,149)])
    page.text(370,137,"MODEL LIMITS",4.6,bold=True)
    for i,line in enumerate([
        f'INP units   {series["input_units"]}   /   Report units   SI',
        f'Hydraulic step   {series["timestep_s"]/60:g} min   /   Pattern step   {series["pattern_timestep_s"]/60:g} min',
        "A negative link loss indicates a gain along its input direction.",
        "Each interval uses the flows at its start. Demand is prescribed.",
        "Pump work excludes electrical and motor losses.",
        "No quality, transients, level controls or operational changes.",
        "Verify flows, head limits and all duty points before use.",
        "See both hydraulic CSV schedules for all nodes and links."]):
        page.text(371,124-9.8*i,line,3.7,width=204)
    canvas.showPage()


def _apartment_sheet(canvas,report,plate,code):
    site=report["planning"]
    outcome=site["apartments"]
    brief=site["basis"]["apartment_fit"]
    length,width=plate["size_m"]
    minimum=max(1.,1000*length/322,1000*width/164)
    multiplier=10**floor(log10(minimum))
    scale=next(v*multiplier for v in (1,1.25,1.5,2,2.5,4,5,7.5,10) if v*multiplier>=minimum)
    page=_Sheet(canvas,report,"A2",code,"TYPICAL FLOOR   /   "+plate["id"],scale)
    page.line([(378,42),(378,385)])
    page.text(19,373,brief["source"],3.7,width=331)
    page.text(19,361,f'Option   {outcome["option"]}    /    {plate["storeys"]} repeated levels    /    '
              f'Base   {plate["base_m"]:,.3f} m    /    Floor to floor   {plate["storey_height_m"]:.3f} m',
              3.7,bold=True,width=315)
    dx,dy=plate["x_axis"]
    page.line([(358,361),(358+10*dy,361+10*dx)],"edge")
    page.text(358+14*dy,360+14*dx,"N",3.7,bold=True,align="centre")
    def point(p):
        return 195+(p[0]-length/2)*1000/scale,249+(p[1]-width/2)*1000/scale
    x0,y0=point((0,0))
    x1,y1=point((length,width))
    page.frame(x0,y0,x1,y1)
    for space in plate["spaces"]:
        u,v=space["origin_m"]
        w,d=space["size_m"]
        a,b=point((u,v))
        c,f=point((u+w,v+d))
        if space["kind"]!="unit":
            page.shade([(a,b),(c,b),(c,f),(a,f)],space["kind"]=="core")
        page.frame(a,b,c,f)
        x,y=(a+c)/2,(b+f)/2
        if space["kind"]=="unit":
            if c-a>8 and f-b>6:
                page.text(x,y+2 if f-b>15 else y-1.4,space["id"],4,bold=True,align="centre",width=c-a-1)
            if c-a>13 and f-b>15:
                page.text(x,y-5,f'{space["area_m2"]:.2f} m²',3.3,align="centre",width=c-a-1)
        elif space["kind"]=="core" and c-a>8 and f-b>6:
            page.text(x,y-1,space["id"],4.1,bold=True,align="centre",width=c-a-2,halo=True)
    units=[z for z in plate["spaces"] if z["kind"]=="unit"]
    for space in units:
        page.line([point(p) for p in space["route_local"]],"grid",INK,dash=True)
        page.line([point(p) for p in space["entry_local"]],"cut")
    page.line([(x0,y0-2),(x0,y0-12)],"dimension",DIM)
    page.line([(x1,y0-2),(x1,y0-12)],"dimension",DIM)
    page.line([(x0,y0-9),(x1,y0-9)],"dimension",DIM)
    page.text((x0+x1)/2,y0-10.3,f"{length:g} m",3.7,align="centre",halo=True)
    page.line([(x0-11,y0),(x0-2,y0)],"dimension",DIM)
    page.line([(x0-11,y1),(x0-2,y1)],"dimension",DIM)
    page.line([(x0-8,y0),(x0-8,y1)],"dimension",DIM)
    page.text(x0-8,(y0+y1)/2-1.3,f"{width:g} m",3.7,align="centre",halo=True)
    page.text(19,140,"Hatch   Core allowance      /      Shade   Shared corridor      /      Dash   Entrance to core",
              3.6,width=278)
    page.ruler(300,141)
    page.line([(18,133),(369,133)])
    page.text(19,122,"TYPICAL FLOOR",4.4,bold=True)
    page.text(193,122,"SELECTED OPTION   /   ALL BLOCKS",4.4,bold=True)
    left=[("Gross plate",plate["gross_m2"]),("Net unit zones",plate["net_m2"]),
          ("Corridor and cores",plate["common_m2"]),("Walls and unused space",plate["residual_m2"])]
    for i,(label,value) in enumerate(left):
        page.text(19,110-10*i,label,3.8)
        page.text(163,110-10*i,f"{value:,.3f} m²",3.8,bold=True,align="right",width=66)
    for i,(label,value) in enumerate([("Blocks",len(outcome["plates"])),("Area estimate",outcome["area_estimated_units"]),
                                     ("Fitted units",outcome["units"]),("Bedrooms",outcome["bedrooms"])]):
        page.text(193,110-10*i,label,3.8)
        page.text(367,110-10*i,value,4.1,bold=True,align="right")
    page.text(19,64,"Local origin   E "+f'{plate["origin_xy"][0]:,.3f}   N {plate["origin_xy"][1]:,.3f}'
              +f"    /    Local X   {dx:.5f}, {dy:.5f}",3.5,width=349)
    page.text(19,51,"The unit boundaries reserve space. Confirm room layouts, entrances, stairs and access.",3.7,
              bold=True,width=348)
    page.text(387,371,"UNIT SCHEDULE",4.8,bold=True)
    page.text(574,371,f'{len(units)} units per level',4.,bold=True,align="right")
    columns=[(387,"Unit"),(420,"Type"),(457,"Beds"),(501,"Net m²"),(534,"Core"),(574,"Route m")]
    for j,(loc,text) in enumerate(columns):
        page.text(loc,357,text,3.7,bold=True,align="left" if j<2 else "right")
    page.line([(387,353),(575,353)])
    for i,z in enumerate(units):
        values=[z["id"],z["unit_type"],z["bedrooms"],f'{z["area_m2"]:.3f}',z["core"],f'{z["core_route_m"]:.4g}']
        for j,((loc,_),value) in enumerate(zip(columns,values)):
            page.text(loc,345-i*9,value,3.8,align="left" if j<2 else "right",width=[28,22,12,37,27,34][j])
    page.line([(387,165),(575,165)])
    page.text(387,154,"FLOOR LIMITS AND CHECKS",4.5,bold=True)
    for i,(label,value) in enumerate([
        ("Maximum entry route",f'{brief["max_route_m"]:g} m'),
        ("Longest entry route",f'{plate["longest_route_m"]:g} m'),
        ("Maximum units per core",brief["max_per_core"]),
        ("Assigned units","   /   ".join(f"{key}   {value}" for key,value in plate["core_loads"].items())),
        ("Clear corridor width",f'{brief["corridor_m"]:g} m'),
        ("Clear height allowance",f'{plate["clear_height_m"]:g} m'),
        ("Net unit area as share of gross",f'{plate["net_to_gross"]:.2%}'),
        ("Unit depth",f'{plate["available_depth_m"]:g} m')]):
        page.text(387,142-i*10,label,3.8)
        page.text(574,142-i*10,value,3.9,bold=True,align="right",width=80)
    page.text(387,58,"Routes follow the corridor centreline. No escape route check.",3.7,width=184)
    page.text(387,49,"Check daylight, fire safety, accessibility and planning separately.",3.7,width=184)
    canvas.showPage()


def _support_sheet(canvas,report,data):
    stats=data["source_survey"]
    x0,y0,x1,y1=stats["bounds_m"]
    minimum=max(1.,1000*(x1-x0)/312,1000*(y1-y0)/184)
    order=10**floor(log10(minimum))
    scale=next(order*v for v in (1.,1.25,1.5,2.,2.5,4.,5.,7.5,10.) if order*v>=minimum)
    title="SURVEY SUPPORT   /   "+("INSPECTION ONLY" if data["mode"]=="inspect" else "FACE SELECTION")
    page=_Sheet(canvas,report,"A2","CQ-001",title,scale)
    page.text(19,373,report["frame"]["source"],3.6,width=342)
    page.text(19,361,data["source"],3.5,width=339)
    page.line([(378,42),(378,385)])
    page.text(363,344,"N",4,bold=True,align="centre")
    page.line([(363,330),(363,341)])
    page.line([(361,337),(363,341),(365,337)])
    def point(p):
        return 194+(p[0]-(x0+x1)/2)*1000/scale,250+(p[1]-(y0+y1)/2)*1000/scale
    faces=data["faces"]
    sparse=len(faces)<=1500
    points=data["points"]
    marks=[point(probe["xy"]) for probe in data["probes"][:100]]
    for row in faces:
        triangle=[point(points[i]) for i in row["vertices"]]
        if row["eligible"]:
            page.shade([point(p) for p in row["interior"]],False)
        elif sparse:
            page.shade(triangle,True)
        page.line(triangle+[triangle[0]],"dimension",INK)
        if sparse and row["inradius_m"]*1000/scale>=4.:
            x,y=[sum(coord)/3 for coord in zip(*triangle)]
            if all(abs(u-x)>9 or abs(v-y)>6 for u,v in marks):
                page.text(x,y-1.2,"T"+str(row["id"]),3.5,align="centre",halo=True)
    if len(points)<=200:
        for index,p in enumerate(points):
            x,y=point(p)
            page.frame(x-.75,y-.75,x+.75,y+.75)
            if len(points)<=15:
                page.text(x+2,y+1.8,f"P{index}",3.4,halo=True)
    for probe in data["probes"][:100]:
        a,b=probe["xy"]
        if x0<=a<=x1 and y0<=b<=y1:
            x,y=point((a,b))
            page.line([(x-1.8,y-1.8),(x+1.8,y+1.8)],"edge")
            page.line([(x-1.8,y+1.8),(x+1.8,y-1.8)],"edge")
    page.line([(18,144),(369,144)])
    text="Hatch   Excluded face" if sparse else "See CSV for excluded faces"
    page.text(19,133,text+"    /    Shade   Test interior    /    Cross   Probe",3.6,width=259)
    page.ruler(290,134)
    page.text(19,121,f"Grid extent    E {x0:,.2f} to {x1:,.2f}     N {y0:,.2f} to {y1:,.2f}    /    metres",
              3.6,width=345)
    page.text(19,107,"PROBE CHECKS   /   FIRST 5",4.2,bold=True)
    for i,row in enumerate(data["probes"][:5]):
        y=95-9*i
        page.text(19,y,row["id"],3.7,width=69)
        page.text(94,y,row["status"],3.7,bold=True,width=47)
        page.text(145,y,f'T{row["source_face"]}' if "source_face" in row else "-",3.7,width=22)
        if "nominal_level_m" in row:
            page.text(179,y,f'Linear level   {row["nominal_level_m"]:,.4f} m',3.7,width=66)
            interval=(f'Test interval   {row["lower_m"]:,.4f} to {row["upper_m"]:,.4f} m'
                      if "lower_m" in row else "No vertical bound")
            page.text(251,y,interval,3.7,width=116)
        else:
            page.text(179,y,"No supported level",3.7)
    if not data["probes"]:
        page.text(19,96,"No probes requested.",3.7)
    page.text(19,49,"The face tests do not establish actual terrain between points.",3.7,bold=True)
    page.text(387,371,"NOMINAL FOOTPRINT",4.5,bold=True)
    for i,(caption,value) in enumerate([
        ("Input points",stats["point_count"]),
        ("Eligible / total triangles",f'{data["eligible_faces"]} / {len(faces)}'),
        ("Total area",f'{stats["plan_m2"]:,.3f} m²'),
        ("Excluded area",f'{data["excluded_m2"]:,.3f} m²'),
        ("Eligible area",f'{data["eligible_m2"]:,.3f} m²'),
        ("Test interior of eligible faces",f'{data["interior_m2"]:,.3f} m²')]):
        page.text(387,356-11*i,caption,3.8)
        page.text(574,356-11*i,value,4.1,bold=True,align="right",width=82)
    page.line([(387,292),(575,292)])
    page.text(387,280,"TRIANGLE CHECKS   /   FIRST 12",4.4,bold=True)
    for x,key in ((387,"ID"),(418,"Points"),(499,"Edge m"),(538,"Angle °"),(575,"Result")):
        page.text(x,268,key,3.8,bold=True,align="left" if x<430 else "right")
    page.line([(387,264),(575,264)])
    for i,row in enumerate(faces[:12]):
        y=255-9*i
        page.text(387,y,"T"+str(row["id"]),3.7,width=29)
        page.text(418,y,", ".join(str(k) for k in row["vertices"]),3.7,width=43)
        page.text(499,y,f'{row["longest_edge_m"]:,.3f}',3.7,width=34,align="right")
        page.text(538,y,f'{row["minimum_angle_deg"]:.3f}',3.7,width=33,align="right")
        page.text(575,y,"Eligible" if row["eligible"] else "Excluded",3.7,bold=True,width=32,align="right")
    page.line([(387,147),(575,147)])
    page.text(387,135,"TEST LIMITS",4.4,bold=True)
    page.text(387,122,f'Maximum edge   {data["max_edge_m"]:g} m    /    Minimum angle   {data["min_angle_deg"]:g}°',
              3.8,width=186)
    page.text(387,111,f'Horizontal displacement radius   {data["horizontal_test_m"]:g} m',3.8,width=186)
    vertical=data["vertical_test_m"]
    page.text(387,100,"Vertical displacement   "+("Unspecified" if vertical is None else f"{vertical:g} m"),3.8)
    page.text(387,85,"The interior assumes fixed connectivity and bounded",3.6)
    page.text(387,76,"horizontal vertex movements. Verify the survey and breaklines.",3.6)
    page.text(387,64,"The edge band has no guaranteed coverage under this test.",3.6)
    page.text(387,52,"No active surface." if not report.get("survey") else
              "The active surface uses entire eligible faces.",3.7,bold=True)
    canvas.showPage()


def _traffic_sheet(canvas,report,key,plan,index):
    network=report["traffic_network"]
    page=_Sheet(canvas,report,"A2",f"CT-{index:03d}","TRAFFIC   /   "+key,None)
    page.text(19,375,plan["plan"]["source"],3.5,width=343)
    time=network["duration_s"]
    start=plan["initial_veh"]
    queued=sum(v["initial_veh"] for v in plan["sources"].values())
    series=plan["steps"]
    plans=network["plans"]
    max_count=start+plan["arrivals_veh"]
    max_present=max([queued,start-queued]+[max(s["on_road_veh"],s["outside_veh"])
                    for scene in plans.values() for s in scene["steps"]])
    max_delay=max(p["delay_veh_s"] for p in plans.values())

    def plot(low,high,title,unit,maximum,lines):
        top=4*_nice(max(1,maximum)*1.02/4)
        x,y=_axis_plot(page,low,high,title,unit,top,time,"Elapsed seconds")
        for i,(initial,field,added) in enumerate(lines):
            points=[(x(0),y(initial))]+[(x(s["time_s"]),y(added+s[field])) for s in series]
            page.line(points,"cut" if i==0 else "edge",DIM if i else INK,bool(i))

    plot(277,356,"TOTAL DEMAND   /   EXITS","vehicles",max_count,
         [(start,"cumulative_arrivals_veh",start),(0,"cumulative_exits_veh",0)])
    plot(173,242,"ON ROAD   /   OUTSIDE","vehicles",max_present,
         [(start-queued,"on_road_veh",0),(queued,"outside_veh",0)])
    plot(69,138,"ACCUMULATED DELAY","vehicle-seconds",max_delay,
         [(0,"cumulative_delay_veh_s",0)])
    for h,a,b in ((264,"Demand incl. opening vehicles","Exits"),(160,"On road","Outside")):
        for u,msg,dashed in ((50,a,False),(136,b,True)):
            page.line([(u,h+1),(u+12,h+1)],"edge" if dashed else "cut",DIM if dashed else INK,dashed)
            page.text(u+15,h,msg,3.5)
    page.text(50,56,"Lines join step boundaries. Each plan uses the same axes.",3.5)
    page.line([(371,42),(371,385)])
    page.text(380,371,"NETWORK BALANCE",4.5,bold=True)
    count=sum(v["cells"] for v in network["links"].values())
    page.text(380,360,f'{len(plan["links"])} links    /    {count} cells    /    '
              f'{time} seconds    /    step {network["step_s"]} seconds',3.9)
    for x,y,label,amount in (
            (380,347,"Initial",start),(380,335,"Arrivals",plan["arrivals_veh"]),
            (380,323,"Exits",plan["exits_veh"]),(480,347,"End on road",plan["final_on_road_veh"]),
            (480,335,"End outside",plan["final_outside_veh"]),(480,323,"Residual",plan["max_abs_residual_veh"])):
        page.text(x,y,label,4)
        page.text(x+92,y,f"{amount:,.3f}" if label!="Residual" else f"{amount:.3g}",
                  4.1,align="right",bold=True,width=51)
    page.text(380,310,"Delay to end of study",4.1,bold=True)
    page.text(572,310,f'{plan["delay_veh_s"]:,.2f} vehicle-seconds',4.2,bold=True,align="right",width=100)
    page.line([(371,302),(584,302)])
    page.text(380,290,"LINK TOTALS   /   VEHICLES",4.5,bold=True)
    for x,label in ((380,"Link"),(471,"Peak"),(506,"End"),(542,"Delay (veh s)"),(574,"Limit (s)")):
        page.text(x,279,label,3.5,align="left" if x==380 else "right",bold=True)
    page.line([(380,276),(574,276)],"dimension",DIM)
    ordered=sorted(plan["links"].items(),key=lambda item:(-item[1]["delay_veh_s"],item[0]))
    for i,(name,data) in enumerate(ordered[:8]):
        y=267-10*i
        page.text(380,y,name,3.9,width=57,bold=i==0)
        for x,field in ((471,"peak_veh"),(506,"final_veh"),(542,"delay_veh_s"),(574,"downstream_limited_s")):
            page.text(x,y,f"{data[field]:,.2f}" if x!=574 else data[field],3.7,align="right",width=31)
    page.text(380,185,"Up to eight links by delay. Limit counts downstream constraints at the link exit.",3.5,width=194)
    page.line([(371,178),(584,178)])
    page.text(380,166,"PLAN COMPARISON   /   END OF STUDY",4.5,bold=True)
    for x,label in ((380,"Plan"),(486,"Exits"),(532,"Still present"),(574,"Delay (veh s)")):
        page.text(x,155,label,3.5,align="left" if x==380 else "right",bold=True)
    page.line([(380,152),(574,152)],"dimension",DIM)
    for i,(name,case) in enumerate(plans.items()):
        y=144-9*i
        page.text(380,y,name,3.7,bold=name==key,width=66)
        for x,value in ((486,case["exits_veh"]),(532,case["final_on_road_veh"]+case["final_outside_veh"]),
                        (574,case["delay_veh_s"])):
            page.text(x,y,f"{value:,.3f}",3.7,align="right",width=41,bold=name==key)
    page.text(380,69,"Residual demand may incur more delay. Counts are vehicle equivalents.",3.6,width=195)
    page.text(380,60,"Review only. No field calibration or signal safety verification.",3.6,width=195,bold=True)
    page.text(380,51,network["source"],3.4,width=193)
    canvas.showPage()


def _head_sheet(canvas,report,study,tri,index):
    keys=tri["wells"] if tri else list(study["wells"])
    rows=[study["wells"][k] for k in keys]
    x0,y0,x1,y1=bounds([v["xy"] for v in rows])
    minimum=max(1.,1000*(x1-x0)/278,1000*(y1-y0)/172)
    order=10**floor(log10(minimum))
    scale=next(order*v for v in (1.,1.25,1.5,2.,2.5,4.,5.,7.5,10.) if order*v>=minimum)
    name=tri["id"] if tri else "REFERENCE LEVELS"
    page=_Sheet(canvas,report,"A2",f"CH-{index:03d}","GROUNDWATER   /   "+name,scale)
    page.text(19,373,study["source"],3.8,width=342)
    page.text(19,361,tri["source"] if tri else "Well observations only. No head plane or flow estimate.",3.6,width=342)
    page.line([(378,42),(378,385)])
    page.text(362,344,"N",4,bold=True,align="centre")
    page.line([(362,330),(362,341)])
    page.line([(360,337),(362,341),(364,337)])
    def point(p):
        return 191+(p[0]-(x0+x1)/2)*1000/scale,249+(p[1]-(y0+y1)/2)*1000/scale
    points=[point(v["xy"]) for v in rows]
    if tri:
        page.line(points+[points[0]],"edge")
        labels=[]
        for contour in tri["contours"]:
            for section in contour["lines"]:
                line=list(map(point,section))
                page.line(line,"dimension",DIM)
                xx=.27*line[0][0]+.73*line[-1][0]
                yy=.27*line[0][1]+.73*line[-1][1]
                if all(abs(xx-u)>18 or abs(yy-v)>8 for u,v in labels+points):
                    page.text(xx,yy-1,f'{contour["level_m"]:g}',3.5,align="centre",width=16,colour=DIM,halo=True)
                    labels.append((xx,yy))
        for key in list(tri["sections"])[:3]:
            path=report["sections"][key]
            a,b=point(path["start_xy"]),point(path["end_xy"])
            page.line([a,b],"edge",INK,True)
            page.text(a[0],a[1]+3,key,3.5,bold=True,width=25,halo=True)
        vector=tri["decreasing_head"]
        if vector["direction_resolved"]:
            theta=radians(vector["azimuth_deg"])
            u,v=sin(theta),cos(theta)
            x=sum(p[0] for p in points)/3
            y=sum(p[1] for p in points)/3
            a,b=x-14*u,y-14*v
            c,d=x+14*u,y+14*v
            page.line([(a,b),(c,d)],"cut")
            page.line([(c-5*u-2*v,d-5*v+2*u),(c,d),(c-5*u+2*v,d-5*v-2*u)],"cut")
    labelled=[]
    for i,(x,y) in enumerate(points):
        page.frame(x-1,y-1,x+1,y+1)
        if len(rows)<=24 and all(abs(x-u)>26 or abs(y-v)>7 for u,v in labelled):
            page.text(x+2,y+2,keys[i],3.9,bold=True,width=25,halo=True)
            labelled.append((x,y))
    page.line([(18,144),(369,144)])
    msg="Arrow shows decreasing head when resolved. Contours show head in metres." if tri else (
        "Squares show well positions. Use the CSV for all coordinates.")
    page.text(19,132,msg,3.7,width=251)
    page.ruler(286,133)
    page.text(19,119,f"Grid extent    E {x0:,.2f} to {x1:,.2f}     N {y0:,.2f} to {y1:,.2f}    /    metres",
              3.7,width=346)
    page.text(19,105,"HEAD RECORDS   /   FIRST SIX   /   METRES",4.3,bold=True)
    headings=[(19,"Well"),(85,"Observation"),(158,"Casing"),(203,"Depth"),(247,"Head"),
              (289,"Reported"),(329,"Difference"),(368,"Test +/-")]
    for x,title in headings:
        page.text(x,94,title,3.5,bold=True,align="left" if x<=85 else "right")
    page.line([(19,91),(368,91)],"dimension",DIM)
    for i,row in enumerate(rows[:6]):
        y=83-7*i
        page.text(19,y,row["id"],3.7,width=62)
        page.text(85,y,row["observed_on"],3.7,width=43)
        for (x,_),field in zip(headings[2:],("casing_m","depth_m","head_m","reported_head_m",
                                             "residual_m","head_bound_m")):
            value=row.get(field)
            text="-" if value is None else f"{value:,.3f}" if abs(value)>.00049 else "0.000"
            page.text(x,y,text,3.7,align="right",width=34,bold=field=="head_m")
    if tri:
        _head_cases(page,tri,report)
    else:
        _head_observations(page,rows,study)
    canvas.showPage()


def _head_observations(page,rows,study):
    page.text(387,369,"REFERENCE CHECK",4.5,bold=True)
    checks=[r for r in rows if "matches" in r]
    conflicts=sum(not r["matches"] for r in checks)
    page.text(387,356,f'{len(checks):,} reported heads     /     '
              f'{conflicts:,} outside +/-{study["comparison_tolerance_m"]:g} m',4.1,width=186)
    page.text(387,343,"Reference elevation minus depth gives the measured head.",3.8,width=186)
    page.text(387,332,"The depth starts at the casing reference. The well base is lower.",3.8,width=186)
    page.line([(378,322),(584,322)])
    page.text(387,309,"WELL BASE AND WATER COLUMN   /   METRES",4.2,bold=True)
    for x,h in ((387,"Well"),(472,"Total depth"),(508,"Base level"),(543,"Column"),(575,"Check")):
        page.text(x,296,h,3.6,bold=True,align="left" if x==387 else "right")
    page.line([(387,292),(575,292)],"dimension",DIM)
    for i,row in enumerate(rows[:16]):
        y=282-11*i
        page.text(387,y,row["id"],3.8,width=50)
        for x,field in ((472,"total_depth_m"),(508,"base_m"),(543,"water_column_m")):
            page.text(x,y,f'{row[field]:,.3f}' if field in row else "-",3.8,width=33,align="right")
        outcome="Match" if row.get("matches") else "Review" if "matches" in row else "No pair"
        page.text(575,y,outcome,3.7,bold=True,width=29,align="right")
    page.text(387,104,"The table shows up to 16 available wells. Check the full CSV.",3.6,width=186)
    page.line([(378,96),(584,96)])
    for i,text in enumerate(("The comparison tolerance applies to arithmetic only.",
                             "The reported precision does not establish survey accuracy.",
                             "Confirm dates, control, casing marks and screen intervals.",
                             "These observations alone do not establish connected groundwater.")):
        page.text(387,83-10*i,text,3.8,width=186,bold=i==3)


def _head_cases(page,tri,report):
    v=tri["decreasing_head"]
    page.text(387,370,"PLANAR HEAD   /   ONE HYDRAULIC UNIT",4.5,bold=True)
    page.text(387,358,tri["aquifer"]+"     /     "+tri["observed_on"],3.8,width=186)
    page.text(387,347,f'Area {tri["area_m2"]:,.1f} m²    /    '
              f'Shortest triangle altitude {tri["min_altitude_m"]:,.2f} m',3.8,width=186)
    page.line([(378,337),(584,337)])
    page.text(387,324,"DECREASING HEAD",4.4,bold=True)
    page.text(387,311,f'Grid east {v["east"]:.6g}    /    grid north {v["north"]:.6g}    /    m per m',
              3.9,width=186)
    lo,hi=v["magnitude_range"]
    page.text(387,300,f'Gradient {v["magnitude"]:.6g}    /    range {lo:.6g} to {hi:.6g}',4.,width=186)
    if v["direction_resolved"]:
        a,b=v["azimuth_offsets_deg"]
        line=f'Bearing {v["azimuth_deg"]:.3f}°    /    offsets {a:+.3f}° to {b:+.3f}°'
    else:
        line="No resolved direction within the stated head range."
    page.text(387,288,line,4.2,bold=True,width=186)
    page.text(387,277,"Bearings increase clockwise from grid north. Coordinates stay fixed.",3.6,width=186)
    page.line([(378,268),(584,268)])
    page.text(387,256,"DARCY FLUX   /   FIRST EIGHT CASES",4.2,bold=True)
    for x,h in ((387,"Case"),(468,"Ratio"),(510,"m/day"),(543,"Bearing"),(575,"Shift")):
        page.text(x,244,h,3.6,bold=True,align="left" if x==387 else "right")
    page.line([(387,240),(575,240)],"dimension",DIM)
    for i,(name,d) in enumerate(list(tri["cases"].items())[:8]):
        y=230-9*i
        flow=d["specific_discharge_m_day"]
        angle=flow["azimuth_deg"]
        turn=d["deflection_deg"]
        page.text(387,y,name,3.8,width=52)
        page.text(468,y,f'{d["major_m_day"]/d["minor_m_day"]:.4g}',3.8,align="right",width=23)
        page.text(510,y,f'{flow["magnitude"]:.6g}',3.8,align="right",width=38)
        page.text(543,y,f"{angle:.2f}°" if angle is not None else "-",3.8,align="right",width=30)
        page.text(575,y,f"{turn:+.2f}°" if turn is not None else "-",3.8,align="right",width=28)
    if not tri["cases"]:
        page.text(387,230,"No conductivity data supplied.",3.9)
    page.text(387,155,"Ratio = major / minor conductivity. Shift starts at decreasing head.",3.5,width=186)
    page.line([(378,146),(584,146)])
    reference=report.get("stability",{}).get("groundwater_reference",{})
    if reference.get("triangle")==tri["id"]:
        key=reference["section"]
        page.text(387,133,"SLOPE SECTION   /   "+key,4.4,bold=True,width=187)
        for i,(role,profile) in enumerate(tri["sections"][key].items()):
            a,b=profile
            msg=f'{role.title()}     /     {a[1]:,.3f} m at start     /     {b[1]:,.3f} m at {b[0]:,.2f} m'
            page.text(387,121-10*i,msg,3.8,width=186,bold=reference["level"]==role)
        page.text(387,91,"The bold row supplies the head line for the slope trials.",3.7,width=186)
    else:
        page.text(387,133,"INTERPRETATION",4.4,bold=True)
        page.text(387,120,"The arrow follows decreasing head. A direction-dependent material",3.7,width=186)
        page.text(387,110,"can divert the flux. No vertical gradient or pumping term applies.",3.7,width=186)
    page.text(387,72,"Test bounds describe input changes. They are not confidence limits.",3.7,width=186)
    page.text(387,61,"Check all sources, measurement times and hydraulic connections.",3.7,width=186)
    page.text(387,50,"No design or contaminant transport decision follows.",3.7,bold=True,width=186)


def _sweep_sheet(canvas,report,tracks,key,run,index):
    route=tracks["route"]
    poses,patches=run["poses"],run["patches"]
    obstacles=tracks["obstacles"]
    values=route["pavement_xy"]+[p for row in patches for p in row["envelope_xy"]]
    values.extend(p for obj in obstacles.values() for p in obj["boundary"])
    x0,y0,x1,y1=bounds(values)
    minimum=max(1.,1000*(x1-x0)/300,1000*(y1-y0)/182)
    order=10**floor(log10(minimum))
    scale=next(order*v for v in (1.,1.25,1.5,2.,2.5,4.,5.,7.5,10.) if order*v>=minimum)
    page=_Sheet(canvas,report,"A2",f"CV-{index:03d}","SWEPT PATH   /   "+key,scale)
    page.text(19,373,tracks["source"],3.7,width=341)
    page.text(19,361,"Shading covers intermediate body positions. Dashes show the rear axle centre.",3.7,width=340)
    page.line([(378,42),(378,385)])
    page.text(362,344,"N",4,bold=True,align="centre")
    page.line([(362,330),(362,341)])
    page.line([(360,337),(362,341),(364,337)])
    def point(p):
        return 193+(p[0]-(x0+x1)/2)*1000/scale,251+(p[1]-(y0+y1)/2)*1000/scale
    def outline(points,style="edge",colour=INK):
        line=list(map(point,points))
        page.line(line+[line[0]],style,colour)
    for row in patches:
        page.shade(list(map(point,row["envelope_xy"])),False)
    outline(route["pavement_xy"],"cut")
    labels=[]
    for name,shape in obstacles.items():
        path=shape["boundary"]
        page.shade(list(map(point,path)),True)
        outline(path)
        x,y=point(path[0])
        if all(abs(x-u)>32 or abs(y-v)>7 for u,v in labels):
            page.text(x,y+6,name,3.5,width=31,bold=True,halo=True,align="centre")
            labels.append((x,y))
    page.line([point(row["front_xy"]) for row in poses],"dimension",DIM)
    page.line([point(row["rear_xy"]) for row in poses],"edge",DIM,True)
    previous=-1e9
    spacing=max(run["body_length_m"]*1.2,route["plan_length_m"]/10)
    for pose in poses:
        if pose["station_m"]-previous>=spacing:
            outline(pose["body_xy"],"dimension")
            previous=pose["station_m"]
    for check in run["checks"].values():
        if check["status"]=="clear":
            continue
        pose=min(poses,key=lambda row:abs(row["station_m"]-check["observed_station_m"]))
        outline(pose["body_xy"],"cut")
    page.line([(19,147),(368,147)])
    page.text(19,136,"Bold body outlines flag a gap for review. Hatched areas are obstacles.",3.6,width=251)
    page.ruler(287,137)
    _sweep_angle(page,route,run)
    _sweep_results(page,report,tracks,run)
    canvas.showPage()


def _sweep_angle(page,route,run):
    length=route["plan_length_m"]
    limit=run["vehicle"]["steering_limit_deg"]
    extent=2*_nice(max(limit,run["peak_centre_steering_deg"])*.51)
    page.text(19,121,"STEERING AT AXLE CENTRE   /   LEFT POSITIVE   /   DEGREES",4.2,bold=True)
    page.text(364,121,"Dashed limits",3.6,align="right")
    def x(s):
        return 48+306*s/length
    def y(a):
        return 87+25*a/extent
    for i in range(-2,3):
        a=i*extent/2
        page.text(44,y(a)-1.2,f"{a:g}",3.6,align="right",width=24)
        page.line([(48,y(a)),(354,y(a))],"grid",DIM if i==0 else FILL)
    for i in range(6):
        station=i*length/5
        page.line([(x(station),62),(x(station),112)],"grid",FILL)
        page.text(x(station),56,f"{station:,.2f}",3.5,align="centre",width=40)
    for a in (-limit,limit):
        page.line([(48,y(a)),(354,y(a))],"edge",DIM,True)
    page.line([(x(p["station_m"]),y(p["steering_deg"])) for p in run["poses"]],"cut")
    page.frame(48,62,354,112)
    page.text(354,48,"Front axle station in metres",3.5,align="right")


def _sweep_results(page,report,tracks,run):
    v=run["vehicle"]
    road=tracks["route"]
    quantities=report["designs"][road["design"]]["quantities"]
    page.text(387,371,"RIGID VEHICLE   /   PLAN ONLY",4.5,bold=True)
    page.text(387,360,v["source"],3.5,width=186)
    page.text(387,349,f'{run["body_length_m"]:g} m long    /    {v["width_m"]:g} m wide    /    '
              f'{v["wheelbase_m"]:g} m wheelbase    /    {v["track_m"]:g} m track',3.8,width=186)
    page.text(387,338,f'{road["width_m"]:g} m strip    /    {v["speed_km_h"]:g} km/h    /    '
              f'{len(run["patches"]):,} station intervals    /    {run["duration_s"]:,.1f} s',3.8,width=186)
    page.line([(378,329),(584,329)])
    page.text(387,317,"STEERING CHECK",4.4,bold=True)
    for x,title in ((387,"Centre"),(481,"Peak"),(523,"Limit"),(575,"Station (m)")):
        page.text(x,306,title,3.6,bold=True,align="left" if x==387 else "right")
    for i,(label,actual,allow,where) in enumerate((
        ("Angle (degrees)",run["peak_centre_steering_deg"],v["steering_limit_deg"],run["steering_station_m"]),
        ("Rate (degrees/s)",run["peak_centre_rate_deg_s"],v["steering_rate_deg_s"],run["rate_station_m"]))):
        y=295-i*10
        page.text(387,y,label,3.8)
        for x,val in ((481,actual),(523,allow),(575,where)):
            page.text(x,y,f"{val:,.3f}",3.8,width=34,align="right",bold=actual>allow)
    page.text(387,273,f'Inner wheel peak {run["peak_inner_steering_deg"]:.2f}°    /    '
              "steering limits apply to the axle centre",3.6,width=186)
    page.line([(378,263),(584,263)])
    page.text(387,251,f'BODY GAP   /   REQUIRED {v["clearance_m"]:.3f} m',4.4,bold=True)
    for x,title in ((387,"Boundary"),(472,"Lower"),(508,"Sampled"),(543,"Station"),(549,"Check")):
        page.text(x,239,title,3.6,bold=True,align="left" if x in (387,549) else "right")
    page.line([(387,235),(575,235)],"dimension",DIM)
    ranked=sorted(run["checks"].items(),key=lambda z:z[1]["lower_gap_m"])
    for i,(name,check) in enumerate(ranked[:6]):
        y=225-10*i
        page.text(387,y,name,3.7,width=48)
        for x,field in ((472,"lower_gap_m"),(508,"observed_gap_m"),(543,"observed_station_m")):
            page.text(x,y,f'{check[field]:,.4f}',3.8,align="right",width=32)
        page.text(549,y,check["status"].title(),3.7,bold=check["status"]!="clear",width=28)
    page.text(387,163,"Up to six nearest limits. The station refers to the sampled gap.",3.6,width=186)
    page.text(387,152,f'Motion error bound {run["max_motion_bound_m"]*1000:.3f} mm per interval.'
              " The outer cover can be wider.",3.5,width=186)
    page.text(387,141,"Flagged    /    "+("    /    ".join(run["flags"]) or "No flags from supplied limits"),
              3.7,bold=True,width=186)
    page.line([(378,131),(584,131)])
    page.text(387,118,"ASSOCIATED EARTHWORKS",4.2,bold=True)
    page.text(387,107,road["design"]+"    /    "+road["road_source"],3.7,width=185)
    page.text(387,95,f'Cut {quantities["cut_m3"]:,.3f} m³    /    fill {quantities["fill_m3"]:,.3f} m³',
              4.2,bold=True,width=186)
    page.text(387,83,"The pavement check uses the road strip and assumed end extensions.",3.6,width=186)
    page.text(387,72,"It excludes extra usable platform area, berms and vertical clearances.",3.6,width=186)
    page.text(387,61,"Zero gap includes contact and travel beyond the strip.",3.6,width=186)
    page.text(387,50,"Review assumptions, entry conditions and driver path independently.",3.6,bold=True,width=186)


def _csd_sheet(canvas,report,data):
    """Show traversal order on the mapped polygon and comparison in source axes."""
    polygon=data["boundary"]
    rows=data["vectors"]
    x0,y0,x1,y1=bounds(polygon)
    minimum=max(1.,1000*(x1-x0)/256,1000*(y1-y0)/172)
    order=10**floor(log10(minimum))
    scale=next(order*v for v in (1.,1.25,1.5,2.,2.5,4.,5.,7.5,10.) if order*v>=minimum)
    title="BOUNDARY RECORD   /   "+data["title"]
    page=_Sheet(canvas,report,"A2","CC-001",title,scale)
    page.text(19,373,data["source"],3.65,width=308)
    page.text(19,362,f'{data["date"]}    /    {data["record"]}    /    Parcel {data["id"]}    /    '
              f'{len(rows)} lines    /    {data["target_crs"]}',3.7,width=306)
    page.line([(336,42),(336,385)])
    page.text(319,346,"N",4,bold=True,align="centre")
    page.line([(319,332),(319,343)])
    page.line([(317,339),(319,343),(321,339)])
    pts=[(171+(x-(x0+x1)*.5)*1000/scale,247+(y-(y0+y1)*.5)*1000/scale) for x,y in polygon]
    page.shade(pts,False)
    orientation=-1 if data["clockwise"] else 1
    markers=list(pts)
    def safe(u,v):
        for (x,y),(a,b) in pairs(pts):
            dx,dy=a-x,b-y
            t=max(0,min(1,((u-x)*dx+(v-y)*dy)/(dx*dx+dy*dy)))
            if (u-x-t*dx)**2+(v-y-t*dy)**2<4.5**2:
                return False
        return True
    for (a,b),row in zip(pairs(pts),rows):
        x,y=a
        dx,dy=b[0]-x,b[1]-y
        length=(dx*dx+dy*dy)**.5
        page.line([a,b],"cut" if row["flags"] else "edge",INK,bool(row["flags"]))
        if len(rows)<=100:
            page.frame(x-.7,y-.7,x+.7,y+.7)
        if len(rows)>48:
            continue
        p,q=x+.5*dx,y+.5*dy
        def candidates():
            for offset in (6,13,20,-8,-15,27,-22):
                yield p+orientation*offset*dy/length,q-orientation*offset*dx/length,length<10 or abs(offset)>7
            # The normal for a tiny corner return can follow its neighbour.
            # Seek a diagonal leader instead of omitting the label.
            for radius in (10,15,23,30):
                for angle in range(0,360,30):
                    yield p+radius*cos(radians(angle)),q+radius*sin(radians(angle)),True
        for lx,ly,leader in candidates():
            if not (24<=lx<=312 and 145<=ly<=351) or any(
                    abs(u-lx)<11 and abs(v-ly)<5.5 for u,v in markers) or not safe(lx,ly):
                continue
            if leader:
                page.line([(p,q),(lx,ly)],"dimension",DIM)
            page.text(lx,ly-1.25,str(row["number"]),3.7,bold=True,halo=True,align="centre")
            markers.append((lx,ly))
            break
    page.line([(19,137),(327,137)])
    page.text(19,126,"Squares mark recorded corners. Dashes flag a vector for review.",3.6,width=214)
    page.ruler(252,127)
    page.text(19,111,"COORDINATE AREA   /   m²",4.2,bold=True)
    for x,value,field in ((19,"Stated","stated_area_m2"),(93,"Source grid","source_area_m2"),
                          (169,"Grid minus stated","difference_m2"),(251,"Study grid","area_m2")):
        page.text(x,100,value,3.7)
        page.text(x,87,f'{data[field]:,.6f}',5.3,bold=True,width=71)
    page.line([(19,80),(327,80)])
    page.text(19,69,f'Input   {data["source_crs"]}   /   {data["input_axes"].replace("_",", ")} in metres'
              f'       Study   {data["target_crs"]}   /   east, north in metres',3.6,width=306)
    page.text(19,60,"Lines connect the projected marks. Labels refer to the source vector schedule.",3.6,width=306)
    page.text(19,51,f'Unassessed interests   {data["interests_unassessed"]}.    '
              "Confirm title, survey control and planning rules independently.",3.6,width=307,bold=True)
    page.text(345,372,"VECTOR CHECK   /   "+data["source_crs"],4.7,bold=True)
    page.text(345,361,f'Grid minus printed values. Raw distance basis   {data["distance_basis"]}.',3.6,width=228)
    for x,text in ((345,"Line"),(358,"Vector"),(398,"Dir"),(417,"Raw m"),(444,"Grid m"),(471,"Diff m"),
                   (498,"Raw °"),(525,"Grid °"),(552,"Diff °")):
        page.text(x,350,text,3.6,bold=True)
    page.line([(344,346),(576,346)])
    for i,r in enumerate(rows[:16]):
        y=337-i*10
        bold=bool(r["flags"])
        page.text(345,y,r["number"],3.6,bold=bold)
        page.text(358,y,r["id"],3.6,width=37,bold=bold)
        page.text(398,y,"R" if r["reversed"] else "F",3.6,bold=bold)
        fields=["raw_m","grid_m","difference_m","raw_deg","grid_deg","difference_deg"]
        for j,field in enumerate(fields):
            page.text(434+27*j,y,f'{r[field]:.4f}',3.6,bold=bold,align="right",width=25.5)
    y=336-10*min(16,len(rows))
    page.line([(344,y+4),(576,y+4)])
    page.text(345,y-6,"F follows the record. R reverses travel only. Bold rows exceed exercise limits.",3.5,width=232)
    page.text(345,y-16,("First 16 lines. " if len(rows)>16 else "")+
              "See csd-vectors.csv for all marks, directions and coordinates.",3.5,width=231)
    if len(rows)<=10:
        page.text(345,229,"START MARKS   /   "+data["target_crs"]+"   /   metres",4,bold=True)
        for i,(row,(x,y)) in enumerate(zip(rows,polygon)):
            ox=345+(i//5)*118
            oy=217-(i%5)*10
            page.text(ox,oy,str(i+1),3.6,bold=True)
            page.text(ox+9,oy,row["start"],3.5,width=31)
            page.text(ox+77,oy,f"{x:.3f}",3.6,align="right",width=35)
            page.text(ox+114,oy,f"{y:.3f}",3.6,align="right",width=35)
    page.line([(336,152),(584,152)])
    page.text(345,140,"RAW TRAVERSE   /   UNADJUSTED",4.2,bold=True)
    page.text(345,128,f'East {data["closure_east_m"]:+.5f} m      North {data["closure_north_m"]:+.5f} m'
              f'      Gap {data["closure_m"]:.5f} m',4.2,bold=True,width=230)
    page.text(345,116,"The sum uses the original bearings and distances without scale correction.",3.6,width=230)
    limits=data["limits"]
    page.text(345,105,limits["source"],3.6,width=230)
    page.text(345,94,f'Limits    Distance {limits["max_grid_vector_difference_m"]:g} m'
              f'    Bearing {limits["max_bearing_difference_deg"]:g}°    Gap {limits["max_closure_m"]:g} m'
              f'    Area {limits["max_area_difference_m2"]:g} m²',3.6,width=230)
    page.line([(344,86),(576,86)])
    approved=data["planning_available"]
    verdict="EXERCISE LIMITS MET" if approved else "SITE STUDY BLOCKED   /   REVIEW THE RECORDS"
    page.text(345,74,verdict,4.2,bold=True,width=230)
    page.text(345,62,"The screen makes no survey class, title or legal boundary determination.",3.6,width=230)
    page.text(345,51,"The project thresholds apply only to this comparison.",3.6,width=230)
    canvas.showPage()


def _geoid_sheet(canvas,report,data):
    """One interpolation cell and a table of separate mark and ground levels."""
    rows=list(data["points"].values())
    refs=[r for r in rows if r["role"]=="reference"]
    first=(refs or rows)[0]
    page=_Sheet(canvas,report,"A2","CV-001","VERTICAL REFERENCE   /   "+data["model"],None)
    page.line([(214,42),(214,385)])
    page.text(19,372,"ONE GRID CELL    /    "+first["id"],4.6,bold=True,width=182)
    page.text(19,360,"One arcminute each way. The diagram has no ground scale.",3.5,width=183)
    page.text(19,349,"Grid separation N in metres. Each weight is a fraction.",3.5,width=183)
    details=first["interpolation"]
    weights=details["weights"]
    u,v=weights[1]+weights[3],weights[2]+weights[3]
    x0,x1,y0,y1=46,176,188,318
    x=x0+(x1-x0)*u
    y=y1-(y1-y0)*v
    page.shade([(x0,y0),(x,y0),(x,y),(x0,y)],False)
    for a,b in (((x0,y),(x1,y)),((x,y0),(x,y1))):
        page.line([a,b],"dimension",DIM,True)
    page.frame(x0,y0,x1,y1)
    page.line([(x-2,y-2),(x+2,y+2)],"cut")
    page.line([(x-2,y+2),(x+2,y-2)],"cut")
    for i,tag in enumerate(data["node_order"]):
        ax=x1 if i%2 else x0
        ay=y0 if i>1 else y1
        page.frame(ax-1,ay-1,ax+1,ay+1)
        level=details["node_offsets_m"][i]
        page.text(ax,ay+(14 if i<2 else -10),f"{tag}    {level:.5f} m",3.8,bold=True,align="centre")
        page.text(ax,ay+(6 if i<2 else -18),f"Weight  {weights[i]:.6f}",3.4,align="centre")
    page.text(111,155,f'East fraction {u:.6f}    /    South fraction {v:.6f}',3.7,align="centre")
    c,r=details["northwest_col_row"]
    page.text(111,145,f'Northwest sample    /    column {c}, row {r}    /    index starts at 0',3.4,
              align="centre",width=182)
    page.line([(19,137),(205,137)])
    page.text(19,125,"HEIGHT CALCULATION    /    m",4.2,bold=True)
    lon,lat,h=first["lon_lat_h"]
    page.text(19,114,f'{lon:.9f}° E     {abs(lat):.9f}° S',3.7)
    for j,(tag,value) in enumerate((("Ellipsoid height h",h),("Weighted separation N",first["separation_m"]),
                                    ("Datum height h minus N",first["height_m"]))):
        page.text(19,102-12*j,tag,4.1,bold=j==2)
        page.text(196,102-12*j,f"{value:.6f}",4.4,align="right",bold=j==2)
    page.line([(19,70),(205,70)])
    page.text(19,59,first["source"],3.5,width=183)
    page.text(19,50,"Full observation table and weights in heights.csv",3.5,bold=True)
    page.text(223,372,f'{data["input_crs"]}    /    {data["target_crs"]}    /    {data["vertical_crs"]}',
              4.6,bold=True)
    page.text(223,360,report["frame"]["source"],3.7,width=347)
    page.text(223,348,data["source"],3.5,width=347)
    columns=((223,"Point"),(267,"Role"),(324,"h   m"),(358,"N   m"),(394,"h - N   m"),
             (432,"Ground   m"),(473,"XY error   mm"),(520,"H error   mm"),(568,"Test shift   mm"))
    for j,(a,tag) in enumerate(columns):
        page.text(a,331,tag,3.6,bold=True,align="left" if j<2 else "right")
    page.line([(221,327),(574,327)])
    for i,item in enumerate(rows[:12]):
        y=317-11*i
        bold=not item.get("within_limits",True)
        page.text(223,y,item["id"],3.7,bold=bold,width=41)
        page.text(267,y,item["role"].title(),3.6,bold=bold,width=26)
        values=(item["lon_lat_h"][2],item["separation_m"],item["height_m"],item.get("ground_m"),
                item.get("horizontal_error_m"),item.get("height_residual_m"),
                item.get("sensitivity",{}).get("max_change_m"))
        for j,val in enumerate(values):
            text="-" if val is None else (f"{val:.5f}" if j<4 else f"{val*1000:+.3f}" if j==5 else f"{val*1000:.3f}")
            page.text(columns[j+2][0],y,text,3.6,bold=bold,align="right",width=30)
    q=315-11*min(len(rows),12)
    page.line([(221,q+5),(574,q+5)])
    page.text(223,q-5,("First 12 observations. " if len(rows)>12 else "")+
              "H error compares h - N to the supplied height. Ground includes the separate signed offset.",3.6,width=342)
    page.text(223,q-16,"Test shift is the largest vertical change within the assumed input ranges.",3.6,width=342)
    n=215 if len(rows)<=6 else 150
    page.line([(214,n+8),(584,n+8)])
    verdict="REFERENCE LIMITS MET" if data["eligible_for_link"] else "REVIEW BEFORE TERRAIN USE"
    page.text(223,n-6,verdict,4.5,bold=True)
    limits=data["limits"]
    page.text(223,n-18,f'{len(refs)} reference points    /    Horizontal limit {limits["horizontal_m"]*1000:g} mm'
              f'    /    Height limit {limits["height_m"]*1000:g} mm    /    '
              f'{len(data.get("terrain_observation_ids",[]))} linked observations',3.7,width=345)
    page.text(223,n-29,limits["source"],3.5,width=346)
    if n>200:
        page.text(223,165,"OBSERVATION POSITIONS   /   PROJECTED METRES",4.1,bold=True)
        for i,item in enumerate((refs or rows)[:4]):
            y=153-11*i
            page.text(223,y,item["id"],3.7,width=42)
            page.text(269,y,f'E   {item["xy_m"][0]:,.4f}',3.7)
            page.text(325,y,f'N   {item["xy_m"][1]:,.4f}',3.7)
            page.text(384,y,item["source"],3.6,width=187)
    page.line([(214,112),(584,112)])
    page.text(223,100,"BASIS AND LIMITS",4.2,bold=True)
    test=data["sensitivity"]
    if test:
        page.text(223,89,test["source"],3.6,width=344)
        page.text(223,78,f'Angle ranges   {test["longitude_arcsec"]:g} / {test["latitude_arcsec"]:g} arcsec'
                  f'     Height ranges   h {test["ellipsoid_m"]:g}, N {test["separation_m"]:g}, '
                  f'offset {test["ground_offset_m"]:g} m',3.6,width=344)
    page.text(223,66,"Test ranges exclude horizontal movement of the terrain and its interpolation error.",3.6,width=344)
    verified=report.get("geoid_source",{}).get("verified_pinned_source")
    check="Full source SHA-256 checked" if verified else "Supplied extract. Verify against the full source"
    page.text(223,54,check+"    /    "+data["model_file"],3.6,bold=True,width=345)
    canvas.showPage()
