"""IFC4.3 design layouts, ordered segment identities and project aggregation."""
from math import isclose

from ._alignment import alignments
from ._exchange_geometry import IDENTITY,number
from ._ifc43 import SCHEMA
from ._ifc_route_geometry import check_curves,write_curves
from ._step_reader import Entity
from ._step_write import _list,_real,_text

_LAYOUT = {"horizontal":"IFCALIGNMENTHORIZONTAL","vertical":"IFCALIGNMENTVERTICAL"}
_PRODUCTS = ("IFCALIGNMENT",*_LAYOUT.values(),"IFCALIGNMENTSEGMENT")
_ORIGIN = ((0.,0.,0.),IDENTITY)


def _optional(row,k):
    return _text(row[k]) if k in row else "$"


def _write_parameter(f,row,horizontal):
    tags = (_optional(row,"start_tag"),_optional(row,"end_tag"))
    length = row["length_m"]
    if horizontal:
        r = row["radius_m"]
        return f.add("IFCALIGNMENTHORIZONTALSEGMENT",*tags,f.point(row["point_m"]),
                     _real(row["direction_rad"]),_real(r),_real(r),_real(length),"$",
                     ".CIRCULARARC." if r else ".LINE.")
    g,h = row["start_grade"],row["end_grade"]
    return f.add("IFCALIGNMENTVERTICALSEGMENT",*tags,_real(row["station_m"]),_real(length),
                 _real(row["height_m"]),_real(g),_real(h),_real(length/(h-g)) if g!=h else "$",
                 ".PARABOLICARC." if g!=h else ".CONSTANTGRADIENT.")


def write_alignments(f,model,parts,context):
    roots = []
    def nest(key,parent,children):
        f.add("IFCRELNESTS",f.guid("route-nesting",key),"$","$","$",parent,_list(children))
    for key,item in alignments(model).items():
        if f.schema!=SCHEMA:
            raise ValueError("Alignment layouts require IFC4.3 ADD2")
        placement,shape,details = write_curves(f,context,item)
        root = f.add("IFCALIGNMENT",f.guid("route",key,item.get("ifc_guid")),"$",_text(key),
                     _optional(item,"source"),"$",placement,shape,"$")
        roots.append(root)
        layouts = []
        for kind,name in _LAYOUT.items():
            if kind not in item:
                continue
            data = item[kind]
            uid = f.guid("route-layout",[key,kind],data.get("ifc_guid"))
            group = f.add(name,uid,"$",_optional(data,"name"),_optional(data,"description"),"$","$","$")
            layouts.append(group)
            children = []
            for i,row in enumerate(data["segments"]):
                parameter = _write_parameter(f,row,kind=="horizontal")
                identity = f.guid("route-segment",[key,kind,i],row.get("ifc_guid"))
                children.append(f.add("IFCALIGNMENTSEGMENT",identity,"$",_optional(row,"name"),
                                      _optional(row,"description"),"$",placement,details.get((kind,i),"$"),parameter))
            nest([key,kind],group,children)
        nest(key,root,layouts)
        if "facility" in item:
            target = parts[item["facility"]][0]
            f.add("IFCRELPOSITIONS",f.guid("route-facility",key),"$","$","$",root,_list([target]))
    return roots


def _angle_factor(reader):
    units = reader.project_units[".PLANEANGLEUNIT."]
    if len(units)!=1:
        raise ValueError("Alignment requires an explicit project angle unit")
    item = reader.record(units[0],"IFCSIUNIT","IFCCONVERSIONBASEDUNIT")
    scale = 1.
    if item.name=="IFCCONVERSIONBASEDUNIT":
        conversion = reader.record(item[3],"IFCMEASUREWITHUNIT")
        value = conversion[0]
        if not isinstance(value,Entity) or value.name!="IFCPLANEANGLEMEASURE" or len(value.args)!=1:
            raise ValueError("Expected an explicit IFC plane angle conversion")
        scale = number(value[0])
        item = reader.record(conversion[1],"IFCSIUNIT")
    if item.args[1:]!=(".PLANEANGLEUNIT.",None,".RADIAN.") or scale<=0:
        raise ValueError("Expected a positive angle conversion to radians")
    return scale


def _parameter(reader,row,kind,factor):
    if len(row.args)!=9:
        raise ValueError("Expected nine IFC alignment parameter fields")
    extra = {k:row[i] for i,k in enumerate(("start_tag","end_tag")) if row[i] is not None}
    m = reader.factor
    if kind=="horizontal":
        radius = number(row[4])*m
        expected = ".CIRCULARARC." if radius else ".LINE."
        if row[8]!=expected or number(row[5])*m!=radius or row[7] is not None:
            raise ValueError("Expected a straight or constant-radius horizontal segment")
        return dict(extra,point_m=list(reader.point(row[2],2)),direction_rad=number(row[3])*factor,
                    radius_m=radius,length_m=number(row[6])*m)
    length = number(row[3])*m
    g,h = number(row[5]),number(row[6])
    if row[8]!=(".PARABOLICARC." if g!=h else ".CONSTANTGRADIENT."):
        raise ValueError("Expected a constant grade or parabolic vertical segment")
    if row[7] is not None and (h==g or not isclose(number(row[7])*m,length/(h-g),rel_tol=1e-9,abs_tol=1e-8)):
        raise ValueError("Declared vertical radius disagrees with the profile gradients")
    return dict(extra,station_m=number(row[2])*m,height_m=number(row[4])*m,
                length_m=length,start_grade=g,end_grade=h)


