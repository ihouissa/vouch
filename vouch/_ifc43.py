"""IFC 4.3 ADD2 physical exchange. Explicit handling of changed record layouts."""
from ._exchange_geometry import number
from ._step_reader import Entity

SCHEMA = "IFC4X3_ADD2"


def count(value):
    """IfcCountMeasure changed from NUMBER to INTEGER in 4.3."""
    x = number(value)
    if not x.is_integer() or not 0<=x<=2**53-1:
        raise ValueError("IFC4.3 requires a nonnegative integral count in the supported range")
    return str(int(x))


def _input_count(value):
    if type(value) is not int:
        raise ValueError("Expected an IFC4.3 INTEGER count")
    count(value)


def adapt(reader):
    """Validate the 4.3 attributes before sharing the IFC4 geometry paths."""
    if reader.step.schema!=SCHEMA:
        raise ValueError(f"Expected {SCHEMA}, got {reader.step.schema}")
    reader.spatial["ifc_source_schema"] = SCHEMA
    for n,e in reader.step.records.items():
        if e.name=="IFCOPENINGSTANDARDCASE":
            raise ValueError(f"#{n} {e.name} does not belong to IFC4.3")
        if e.name=="IFCQUANTITYCOUNT":
            if len(e.args)!=5:
                raise ValueError("Invalid IfcQuantityCount field count")
            _input_count(e[3])
        if e.name=="IFCPROPERTYSINGLEVALUE" and isinstance(e[2],Entity) and e[2].name=="IFCCOUNTMEASURE":
            if len(e[2].args)!=1:
                raise ValueError("Invalid IfcCountMeasure")
            _input_count(e[2][0])
        if e.name in ("IFCCARTESIANPOINTLIST2D","IFCCARTESIANPOINTLIST3D"):
            if len(e.args)!=2 or not isinstance(e[0],tuple):
                raise ValueError(f"#{n} expected IFC4.3 point coordinates and optional tags")
            tags = e[1]
            if tags is not None:
                if (not isinstance(tags,tuple) or len(tags)!=len(e[0]) or not tags
                        or any(not isinstance(tag,str) or len(tag)>255 for tag in tags)):
                    raise ValueError(f"#{n} expected one IFC tag per point")
                reader.spatial.setdefault("ifc_point_tags",[]).append(
                    dict(sha256=reader.digest,record=n,dimension=int(e.name[-2]),tags=list(tags)))
            reader.step.records[n] = Entity(e.name,(e[0],))
    if "ifc_point_tags" in reader.spatial:
        reader.warnings.append("Point tags refer to the original IFC4.3 tables. Reconstructed sweeps omit these tables.")
