"""Local temporary component systems. All dimensions supplied by the study, in mm."""
from collections import Counter
from math import dist,isclose

from ._exchange_geometry import basis,solid,transform
from ._ifc_civil import _property,_quantity
from ._stock_common import _hash,_text
from ._temporary_stock import MAX_PARTS,allocate


def neg(axis):
    return tuple(-v for v in axis)


def _metres(mm):
    return [v/1000 for v in mm]


class System:
    """One original IFC product supplies the local reference and storey."""

    def __init__(self,model,parts,lots,record,host,origin,axes,kind):
        self.key = _text(record["id"])
        if len(self.key)>128:
            raise ValueError("Use a temporary system ID of at most 128 characters")
        self.source = _text(record["source"])
        self.model = model
        self.parts = parts
        self.lots = lots
        self.host = host
        self.origin = origin
        self.axes = basis(axes)
        self.prefix = "TMP-"+_hash([host["ifc_guid"],kind,self.key])[:16]
        self.members = []
        self.counts = Counter()
        self.assembly = dict(id=self.prefix,name=self.key,source=self.source,origin=origin,axes=self.axes,
                             members=self.members,assembly_place="SITE",object_type=kind,predefined_type="USERDEFINED")
        model.setdefault("assemblies",[]).append(self.assembly)

    def point(self,uvw):
        return transform(self.origin,self.axes,_metres(uvw))

    def add(self,need,start,finish,corner,dimensions,*,contacts=(),axes=None,profile=None):
        if len(self.parts)>=MAX_PARTS:
            raise ValueError("Select a study of at most 1,000 temporary components")
        self.counts[need.role] += 1
        key = f"{self.prefix}-{need.role}-{self.counts[need.role]:03d}"
        row = need.record(key,dist(start,finish),self.lots)
        row.update(system=self.key,assembly=self.prefix,host=self.host["id"],start_m=self.point(start),
                   end_m=self.point(finish),contacts=sorted(contacts))
        original = dict(kind="host",element=self.host["id"],ifc_guid=self.host["ifc_guid"])
        qty = {"CentrelineLength":_quantity("length_m",row["length_mm"]/1000),
               "SectionWidth":_quantity("length_m",need.width/1000),
               "SectionDepth":_quantity("length_m",need.depth/1000)}
        item = dict(id=key,type="member",material=need.material,origin=self.point(corner),
                    axes=axes or self.axes,size=_metres(dimensions),storey=self.host["storey"],
                    parent=self.host["id"],sources=[original,self.source,need.source],
                    quantity_sets={"Study_TemporaryDimensions":qty})
        if profile:
            item["profile"] = [_metres(point) for point in profile]
        shape = solid(item)
        expected = row["length_mm"]*need.width*need.depth/1.e9
        if not isclose(expected,shape.volume,rel_tol=1.e-10,abs_tol=1.e-14):
            raise ValueError("Temporary part volume differs from the specified section and length")
        self.members.append(key)
        self.parts.append(row)
        self.model["elements"].append(item)
        links = self.model.setdefault("connections",[])
        if len(links)+len(contacts)>10_000:
            raise ValueError("The supported study limit is 10,000 contact links")
        for target in row["contacts"]:
            links.append(dict(id="touch-"+_hash([key,target])[:22],source=self.source,**{"from":key,"to":target}))
        return key

    def summary(self):
        return dict(id=self.key,assembly=self.prefix,host=self.host["id"],source=self.source,
                    counts=dict(self.counts),positions=len(self.members))


def attach_stock(model,parts,lots):
    products = {row["id"]:row for row in model["elements"]}
    status = allocate(parts,lots)
    for row in parts:
        key = row["lot"]
        fields = dict(System=_property(row["system"]),Role=_property(row["role"]),
                      Allocation=_property("Trial only" if key is not None else "Shortfall"))
        if key is not None:
            fields.update(Lot=_property(key),Unit=dict(type="integer",value=row["serial"]))
            products[row["id"]]["sources"].append(lots[key]["source"])
        products[row["id"]]["property_sets"] = {"Study_TemporaryComponent":fields}
    return status
