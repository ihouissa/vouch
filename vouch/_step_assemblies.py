"""One AP214 product tree with reusable faceted parts and explicit rigid placements."""
from collections import defaultdict
from copy import deepcopy

from ._bim import _label,storeys
from ._exchange_geometry import IDENTITY,basis,cross,solids,transform,vector
from ._faceted import name_openings,unit
from ._ifc_assembly import hierarchy
from ._ifc_facilities import relative
from ._step_cad import _component,_shape,_unit_factor
from ._step_write import _list,_text

_ZERO = (0.,0.,0.)
_ASSEMBLY = "SHAPE_REPRESENTATION"
_PART = "FACETED_BREP_SHAPE_REPRESENTATION"
_USAGE = "NEXT_ASSEMBLY_USAGE_OCCURRENCE"
_REL = "REPRESENTATION_RELATIONSHIP"
_TRANSFORM = _REL+"_WITH_TRANSFORMATION"
_SHAPE_REL = "SHAPE_"+_REL


def write_tree(f,app,context,model,project,shapes):
    """Local part coordinates. Occurrence IDs carry physical identity across placements."""
    _label(project,"STEP assembly project ID")
    bodies = [b for b,_ in shapes]
    if any(b.element["type"]=="space" for b in bodies):
        raise ValueError("STEP component assemblies require physical products without space volumes")
    groups,owners = hierarchy(model,bodies,*storeys(model,bodies))
    if not groups or {b.id for b in bodies}!={item["id"] for item in model["elements"]}:
        raise ValueError("A STEP assembly needs its complete set of products")
    units = f.units()
    placements = {b.id:(b.origin,b.axes) for b in bodies}
    rows = {key:group.element for key,group in groups.items()}
    placements.update({key:(row["origin"],row["axes"]) for key,row in rows.items()})
    definitions,library = {},{}

    def definition(code,name,kind,items):
        if code==project and kind==_PART:
            code = "P-"+code
        product,shape = f.product(app,context,code,name)
        frame = f.axis(f.point(_ZERO),IDENTITY[2],IDENTITY[0])
        # A transformation relates two distinct representation contexts.
        rep = f.add(kind,"''",_list([frame,*items]),f.context(units))
        f.add("SHAPE_DEFINITION_REPRESENTATION",shape,rep)
        return product,rep,frame

    for body,rings in sorted(shapes,key=lambda entry:entry[0].id):
        material = body.element.get("material")
        if material is not None and not isinstance(material,str):
            raise ValueError("STEP component material must be a label")
        key = (tuple(rings),body.size[2],body.element["type"],material)
        if key not in library:
            code = f"Part-{len(library)+1:04d}"
            brep = f.shape(body,rings,local_name=code)
            library[key] = definition(code,code,_PART,[brep])
        definitions[body.id] = library[key]

    # The IFC hierarchy resolver returns children before parents.
    for number,key in enumerate([*groups,None],1):
        if key is None:
            children = sorted(placements.keys()-owners.keys())
            code,name = project,project
        else:
            children = rows[key]["members"]
            code,name = f"Group-{number:04d}",rows[key]["name"]
            if code==project:
                code = "G-"+code
        axes = {}
        for child in children:
            point,frame = placements[child]
            if key is not None:
                point,frame = relative(rows[key],point,frame)
            axes[child] = f.axis(f.point(point),frame[2],frame[0])
        parent = definitions[key] = definition(code,name,_ASSEMBLY,axes.values())
        for child in children:
            product,rep,frame = definitions[child]
            label = _text(child)
            usage = f.add(_USAGE,label,label,"$",parent[0],product,label)
            shape = f.add("PRODUCT_DEFINITION_SHAPE","''","$",usage)
            place = f.add("ITEM_DEFINED_TRANSFORMATION","''","''",frame,axes[child])
            relation = f.complex(f"{_REL}('','',{rep},{parent[1]})",f"{_TRANSFORM}({place})",
                                 _SHAPE_REL+"()")
            f.add("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION",relation,shape)


def _axis(step,ref,factor):
    place = step.entity(ref,"AXIS2_PLACEMENT_3D")
    point = vector(step.entity(place[1],"CARTESIAN_POINT")[1])
    z,x = (unit(vector(step.entity(r,"DIRECTION")[1])) for r in (place[2],place[3]))
    return tuple(x*factor for x in point),basis((x,cross(z,x),z))


