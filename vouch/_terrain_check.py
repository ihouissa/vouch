"""Vertical separation and occupied volumes on measured, open survey triangles.

For fixed plan coordinates, z -> min(z - ground, 0) has derivative one
below the ground and zero above it. The signed surface integral of that
function therefore gives the occupied volume below the terrain. The positive
part gives the volume above it. A vertical face contributes zero plan area.
"""
from math import dist,fsum,isclose,ulp

from ._bim import _fields
from ._exchange_geometry import number,solids
from ._terrain_exchange import surfaces
from .civil_geometry import AREA_EPS,EPS,Plane,area,cross,integral,label,split

_MAX_PATCHES = 100000


def _requirement(criterion):
    if criterion is None:
        return None
    _fields(criterion,("kind","minimum_m","source"),"terrain criterion")
    kind = criterion.get("kind")
    minimum = number(criterion.get("minimum_m"))
    source = label(criterion.get("source"),"terrain criterion source")
    if kind not in ("clearance","cover") or not 0<=minimum<=1e6:
        raise ValueError("Supply a nonnegative vertical clearance or cover requirement")
    return dict(kind=kind,minimum_m=minimum,source=source)


def _classify(row,criterion,uncertainty):
    if criterion is None:
        return
    value = row["minimum_"+criterion["kind"]+"_m"]
    delta = value-criterion["minimum_m"]
    if uncertainty is None:
        status = "no vertical uncertainty supplied"
    elif delta-uncertainty>=-EPS:
        status = "meets the input throughout the level range"
    elif delta+uncertainty<-EPS:
        status = "below the input throughout the level range"
    else:
        status = "depends on ground level"
    row["comparison"] = dict(value_m=value,margin_m=delta,meets_input=delta>=-EPS,
                             numerical_tolerance_m=EPS,
                             level_sensitivity=status)


def _limits(row,plane,facet,face):
    for p in facet.polygon:
        z,g = plane(p),facet.ground(p)
        value = z-g
        details = dict(product_m=[*p,z],terrain_m=[*p,g],difference_m=value,
                       product_face=face,terrain_face=facet.face)
        if "lowest" not in row or value<row["lowest"]["difference_m"]:
            row["lowest"] = details
        if "highest" not in row or value>row["highest"]["difference_m"]:
            row["highest"] = details


def _pieces(body,terrain):
    if (body.element["type"]=="space" or body.shape=="swept_disk" or body.round_outer
            or any(o.centre and not o.faceted for o in body.cuts)):
        raise ValueError("Expected a planar physical solid with polygonal openings")
    points = body.vertices()
    for point in points:
        terrain.sample(point[:2])
    for i,indices in enumerate(body.faces()):
        a,b,c = (points[k] for k in indices)
        det = cross(a,b,c)
        # A mathematically vertical facet can have a nonzero projected
        # area from subtraction at a remote origin. Verify closure below.
        span = max(dist(a[:2],b[:2]),dist(b[:2],c[:2]),dist(a[:2],c[:2]))
        roundoff = span*max(ulp(x) for p in (a,b,c) for x in p[:2])*16
        if abs(det)<=roundoff:
            continue
        if abs(det)<=2*AREA_EPS:
            raise ValueError(f"Projected product triangle {i} is too small to resolve")
        sign = 1 if det>0 else -1
        plane = Plane.through(a,b,c)
        triangle = [a[:2],b[:2],c[:2]]
        if sign<0:
            triangle.reverse()
        facets = terrain.overlay(triangle)
        projected = fsum(area(patch.polygon) for patch in facets)
        if not isclose(projected,abs(det)/2,abs_tol=AREA_EPS*5,rel_tol=1e-8):
            raise ValueError(f"Partial survey coverage beneath product triangle {i}")
        for facet in facets:
            yield i,sign,plane,facet


def _partition(poly,plane,ground,shift,sign):
    def difference(p):
        return plane(p)-ground(p)-shift
    above,below = split(poly,difference,0.)
    return sign*integral(above,difference),sign*integral(below,difference)


