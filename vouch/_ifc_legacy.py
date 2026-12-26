"""IFC2X3 physical intake. Adapt known field layouts before shared geometry reads.

The original byte stream and its schema stay authoritative. Extra slots below
are absent optional parameters, never guessed design values.
"""
import re

from ._step_reader import Entity, Ref


def _counts(groups):
    return {"IFC"+name:n for n,names in groups.items() for name in names.split()}


_ROOTS = _counts({
    5:"PROPERTYSET",
    6:("ELEMENTQUANTITY RELAGGREGATES RELASSOCIATESCLASSIFICATION RELASSOCIATESMATERIAL "
       "RELCONTAINEDINSPATIALSTRUCTURE RELDEFINESBYPROPERTIES RELDEFINESBYTYPE RELFILLSELEMENT RELVOIDSELEMENT"),
    7:"RELCONNECTSELEMENTS",
    8:"BEAM COLUMN FASTENER FLOWSEGMENT MEMBER OPENINGELEMENT PLATE WALL WALLSTANDARDCASE",
    9:"BUILDINGELEMENTPROXY COVERING FASTENERTYPE FOOTING PROJECT RAILING RAMP ROOF SLAB STAIR",
    10:("BEAMTYPE BUILDINGELEMENTPROXYTYPE BUILDINGSTOREY COLUMNTYPE COVERINGTYPE DOOR ELEMENTASSEMBLY MECHANICALFASTENER "
        "MEMBERTYPE PIPESEGMENTTYPE PLATETYPE RAILINGTYPE SLABTYPE WALLTYPE WINDOW"),
    11:"SPACE",
    12:"BUILDING DOORSTYLE WINDOWSTYLE",
    14:"REINFORCINGBAR SITE",
})
_FIELDS = _counts({
    1:"MATERIAL",
    2:"MATERIALLAYERSET",
    3:"MATERIALLAYER PERSONANDORGANIZATION",
    4:("APPLICATION CIRCLEPROFILEDEF CLASSIFICATION CLASSIFICATIONREFERENCE EXTRUDEDAREASOLID "
       "MATERIALLAYERSETUSAGE QUANTITYAREA QUANTITYCOUNT QUANTITYLENGTH QUANTITYVOLUME QUANTITYWEIGHT"),
    5:"ORGANIZATION CIRCLEHOLLOWPROFILEDEF RECTANGLEPROFILEDEF",
    8:"OWNERHISTORY PERSON",
})
_SLOTS = _counts({
    1:("BEAM COLUMN FASTENER MEMBER OPENINGELEMENT PLATE WALL WALLSTANDARDCASE MECHANICALFASTENER MATERIALLAYERSET "
       "MATERIALLAYERSETUSAGE QUANTITYAREA QUANTITYCOUNT QUANTITYLENGTH QUANTITYVOLUME QUANTITYWEIGHT"),
    2:"CLASSIFICATIONREFERENCE MATERIAL",
    3:"CLASSIFICATION DOOR WINDOW",
    4:"MATERIALLAYER",
})
_NEW_ONLY = set(_counts({0:(
    "CARTESIANPOINTLIST2D CARTESIANPOINTLIST3D FOOTINGTYPE INDEXEDPOLYCURVE INDEXEDPOLYGONALFACE "
    "INDEXEDPOLYGONALFACEWITHVOIDS MAPCONVERSION OPENINGSTANDARDCASE PIPESEGMENT POLYGONALFACESET "
    "MATERIALPROFILE MATERIALPROFILESET MATERIALPROFILESETUSAGE MATERIALPROFILESETUSAGETAPERING "
    "PROJECTEDCRS RAMPTYPE ROOFTYPE STAIRTYPE TRIANGULATEDFACESET")}))
_GUID = re.compile(r"[0-3][0-9A-Za-z_$]{21}")
_STATE = {None,".READONLY.",".READWRITE.",".LOCKED.",".READONLYLOCKED.",".READWRITELOCKED."}
_ACTION = {".NOCHANGE.",".MODIFIED.",".ADDED.",".MODIFIEDADDED."}


def _name(value):
    return isinstance(value,str) and bool(value.strip()) and len(value)<=255