def _compose(base,local):
    point,frame = base
    offset,axes = local
    return transform(point,frame,offset),basis([transform(_ZERO,frame,d) for d in axes])


def _products(step,shapes):
    definitions,contexts,parts,representations,codes = {},{},set(),set(),set()
    factors = set()
    if not 2<=len(shapes)<=9097:
        raise ValueError("Expected one bounded STEP product tree")
    for _,shape in shapes:
        pd = step.entity(shape[0],"PRODUCT_DEFINITION_SHAPE")[2]
        definition = step.entity(pd,"PRODUCT_DEFINITION")
        formation = step.entity(definition[2],"PRODUCT_DEFINITION_FORMATION",
                                "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE")
        product = step.entity(formation[2],"PRODUCT")
        code,name = _label(product[0],"STEP product ID"),_label(product[1],"STEP product name")
        rep_ref = shape[1]
        rep = step.entity(rep_ref,_ASSEMBLY,_PART)
        if pd in definitions or rep_ref in representations or code in codes:
            raise ValueError("Repeated STEP product ID, definition or representation")
        if rep[2] not in contexts:
            contexts[rep[2]] = _unit_factor(step,rep[2])
        factors.add(contexts[rep[2]])
        representations.add(rep_ref)
        codes.add(code)
        axes,breps = set(),[]
        for item in rep[1]:
            if step.entity(item,"FACETED_BREP","AXIS2_PLACEMENT_3D").name=="FACETED_BREP":
                breps.append(item)
            else:
                axes.add(item)
        if not axes or len(axes)+len(breps)!=len(rep[1]):
            raise ValueError("Expected distinct STEP placement items")
        if rep.name==_PART:
            if len(breps)!=1 or len(axes)!=1 or breps[0] in parts:
                raise ValueError("Expected one distinct STEP part shell and anchor")
            parts.add(breps[0])
        elif breps:
            raise ValueError("Assembly cannot contain direct STEP geometry")
        definitions[pd] = dict(code=code,name=name,rep=rep_ref,context=rep[2],axes=axes,
                               body=breps[0] if breps else None)
    if len(factors)!=1:
        raise ValueError("Mixed length units in STEP assemblies are unsupported")
    for kind,selected in (("PRODUCT_DEFINITION",set(definitions)),("FACETED_BREP",parts)):
        if selected!={ref for ref,_ in step.entities(kind)}:
            raise ValueError("Unassigned STEP product or body")
    if representations!={ref for ref,_ in step.entities(_PART,_ASSEMBLY)}:
        raise ValueError("Unassigned STEP representation")
    return definitions,factors.pop()