def _volumes(values,total):
    above = fsum(a for a,_ in values)
    below = fsum(b for _,b in values)
    tol = max(1e-12,total*1e-7)
    if not isclose(above+below,total,rel_tol=0,abs_tol=tol) or min(above,below)<-tol:
        raise ValueError("Failed to recover the closed solid volume from terrain intersections")
    return dict(above_m3=max(0.,min(total,above)),below_m3=max(0.,min(total,below)))


def _measure(body,terrain,criterion,trace,remaining):
    shifts = [0.]
    uncertainty = terrain.uncertainty
    if uncertainty:
        shifts.extend((-uncertainty,uncertainty))
    sums = {h:[] for h in shifts}
    faces,records = set(),[]
    row = dict(product_id=body.id,volume_m3=body.volume,patches=0)
    if "ifc_guid" in body.element:
        row["ifc_guid"] = body.element["ifc_guid"]
    for i,sign,plane,facet in _pieces(body,terrain):
        row["patches"] += 1
        if row["patches"]>remaining:
            raise ValueError("More than 100,000 surface patches. Select a smaller group.")
        _limits(row,plane,facet,i)
        faces.add(facet.face)
        for h in shifts:
            sums[h].append(_partition(facet.polygon,plane,facet.ground,h,sign))
        if trace:
            records.append(dict(product_face=i,terrain_face=facet.face,direction=sign,
                                vertices_xy_product_ground_m=[[*p,plane(p),facet.ground(p)] for p in facet.polygon]))
    if not row["patches"] or body.volume<1e-10:
        raise ValueError("Product volume is too small to resolve against the terrain")
    minimum,maximum = row["lowest"]["difference_m"],row["highest"]["difference_m"]
    position = ("above" if minimum>EPS else "below" if maximum<-EPS else
                "touches from above" if minimum>=-EPS else "touches from below" if maximum<=EPS else "both sides")
    nominal = _volumes(sums[0.],body.volume)
    row.update(position=position,minimum_clearance_m=minimum,minimum_cover_m=-maximum,
               terrain_faces=sorted(faces),**nominal)
    if uncertainty is not None:
        low,high = (_volumes(sums[h],body.volume) for h in (-uncertainty,uncertainty))
        tol = max(1e-12,body.volume*1e-7)
        if not low["below_m3"]-tol<=row["below_m3"]<=high["below_m3"]+tol:
            raise ValueError("Inconsistent sensitivity to terrain elevation")
        row.update(lower_ground=low,higher_ground=high)
    if trace:
        row["trace"] = records
    _classify(row,criterion,uncertainty)
    return row


def terrain_check(model,terrain_id,ids,*,criterion=None,trace=False):
    """Check selected physical products. No extrapolation or automatic exemptions."""
    criterion = _requirement(criterion)
    if (type(trace) is not bool or not isinstance(ids,(list,tuple)) or not 1<=len(ids)<=1000
            or not all(isinstance(i,str) and i.strip() for i in ids) or len(ids)!=len(set(ids))):
        raise ValueError("Select one to 1,000 distinct product IDs and a Boolean trace option")
    products = {b.id:b for b in solids(model)}
    if not set(ids)<=products.keys():
        raise ValueError("Unknown physical product in terrain selection")
    items = surfaces(model)
    if not isinstance(terrain_id,str) or terrain_id not in items:
        raise ValueError("Select one terrain ID")
    surface = items[terrain_id]
    rows = {}
    remaining = _MAX_PATCHES
    for key in ids:
        try:
            row = _measure(products[key],surface.tin,criterion,trace,remaining)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
        rows[key] = row
        remaining -= row["patches"]
    return dict(terrain_id=terrain_id,terrain_guid=surface.item.get("ifc_guid"),
                source=surface.item["source"],vertical_uncertainty_m=surface.tin.uncertainty,
                map_conversion=model.get("map_conversion"),criterion=criterion,products=rows,
                patches=_MAX_PATCHES-remaining,review_required=True,issue_allowed=False,
                notes=["Vertical differences use local project metres. Face numbers start at zero.",
                       "Clearance is positive above ground. Cover is positive below it.",
                       "A level range changes only terrain heights. It keeps the horizontal geometry fixed.",
                       "Volumes apply to each product separately. Overlapping products can count material twice.",
                       "This comparison gives no excavation quantity, survey approval or compliance decision."])
