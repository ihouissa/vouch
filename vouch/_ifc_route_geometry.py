"""Checked IFC4.3 curve geometry for horizontal and vertical design layouts.

Lengths along a slope and a vertical parabola are geometric, whereas the
corresponding business segment stores horizontal length. A negative geometric
length reverses a circle. All start measures use the start of the parent.
"""
from math import asinh,atan,atanh,cos,dist,hypot,isclose,sin

from ._alignment import _angle
from ._exchange_geometry import number,vector
from ._step_reader import Entity
from ._step_write import _list,_real


def _profile_length(row):
    g,h = row["start_grade"],row["end_grade"]
    length = row["length_m"]
    if g==h:
        return length*hypot(1,g)
    # Integrate sqrt(1 + grade^2). Rewriting the divided differences
    # avoids subtracting nearly equal products when the grade barely changes.
    delta = h-g
    total = hypot(1,g)+hypot(1,h)
    avg = (total+(g+h)**2/total)/2
    change = 2*atanh(delta/total) if abs(delta)<.5 else asinh(h)-asinh(g)
    return length*(avg+change/delta)/2


def _segment(rows,i,plan):
    row = rows[i]
    if plan:
        angle = row["direction_rad"]
        point = row["point_m"]
        r = row["radius_m"]
        length = -row["length_m"] if r<0 else row["length_m"]
    else:
        angle = atan(row["start_grade"])
        point = [row["station_m"],row["height_m"]]
        length = _profile_length(row)
    if i==len(rows)-1:
        transition = ".DISCONTINUOUS."
    else:
        if plan:
            heading = angle+(row["length_m"]/r if r else 0.)
            gap = _angle(rows[i+1]["direction_rad"]-heading)
        else:
            gap = atan(rows[i+1]["start_grade"])-atan(row["end_grade"])
        transition = ".CONTSAMEGRADIENT." if abs(gap)<1e-10 else ".CONTINUOUS."
    return point,(cos(angle),sin(angle)),length,transition


def _parent(f,row,plan):
    if plan and row["radius_m"]:
        origin = f.distinct("IFCAXIS2PLACEMENT2D",f.point((0,0)),f.direction((1,0)))
        return f.distinct("IFCCIRCLE",origin,_real(abs(row["radius_m"])))
    if not plan and row["start_grade"]!=row["end_grade"]:
        origin = f.distinct("IFCAXIS2PLACEMENT2D",f.point((0,0)),f.direction((1,0)))
        c = (row["end_grade"]-row["start_grade"])/(2*row["length_m"])
        coefficients = _list(map(_real,(row["height_m"],row["start_grade"],c)))
        return f.distinct("IFCPOLYNOMIALCURVE",origin,"(0.,1.)",coefficients,"$")
    tangent = f.distinct("IFCVECTOR",f.direction((1,0)),"1.")
    return f.distinct("IFCLINE",f.point((0,0)),tangent)


def write_curves(f,context,axis):
    """Share every segment between the ordered curve and its design product."""
    if not axis.get("geometry"):
        # Some consumers resolve the root placement even for a logical layout.
        return f.placement(),"$",{}
    context = f.distinct("IFCGEOMETRICREPRESENTATIONSUBCONTEXT","'Axis'","'Model'","*","*","*","*",
                         context,"$",".MODEL_VIEW.","$")
    def shape(reps):
        return f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list(reps))
    def rep(name,kind,ref):
        return f.add("IFCSHAPEREPRESENTATION",context,name,kind,_list([ref]))
    details = {}
    def parts(kind):
        plan = kind=="horizontal"
        rows = axis[kind]["segments"]
        items = []
        for i,row in enumerate(rows):
            point,direction,length,transition = _segment(rows,i,plan)
            placement = f.distinct("IFCAXIS2PLACEMENT2D",f.point(point),f.direction(direction))
            parent = _parent(f,row,plan)
            item = f.add("IFCCURVESEGMENT",transition,placement,"IFCLENGTHMEASURE(0.)",
                         "IFCLENGTHMEASURE("+_real(length)+")",parent)
            details[kind,i] = shape([rep("'Axis'","'Segment'",item)])
            items.append(item)
        return _list(items)
    # Do not assert the absence of self-intersections from local continuity.
    plan = f.add("IFCCOMPOSITECURVE",parts("horizontal"),".U.")
    name = "'FootPrint'" if "vertical" in axis else "'Axis'"
    reps = [rep(name,"'Curve2D'",plan)]
    if "vertical" in axis:
        curve = f.add("IFCGRADIENTCURVE",parts("vertical"),".U.",plan,"$")
        reps.append(rep("'Axis'","'Curve3D'",curve))
    return f.placement(),shape(reps),details


def _require(ok,message):
    if not ok:
        raise ValueError("Alignment geometry conflicts with "+message)


def _near(a,b):
    return isclose(number(a),b,abs_tol=1e-9,rel_tol=1e-12)