def _history(step,ref):
    """Verify local owner references. Keep record numbers in place of personal data."""
    obj = step.entity(ref,"IFCOWNERHISTORY")
    def organisation(link):
        if not _name(step.entity(link,"IFCORGANIZATION")[1]):
            raise ValueError("Missing IFC2X3 organisation name")
    def user(link):
        identity = step.entity(link,"IFCPERSONANDORGANIZATION")
        person = step.entity(identity[0],"IFCPERSON")
        if not any(_name(v) for v in (person[1],person[2])):
            raise ValueError("Missing IFC2X3 person name")
        organisation(identity[1])
    def app(link):
        product = step.entity(link,"IFCAPPLICATION")
        organisation(product[0])
        if not all(_name(v) for v in product.args[1:]):
            raise ValueError("Incomplete IFC2X3 application identity")
    user(obj[0])
    app(obj[1])
    if obj[5] is not None:
        user(obj[5])
    if obj[6] is not None:
        app(obj[6])
    if obj[2] not in _STATE or obj[3] not in _ACTION:
        raise ValueError("Deleted or unrecognised IFC2X3 owner history state")
    if (type(obj[7]) is not int or obj[7]<0 or
            (obj[4] is not None and (type(obj[4]) is not int or obj[4]<obj[7]))):
        raise ValueError("Invalid IFC2X3 owner history timestamps")
    return dict(record=ref.id,user_record=obj[0].id,application_record=obj[1].id,
                created_unix=obj[7],modified_unix=obj[4],action=obj[3][1:-1])


def adapt(step):
    """Validate supported IFC2X3 records. Keep unmapped attributes in the source only."""
    if step.schema!="IFC2X3":
        raise ValueError(f"Expected IFC2X3, got {step.schema}")
    seen,owners,origins,positions = set(),{},{},set()
    for n,e in step.records.items():
        if e.name in _NEW_ONLY:
            raise ValueError(f"#{n} {e.name} does not belong to IFC2X3")
        count = _ROOTS.get(e.name) or _FIELDS.get(e.name)
        if count and len(e.args)!=count:
            raise ValueError(f"#{n} IFC2X3 {e.name} needs {count} fields")
        if e.name=="IFCEXTRUDEDAREASOLID":
            step.entity(e[1],"IFCAXIS2PLACEMENT3D")
        if e.name in ("IFCCIRCLEPROFILEDEF","IFCCIRCLEHOLLOWPROFILEDEF","IFCRECTANGLEPROFILEDEF"):
            step.entity(e[2],"IFCAXIS2PLACEMENT2D")
        if e.name=="IFCCLASSIFICATION" and not all(_name(e[i]) for i in (0,1,3)):
            raise ValueError("Expected a source, edition and name for the IFC2X3 classification")
        body = len(e.args)>6 and isinstance(e[6],Ref) and step.entity(e[6]).name=="IFCPRODUCTDEFINITIONSHAPE"
        relation = e.name.startswith("IFCREL") and e.name!="IFCRELAXATION"
        if e.name in _ROOTS or relation or body:
            if not isinstance(e[0],str) or not _GUID.fullmatch(e[0]) or e[0] in seen:
                raise ValueError(f"#{n} invalid or duplicate IFC2X3 GlobalId")
            seen.add(e[0])
            if not isinstance(e[1],Ref) or step.entity(e[1]).name!="IFCOWNERHISTORY":
                raise ValueError(f"#{n} IFC2X3 requires explicit owner history")
            if e[1] not in owners:
                owners[e[1]] = _history(step,e[1])
            origins[n] = dict(schema="IFC2X3",source_class=e.name,owner_history_record=e[1].id)
            if e[2] is not None:
                if not isinstance(e[2],str) or len(e[2])>255:
                    raise ValueError(f"#{n} invalid IFC2X3 name")
                origins[n]["source_name"] = e[2]
            if body or e.name in ("IFCSITE","IFCBUILDING","IFCBUILDINGSTOREY","IFCSPACE"):
                if body or e[5] is not None:
                    step.entity(e[5],"IFCLOCALPLACEMENT")
                    if e[5] in positions:
                        raise ValueError(f"#{n} IFC2X3 placement belongs to more than one product")
                    positions.add(e[5])
    pipes = {ref.id for _,rel in step.entities("IFCRELDEFINESBYTYPE")
             if step.entity(rel[5]).name=="IFCPIPESEGMENTTYPE" for ref in rel[4]}
    for n,e in step.records.items():
        if e.name=="IFCFLOWSEGMENT" and n in pipes:
            step.records[n] = Entity("IFCPIPESEGMENT",(*e.args,None))
        elif e.name=="IFCFASTENERTYPE":
            step.records[n] = Entity(e.name,(*e.args,".NOTDEFINED."))
        elif e.name in _SLOTS:
            step.records[n] = Entity(e.name,e.args+(None,)*_SLOTS[e.name])
    return origins,list(owners.values())