def _links(step,products,factor):
    uses = dict(step.entities(_USAGE))
    if not 1<=len(uses)<=9096:
        raise ValueError("Expected STEP assembly usage occurrences")
    children = defaultdict(list)
    ids,anchors,targets = set(),{},defaultdict(set)
    relations,operators = set(),set()
    for _,link in step.entities("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION"):
        occurrence = step.entity(link[1],"PRODUCT_DEFINITION_SHAPE")[2]
        usage = uses.pop(occurrence,None)
        if usage is None or len(usage.args)!=6:
            raise ValueError("Missing or repeated STEP assembly usage")
        key = _label(usage[0],"STEP occurrence ID")
        parent,child = usage[3],usage[4]
        p,c = products[parent],products[child]
        if key in ids or p["body"] is not None or parent==child:
            raise ValueError("Duplicate occurrence, invalid parent or self-reference in STEP")
        ids.add(key)
        relation = step.entity(link[0],"COMPLEX")
        if len(relation.args)!=3 or _component(relation,_SHAPE_REL).args:
            raise ValueError("Unsupported STEP assembly relationship")
        rel = _component(relation,_REL)
        operator = _component(relation,_TRANSFORM)[0]
        if rel.args[2:]!=(c["rep"],p["rep"]) or c["context"]==p["context"]:
            raise ValueError("Expected child and parent STEP representations in distinct contexts")
        if link[0] in relations or operator in operators:
            raise ValueError("Repeated STEP occurrence transformation")
        relations.add(link[0])
        operators.add(operator)
        placement = step.entity(operator,"ITEM_DEFINED_TRANSFORMATION")
        source,target = placement.args[2:]
        if (source not in c["axes"] or target not in p["axes"] or target in targets[parent]
                or (child in anchors and (not c["body"] or anchors[child]!=source))):
            raise ValueError("STEP occurrence lacks distinct or consistent assembly placements")
        anchors[child] = source
        targets[parent].add(target)
        children[parent].append((key,occurrence,child,target))
    if uses:
        raise ValueError("STEP assembly usage lacks a placement")
    if (operators!={ref for ref,_ in step.entities("ITEM_DEFINED_TRANSFORMATION")} or
            relations!={ref for ref,item in step.entities("COMPLEX")
                        if any(v.name==_TRANSFORM for v in item.args)}):
        raise ValueError("Unassigned STEP assembly transformation")
    roots = products.keys()-anchors.keys()
    if len(roots)!=1:
        raise ValueError("Expected one root STEP assembly")
    root = roots.pop()
    for ref,row in products.items():
        free = row["axes"]-targets[ref]
        if len(free)!=1 or not row["body"] and not children[ref]:
            raise ValueError("Expected one STEP anchor and a complete definition per node")
        frame = free.pop()
        if ref==root:
            if _axis(step,frame,factor)!=(_ZERO,IDENTITY):
                raise ValueError("STEP assembly root requires an explicit world origin")
        elif frame!=anchors[ref]:
            raise ValueError("STEP anchor conflicts with an occurrence placement")
    return root,children,anchors


def read_tree(step,shapes,digest):
    """Recover world placements from the definition graph, with bounded expansion."""
    products,factor = _products(step,shapes)
    root,children,anchors = _links(step,products,factor)
    elements,assemblies,geometry,visited = [],[],{},set()
    face_count = 0

    def visit(parent,base,depth):
        nonlocal face_count
        if depth>24 or parent in visited:
            raise ValueError("Cyclic or excessive STEP assembly depth")
        visited.add(parent)
        members = []
        for key,occurrence,child,target in sorted(children[parent]):
            members.append(key)
            row = products[child]
            source,axes = _axis(step,anchors[child],factor)
            inverse = relative(dict(origin=source,axes=axes),_ZERO,IDENTITY)
            place = _compose(_compose(base,_axis(step,target,factor)),inverse)
            ref = row["body"]
            if ref is None:
                components = visit(child,place,depth+1)
                assemblies.append(dict(id=key,name=row["name"],members=components,
                                       source=f"STEP #{occurrence.id} ({digest})",
                                       origin=list(place[0]),axes=list(map(list,place[1]))))
                continue
            visited.add(child)
            brep = step.entity(ref,"FACETED_BREP")
            face_count += len(step.entity(brep[1],"CLOSED_SHELL")[1])
            if face_count>25000:
                raise ValueError("Expanded assembly exceeds 25000 STEP faces")
            if ref not in geometry:
                geometry[ref] = _shape(step,brep,factor)
            evidence = dict(format="STEP",sha256=digest,record=ref.id,occurrence=occurrence.id,
                            product_id=row["code"],product_name=row["name"])
            item = dict(id=key,type="solid",material=None,sources=[evidence],**deepcopy(geometry[ref]))
            point,frame = _compose(place,(item["origin"],item["axes"]))
            item.update(origin=list(point),axes=list(map(list,frame)))
            name_openings(item,f"step-{occurrence.id}",evidence)
            elements.append(item)
        return members

    visit(root,(_ZERO,IDENTITY),0)
    if visited!=products.keys():
        raise ValueError("Disconnected STEP assembly tree")
    model = dict(project_id=products[root]["code"],params={},elements=elements,
                 assemblies=sorted(assemblies,key=lambda row:row["id"]),
                 source_sha256=digest,source_length_to_m=factor,review_required=True,issue_allowed=False,
                 warnings=["Faceted STEP assembly for review. No physical types, materials, exact curves, "
                           "storeys, connection or filling relationships inferred."])
    bodies = solids(model)
    hierarchy(model,bodies,*storeys(model,bodies))
    for item,body in zip(elements,bodies,strict=True):
        item["body_volume_m3"] = body.volume
    return model