def _axis(reader,ref,point=(0.,0.),direction=(1.,0.)):
    item = reader.record(ref,"IFCAXIS2PLACEMENT2D")
    _require(len(item.args)==2 and dist(reader.point(item[0],2),point)<=1e-8,"the segment position")
    axis = (1.,0.) if item[1] is None else reader.direction(item[1],2)
    _require(dist(axis,direction)<=1e-10,"the segment tangent")


def _length(reader,entity):
    _require(isinstance(entity,Entity) and entity.name=="IFCLENGTHMEASURE" and len(entity.args)==1,
             "the length-based trim convention")
    return number(entity[0])*reader.factor


def _check_segment(reader,ref,rows,i,plan):
    row = rows[i]
    e = reader.record(ref,"IFCCURVESEGMENT")
    point,direction,length,transition = _segment(rows,i,plan)
    _require(len(e.args)==5 and (e[0]==transition or
             e[0]==".CONTINUOUS." and transition==".CONTSAMEGRADIENT."),"the transition")
    _axis(reader,e[1],point,direction)
    measured = _length(reader,e[3])
    _require(_length(reader,e[2])==0 and (measured==0 if not length else _near(measured,length)),
             "the signed curve length")
    if plan and row["radius_m"]:
        item = reader.record(e[4],"IFCCIRCLE")
        _axis(reader,item[0])
        _require(len(item.args)==2 and _near(number(item[1])*reader.factor,abs(row["radius_m"])),
                 "the horizontal radius")
    elif not plan and row["start_grade"]!=row["end_grade"]:
        item = reader.record(e[4],"IFCPOLYNOMIALCURVE")
        _axis(reader,item[0])
        _require(len(item.args)==4 and vector(item[1],2)==(0.,1.) and item[3] is None,"the profile axes")
        a,b,c = vector(item[2])
        length = row["length_m"]
        _require(_near(a*reader.factor,row["height_m"]) and abs(b-row["start_grade"])*length<=1e-8
                 and abs(b+2*c*length/reader.factor-row["end_grade"])*length<=1e-8,"the profile coefficients")
    else:
        item = reader.record(e[4],"IFCLINE")
        axis = reader.record(item[1],"IFCVECTOR")
        _require(len(item.args)==2 and reader.point(item[0],2)==(0.,0.) and len(axis.args)==2
                 and reader.direction(axis[0],2)==(1.,0.) and number(axis[1])==1.,"the line parent")


def check_curves(reader,context,axis,product,details):
    """Reject mismatched, reordered or partly attached geometry on import."""
    if product[6] is None:
        _require(all(e[6] is None for e in details.values()),"the absent route shape")
        return
    def reps(e):
        _require(e[5] is not None and e[6] is not None,"a placed curve representation")
        definition = reader.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
        result = {}
        for ref in definition[2]:
            rep = reader.record(ref,"IFCSHAPEREPRESENTATION")
            key = (rep[1],rep[2])
            c = reader.record(rep[0])
            if c.name=="IFCGEOMETRICREPRESENTATIONSUBCONTEXT":
                _require(c[6]==context and len(c.args)==10 and c[8]==".MODEL_VIEW."
                         and c.args[2:6]==("*",)*4,"the axis context")
            else:
                _require(rep[0]==context,"the model context")
            _require(len(rep.args)==4 and key not in result and len(rep[3])==1,"the shape items")
            result[key] = rep[3][0]
        return result
    root = reps(product)
    plan_key = ("FootPrint" if "vertical" in axis else "Axis","Curve2D")
    keys = {plan_key}
    if "vertical" in axis:
        keys.add(("Axis","Curve3D"))
    _require(root.keys()==keys,"the plan and profile identifiers")
    curves = {"horizontal":reader.record(root[plan_key],"IFCCOMPOSITECURVE")}
    _require(len(curves["horizontal"].args)==2,"the horizontal curve fields")
    if "vertical" in axis:
        v = reader.record(root["Axis","Curve3D"],"IFCGRADIENTCURVE")
        _require(len(v.args)==4 and v[2]==root[plan_key] and v[3] is None,"the horizontal base curve")
        curves["vertical"] = v
    attached = any(e[6] is not None for e in details.values())
    used = set()
    for kind,curve in curves.items():
        rows = axis[kind]["segments"]
        _require(len(curve[0])==len(rows) and curve[1] in (".F.",".U."),"the ordered curve segment list")
        for i,ref in enumerate(curve[0]):
            _require(ref not in used,"the unique segment mapping")
            used.add(ref)
            if attached:
                _require(reps(details[kind,i])=={("Axis","Segment"):ref},"the segment reference")
            _check_segment(reader,ref,rows,i,kind=="horizontal")
    axis["geometry"] = True
    if not attached:
        reader.warnings.append("Re-export will link each route segment to its checked curve geometry.")