def read_alignments(reader):
    """Read layouts in project coordinates and check optional geometric curves."""
    products = dict(reader.step.entities(*_PRODUCTS,"IFCALIGNMENTCANT"))
    if not products:
        return []
    if reader.step.schema!=SCHEMA:
        raise ValueError("Expected IFC4.3 ADD2 alignment data")
    factor = _angle_factor(reader)
    contexts = [ref for ref in reader.project[7] if reader.record(ref).name=="IFCGEOMETRICREPRESENTATIONCONTEXT"
                and reader.record(ref)[2]==3]
    if len(contexts)!=1 or reader.context(contexts[0])!=_ORIGIN:
        raise ValueError("Alignment layouts require one unshifted 3D model context")
    owner,nested,positioned = {},{},{}
    for _,rel in reader.step.entities("IFCRELAGGREGATES"):
        for ref in rel[5]:
            if ref in products:
                if ref in owner or rel[4]!=reader.project_ref or products[ref].name!="IFCALIGNMENT":
                    raise ValueError("Expected one direct project aggregation per alignment")
                owner[ref] = rel[4]
    for _,rel in reader.step.entities("IFCRELNESTS"):
        parent = rel[4]
        if parent in products:
            if parent in nested or not isinstance(rel[5],tuple) or not rel[5]:
                raise ValueError("Expected one ordered list of nested segments or layouts")
            nested[parent] = rel[5]
        for ref in rel[5]:
            if ref in products or parent in products:
                if ref not in products or parent not in products or ref in owner:
                    raise ValueError("Repeated or unsupported nested alignment item")
                owner[ref] = parent
    for _,rel in reader.step.entities("IFCRELPOSITIONS"):
        if rel[4] in products:
            if (rel[4] in positioned or products[rel[4]].name!="IFCALIGNMENT" or len(rel[5])!=1
                    or rel[5][0] not in reader.facilities):
                raise ValueError("Expected one positioned facility per alignment")
            positioned[rel[4]] = reader.facilities[rel[5][0]]
    used = set()
    def attributes(ref):
        e = products[ref]
        if (ref in used or ref in reader.contained or e[4] is not None
                or (e.name in _LAYOUT.values() and e[6] is not None)
                or (e[5] is not None and reader.placement(e[5])!=_ORIGIN)
                or ref in reader.unsupported_materials or ref in reader.sections or reader.classes[ref]
                or reader.voided[ref] or ref in reader.type_assignments
                or reader.named_sets.get(ref) or reader.materials[ref]):
            raise ValueError("Unsupported alignment geometry, placement or linked data")
        used.add(ref)
        attrs = dict(ifc_guid=reader._reserve_guid(e[0]))
        if e[2] is not None:
            attrs["name"] = e[2]
        if e[3] is not None:
            attrs["description"] = e[3]
        return attrs
    result,shapes = [],[]
    for root,e in products.items():
        if e.name!="IFCALIGNMENT":
            continue
        if owner.get(root)!=reader.project_ref or len(e.args)!=8 or e[7] not in (None,".NOTDEFINED."):
            raise ValueError("Missing project aggregation or unsupported alignment type")
        axis = attributes(root)
        axis["id"] = axis.pop("name",e[0])
        if "description" in axis:
            axis["source"] = axis.pop("description")
        axis["ifc_source"] = reader._source(root)
        if root in positioned:
            axis["facility"] = positioned[root]
        layouts = nested.get(root,())
        if [products[ref].name for ref in layouts] not in (["IFCALIGNMENTHORIZONTAL"],list(_LAYOUT.values())):
            raise ValueError("Expected one horizontal and optionally one vertical layout")
        details = {}
        for kind,ref in zip(_LAYOUT,layouts):
            if len(products[ref].args)!=7:
                raise ValueError("Unexpected alignment layout field count")
            rows = []
            axis[kind] = dict(attributes(ref),segments=rows)
            for child in nested.get(ref,()):
                segment = reader.record(child,"IFCALIGNMENTSEGMENT")
                if len(segment.args)!=8 or child in nested:
                    raise ValueError("Invalid alignment segment nesting")
                params = reader.record(segment[7],_LAYOUT[kind]+"SEGMENT")
                details[kind,len(rows)] = segment
                rows.append(dict(attributes(child),**_parameter(reader,params,kind,factor)))
        result.append(axis)
        shapes.append((e,details))
    if used!=products.keys():
        raise ValueError("Orphaned or unsupported alignment records")
    parts = {p["id"]:p for p in reader.spatial.get("facilities",[])}
    checked = list(alignments(dict(alignments=result),parts).values())
    for axis,(product,details) in zip(checked,shapes):
        check_curves(reader,contexts[0],axis,product,details)
    return checked
