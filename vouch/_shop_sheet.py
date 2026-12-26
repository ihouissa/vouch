"""A2 model-space plate sheet. DXF dimensions are review marks from LINE and TEXT primitives."""
from math import ceil,dist,fsum,isclose
import re

from ._dxf import dxf
from ._dxf_plan import read_plan_dxf

_LAYERS = ("BORDER","SCHEDULE","TITLE","FACE","BORE","CENTRE","EDGE","HIDDEN","DIMENSION","LABEL",
           "PREPARATION","BREAK")
_SCALES = (1,1.25,1.5,2,2.5,3,4,5,6,8,10,12,15,20,25,30,40,50,75,100,125,150,200,250)


def _dimension(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") if abs(value)>=.0005 else "0"


def _short(value,limit):
    if not isinstance(value,str) or len(value)>limit or not re.fullmatch(r"[A-Za-z0-9 _+./(),#\-]+",value):
        return "SEE MARKS.CSV"
    return value


def _scale(view):
    for den in _SCALES:
        u,v,t = (view[k+"_mm"]/den for k in "uvw")
        if u<=476 and v<=124 and t<=21:
            if (u<25 or v<4 or t<.25 or any(h["diameter_mm"]/den<1 for h in view["holes"])):
                break
            return den
    raise ValueError("The plate, thickness or hole is outside the A2 review scale limits")


class _Paper:
    """Coordinates in paper millimetres. Convert all marks to full-size model coordinates once."""
    def __init__(self,den):
        self.den = den
        self.items = []

    def point(self,p):
        if not 0<=p[0]<=594 or not 0<=p[1]<=420:
            raise ValueError("Shop geometry exceeds the page")
        return (p[0]*self.den/1000,p[1]*self.den/1000,0.)

    def line(self,layer,a,b):
        self.items.append(("LINE",layer,(self.point(a),self.point(b))))

    def loop(self,layer,points):
        self.items.append(("LWPOLYLINE",layer,[self.point(p) for p in points]))

    def ring(self,layer,p,radius):
        self.items.append(("CIRCLE",layer,(self.point(p),radius*self.den/1000)))

    def text(self,layer,x,y,label,size=3.5,centre=False,vertical=False):
        self.items.append(("TEXT",layer,(self.point((x,y)),label,size*self.den/1000,
                                        90 if vertical else 0,"centre" if centre else "left")))

    def tick(self,x,y):
        self.line("DIMENSION",(x-1.6,y-1.6),(x+1.6,y+1.6))

    def dimensions(self,origin,edge,view):
        left,bottom = origin
        u,v,t = (view[k+"_mm"]/self.den for k in "uvw")
        right,top = left+u,bottom+v
        # Overall U and V are the extents of the projected shape, independent of the stock box.
        for x in (left,right):
            self.line("DIMENSION",(x,top+2),(x,381))
            self.tick(x,378)
        self.line("DIMENSION",(left-2,378),(right+2,378))
        self.text("DIMENSION",(left+right)/2,382,_dimension(view["u_mm"]),4,True)
        for y in (bottom,top):
            self.line("DIMENSION",(left-19,y),(left-2,y))
            self.tick(left-16,y)
        self.line("DIMENSION",(left-16,bottom-2),(left-16,top+2))
        self.text("DIMENSION",left-20,(bottom+top)/2,_dimension(view["v_mm"]),4,True,True)
        for y in (edge,edge+t):
            self.line("DIMENSION",(right+2,y),(right+10,y))
        self.line("DIMENSION",(right+8,edge),(right+8,edge+t))
        self.text("DIMENSION",right+13,edge+t/2-1.5,"T "+_dimension(view["w_mm"]),3.6)
        self.text("LABEL",left-4,bottom-6,"O",3.2,True)

    def face(self,view):
        length,breadth,t = (view[k+"_mm"]/self.den for k in "uvw")
        left,bottom,edge = 284-length/2,291-breadth/2,183-t/2

        def at(p):
            return (left+p[0]/self.den,bottom+p[1]/self.den)

        outer = view["face"]
        if "points_mm" in outer:
            self.loop("FACE",[at(p) for p in outer["points_mm"]])
        else:
            self.ring("FACE",at(outer["centre_mm"]),outer["diameter_mm"]/(2*self.den))
        offsets = set()
        labels = {False:[],True:[]}
        for h in view["holes"]:
            x,y = at(h["centre_mm"])
            r = h["diameter_mm"]/(2*self.den)
            if min(x-left,left+length-x)<3.:
                raise ValueError("The hole label would cross an extension line at the selected scale")
            self.ring("BORE",(x,y),r)
            self.line("CENTRE",(x-r-.65,y),(x+r+.65,y))
            self.line("CENTRE",(x,y-r-.65),(x,y+r+.65))
            high = y>=291
            if any(abs(x-v)<5.5 for v in labels[high]):
                raise ValueError("Two shop hole labels would coincide at the selected scale")
            for neighbour in view["holes"]:
                if neighbour is h:
                    continue
                other_x,other_y = at(neighbour["centre_mm"])
                in_path = other_y>y if high else other_y<y
                if in_path and abs(x-other_x)<neighbour["diameter_mm"]/(2*self.den)+.65:
                    raise ValueError("The shop leader would cross another opening")
            labels[high].append(x)
            sign = 1 if high else -1
            limit = bottom+(breadth if high else 0)
            self.line("CENTRE",(x,y+sign*(r+.65)),(x,limit+sign*4))
            self.text("LABEL",x,limit+(5.3 if high else -8.),h["number"],2.7,True)
            offsets.update((x-r,x+r))
        self.loop("EDGE",[(left+p/self.den,edge+q/self.den) for p,q in view["edge_mm"]])
        count = ceil(t/3)
        for x in sorted(offsets):
            # One short dash marks a projected bore edge on a thin sheet.
            for i in range(count):
                self.line("HIDDEN",(x,edge+i*t/count),(x,edge+(i+.7)*t/count))
        self.dimensions((left,bottom),edge,view)
        self.text("LABEL",18,396,"FACE   /   +U RIGHT   /   +V UP   /   O AT LOWER LEFT OF EXTENTS",3.7)
        self.text("LABEL",454,396,"VALUES IN MM   /   DO NOT SCALE",3.5)
        label = "EDGE   /   +U RIGHT   /   +W UP"
        if view["holes"]:
            label += "   /   PROJECTED BORE EDGES"
        if view["ends"]:
            label += "   /   SEE END OFFSETS BELOW"
        self.text("LABEL",18,205,label,3.7)
        return dict(face_origin_mm=[left*self.den,bottom*self.den],edge_origin_mm=[left*self.den,edge*self.den])

    def border(self,mark,job,detail=False):
        # Match the A2 frame and title geometry of the warehouse sheets.
        self.loop("BORDER",[(10,10),(584,10),(584,410),(10,410)])
        for y in (44,154):
            self.line("BORDER",(10,y),(584,y))
        for x in (310,446,516):
            self.line("BORDER",(x,10),(x,44))
        self.line("BORDER",(233,44),(233,154))
        self.text("TITLE",18,29,"VOUCH   /   "+("END DETAIL" if detail else "PLATE REVIEW"),7)
        self.text("TITLE",18,17,"Review only. No construction or fabrication approval.",4)
        self.text("TITLE",317,30,"MODEL  "+job["model_sha256"][:16].upper(),4)
        self.text("TITLE",317,17,"A2   /   DIMENSIONS IN MM",4)
        scale = f"{1/self.den:g}:1" if detail else f"1:{self.den:g}"
        self.text("TITLE",453,30,"SCALE  "+scale,3.6)
        self.text("TITLE",453,17,"REV  "+job["revision"],3.6)
        self.text("TITLE",523,22,mark["mark"],5.3)

    def summary(self,mark,view):
        self.text("SCHEDULE",18,140,"PART   /   "+mark["mark"],5.2)
        lines = [
            f'QUANTITY  {mark["quantity"]}    /    ASSEMBLIES  {mark["assembly_count"]}',
            "MATERIAL   "+_short(mark["material"],35),
            "REPRESENTATIVE   "+_short(mark["example"],37),
            "U   "+_dimension(view["u_mm"])+"     V   "+_dimension(view["v_mm"])+"     T   "+_dimension(view["w_mm"]),
            f'NET VOLUME EACH   {mark["net_volume_m3"]:.9f} m3',
            "Use marks.csv for all parts and material records.",
            "Confirm grades, tolerances, fits and cut allowances."
        ]
        for i,label in enumerate(lines):
            self.text("SCHEDULE",18,124-11*i,label,3.45)
        if view["ends"]:
            self.text("SCHEDULE",243,140,"END CUTS   /   U POSITION BY THICKNESS",5.)
            headers = ("END","AT W = 0","AT W = T","SHIFT","ANGLE DEG")
            for x,label in zip((243,305,375,449,512),headers):
                self.text("SCHEDULE",x,121,label)
            for i,info in enumerate(view["ends"]):
                items = [info["end"].upper(),*(_dimension(info[k]) for k in ("low_mm","high_mm","offset_mm","angle_deg"))]
                for x,value in zip((243,305,375,449,512),items):
                    self.text("SCHEDULE",x,106-12*i,value)
            self.text("SCHEDULE",243,74,"Positive shift moves towards +U from W = 0 to W = T.")
            self.text("SCHEDULE",243,60,"Angle from +W towards +U. See edge view for the finished section.")
            return
        holes = view["holes"]
        if holes:
            title = f'THROUGH HOLES   /   {len(holes)} CENTRES FROM O'
            rows = [(h["number"],*h["centre_mm"],h["diameter_mm"]) for h in holes]
        elif "points_mm" in view["face"]:
            title = "OUTLINE   /   VERTICES FROM O IN EDGE ORDER"
            rows = [(f"{i:02d}",*p) for i,p in enumerate(view["face"]["points_mm"],1)]
        else:
            title = "OUTLINE   /   CIRCLE CENTRE FROM O"
            rows = [("01",*view["face"]["centre_mm"],view["face"]["diameter_mm"])]
        self.text("SCHEDULE",243,140,title,5.)
        for col in range(ceil(len(rows)/6)):
            x = 243+171*col
            headers = ("NO.","U","V","DIA")[:len(rows[0])]
            for d,label in zip((0,25,75,125),headers):
                self.text("SCHEDULE",x+d,124,label)
            self.line("SCHEDULE",(x,121),(x+153,121))
            for r,row in enumerate(rows[col*6:col*6+6]):
                for i,(d,value) in enumerate(zip((0,25,75,125),row)):
                    self.text("SCHEDULE",x+d,112-11*r,_dimension(value) if i else value,3.4)


def _reopen(sheet):
    raw = dxf(_LAYERS,len(sheet.items),sheet.items,unit_m=.001,annotations=True)
    parsed = read_plan_dxf(raw,require_z=True)
    if parsed["source_length_to_m"]!=.001 or len(sheet.items)!=len(parsed["entities"]):
        raise ValueError("Shop drawing units or record count changed")
    err = 0.
    layers = {}
    for row,(kind,layer,data) in zip(parsed["entities"],sheet.items,strict=True):
        if (row["type"],row["layer"])!=(kind,layer):
            raise ValueError("Shop drawing component type or layer changed")
        layers.setdefault(layer,[]).append(row)
        if kind=="TEXT":
            p,text,height,angle,anchor = data
            if (row["text"]!=text or row["rotation_deg"]!=angle or row["justification"]!=[int(anchor=="centre"),0]):
                raise ValueError("Shop drawing text changed")
            err = max(err,dist(row["points"][0],p),abs(row["height_m"]-height))
            if anchor=="centre":
                err = max(err,dist(row["alignment_m"],p))
        elif kind=="CIRCLE":
            err = max(err,dist(row["centre_m"],data[0]),abs(row["radius_m"]-data[1]))
        else:
            err = max(err,*(dist(p,q) for p,q in zip(row["points"],data,strict=True)))
    if err>1e-9:
        raise ValueError("A shop point moved on DXF replay")
    return raw,layers,dict(sha256=parsed["source_sha256"],records=len(sheet.items),max_point_error_m=err)


def render(mark,job,view):
    sheet = _Paper(_scale(view))
    sheet.border(mark,job)
    origins = sheet.face(view)
    sheet.summary(mark,view)
    raw,layers,check = _reopen(sheet)
    face, = layers["FACE"]
    edge, = layers["EDGE"]
    bores = layers.get("BORE",[])
    area = face["area_m2"]-fsum(h["area_m2"] for h in bores)
    volume = edge["area_m2"]*view["v_mm"]/1000 if view["ends"] else area*view["w_mm"]/1000
    if (len(bores)!=len(view["holes"]) or
            not isclose(volume,mark["net_volume_m3"],rel_tol=1e-8,abs_tol=1e-13)):
        raise ValueError("Shop sheet extent, through hole or finished volume differs from the source")
    report = dict(**origins,**check,scale_denominator=sheet.den,
                  face_handle=face["handle"],edge_handle=edge["handle"],bore_handles=[row["handle"] for row in bores],
                  recovered_net_volume_m3=volume)
    return raw,report


def end_detail(mark,job,view):
    """Enlarged ends in a second model view. Each cut represents a real line at 1:1 in mm."""
    thickness,length = view["w_mm"],view["u_mm"]
    span = max(abs(item["offset_mm"]) for item in view["ends"])+3*thickness
    factor = next((f for f in (20,10,5,4,2,1) if span*f<=184 and thickness*f<=87),None)
    if factor is None or length<=2*span:
        raise ValueError("The end sections cannot be separated for enlarged details")
    sheet = _Paper(1/factor)
    sheet.border(mark,job,detail=True)
    sheet.summary(mark,view)
    sheet.text("LABEL",18,396,"END PREPARATION   /   +U RIGHT   /   +W UP   /   W = 0 ON THE LOWER FACE",3.7)
    sheet.text("LABEL",449,396,"BREAKS OMIT THE MIDDLE LENGTH",3.5)
    sheet.line("BORDER",(297,154),(297,410-24))
    bottom,top = 283-thickness*factor/2,283+thickness*factor/2
    records = []
    for item,cx,side in zip(view["ends"],(152,439),(1,-1),strict=True):
        low,high = item["low_mm"],item["high_mm"]
        ref = min(low,high) if side==1 else max(low,high)
        edge = cx-side*span*factor/2
        far = cx+side*span*factor/2
        x,y = edge+(low-ref)*factor,edge+(high-ref)*factor
        sheet.text("LABEL",cx,373,item["end"].upper()+"   /   "+_dimension(item["angle_deg"])+" DEG",5,True)
        sheet.line("PREPARATION",(x,bottom),(y,top))
        sheet.line("EDGE",(x,bottom),(far,bottom))
        sheet.line("EDGE",(y,top),(far,top))
        # The break is a CAD annotation. It cannot form a closed cutting contour.
        mid = (top+bottom)/2
        step = min((top-bottom)/5,4.)
        cut = [(far,bottom-2),(far,mid-step),(far-3,mid-step/2),
               (far+3,mid+step/2),(far,mid+step),(far,top+2)]
        for a,b in zip(cut,cut[1:]):
            sheet.line("BREAK",a,b)
        limit = far+side*14
        for height in (bottom,top):
            sheet.line("DIMENSION",(far+side*3,height),(limit+side*2,height))
            sheet.tick(limit,height)
        sheet.line("DIMENSION",(limit,bottom),(limit,top))
        sheet.text("DIMENSION",limit+side*7,mid,"T "+_dimension(thickness),3.8,True,True)
        if abs(x-y)>.05:
            for vertical in (x,y):
                sheet.line("DIMENSION",(vertical,top+2),(vertical,352))
                sheet.tick(vertical,349)
            sheet.line("DIMENSION",(min(x,y)-5,349),(max(x,y)+5,349))
            sheet.text("DIMENSION",(x+y)/2,355,_dimension(item["offset_mm"]),3.7,True)
        sheet.text("LABEL",cx,210,"AT W = 0      U "+_dimension(low),4,True)
        sheet.text("LABEL",cx,195,"AT W = T      U "+_dimension(high),4,True)
        sheet.text("LABEL",cx,175,"SIGNED OFFSET      "+_dimension(item["offset_mm"])+" mm",4,True)
        records.append(dict(end=item["end"],origin_mm=[edge/factor,bottom/factor],origin_u_mm=ref))
    raw,layers,check = _reopen(sheet)
    for row,record,item in zip(layers["PREPARATION"],records,view["ends"],strict=True):
        a,b = row["points"]
        shift = (b[0]-a[0])*1000
        if (abs(shift-item["offset_mm"])>1e-7 or abs((b[1]-a[1])*1000-thickness)>1e-7):
            raise ValueError("A bevel line differs from the source")
        record.update(handle=row["handle"],offset_mm=shift)
    return raw,dict(**check,scale_numerator=factor,ends=records)
