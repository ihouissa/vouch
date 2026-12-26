"""Elastic spatial weld lines and projected fillet beads at warehouse knees."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
import math

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np
from ._analysis_connections import _sum
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


@dataclass
class _Line:
    a: object
    b: object
    length: float
    area: float
    axes: object
    stiffness: object


def _positive(values,label):
    components = _vector(values,3,label)
    if min(components)<=0.:
        raise AnalysisError(label+" requires three positive values")
    return np.array(components)


def _line(spec):
    _keys(spec,("start_m","end_m","normal","effective_throat_m","stiffness_N_m3","source"))
    _label(spec["source"],"weld source")
    a,b = [np.array(_vector(spec[key],3,key)) for key in ("start_m","end_m")]
    length = math.dist(a,b)
    if length < 1e-8:
        raise AnalysisError("The effective weld length is too short")
    tangent = (b-a)/length
    n = np.array(_vector(spec["normal"],3,"throat normal"))
    if abs(math.hypot(*n)-1.)>1e-8 or abs(n @ tangent)>1e-8:
        raise AnalysisError("Supply a unit throat normal perpendicular to the weld line")
    across = np.cross(n,tangent)
    across /= math.hypot(*across)
    axes = np.array([tangent,across,np.cross(tangent,across)])
    stiffness = _positive(spec["stiffness_N_m3"],"directional weld stiffness")
    throat = _number(spec["effective_throat_m"],"effective throat",positive=True)
    return _Line(a,b,length,throat*length,axes,stiffness)


def _overlap(first,second):
    # A common point is permitted. A common length would count area twice.
    centre = first.a
    axis = first.axes[0]
    diffs = np.array([second.a-centre,second.b-centre])
    stations = diffs @ axis
    threshold = 1e-10*min(first.length,second.length)
    if min(max(stations),first.length)-max(min(stations),0.)<=threshold:
        return False
    return max(np.linalg.norm(diffs-stations[:,None]*axis,axis=1))<=threshold


def _motion(position):
    """B q = translation + rotation cross position."""
    x,y,z = position
    return np.array([[1.,0.,0.,0.,z,-y],[0.,1.,0.,-z,0.,x],[0.,0.,1.,y,-x,0.]])


def _limits(spec):
    if spec is None:
        return None
    _keys(spec,("source","component_Pa"))
    _label(spec["source"],"weld interaction source")
    return _positive(spec["component_Pa"],"component stress limits")


class _Group:
    def __init__(self,welds):
        _ids(welds,"welds")
        if not 2<=len(welds)<=256:
            raise AnalysisError("Supply 2 to 256 non-collinear effective weld lines")
        self.lines = {key:_line(row) for key,row in sorted(welds.items())}
        if any(_overlap(a,b) for a,b in combinations(self.lines.values(),2)):
            raise AnalysisError("Overlapping weld lines")
        self.area = math.fsum(line.area for line in self.lines.values())
        self.centre = np.array([math.fsum((w.a[i]+w.b[i])*w.area/2 for w in self.lines.values())/self.area
                                for i in range(3)])
        self.matrix = np.zeros((6,6))
        for w in self.lines.values():
            midpoint = (w.a+w.b)/2-self.centre
            B = w.axes @ _motion(midpoint)
            variation = w.axes @ (_motion(w.b-self.centre)-_motion(w.a-self.centre))
            D = np.diag(w.stiffness)
            # Through a straight bead B is affine in arc length.
            self.matrix += w.area*(B.T @ D @ B + variation.T @ D @ variation/12)

    def solve(self,action,limits):
        _keys(action,("source","force_N","moment_Nm","xyz_m"))
        _label(action["source"],"weld loading")
        point = np.array(_vector(action["xyz_m"],3,"point of application"))
        force = np.array(_vector(action["force_N"],3,"force"))
        moment = np.array(_vector(action["moment_Nm"],3,"moment"))+np.cross(point-self.centre,force)
        target = np.r_[force,moment]
        movement,condition = _solve(self.matrix,target)
        rows = {}
        components,energy = [],[]
        peaks = {}
        for key,w in self.lines.items():
            samples = []
            line_forces = []
            for weight,xyz in ((1,w.a),(4,(w.a+w.b)/2),(1,w.b)):
                arm = xyz-self.centre
                d = movement[:3]+np.cross(movement[3:],arm)
                local = w.stiffness*(w.axes @ d)
                traction = w.axes.T @ local
                part = (weight*w.area/6)*traction
                line_forces.append(np.r_[part,np.cross(arm,part)].tolist())
                energy.append(float(d @ part)/2)
                if weight==4:
                    continue
                sample = dict(xyz_m=xyz.tolist(),traction_Pa=traction.tolist(),
                              components_Pa=local.tolist(),movement_m=d.tolist(),
                              resultant_Pa=math.hypot(*local),interaction_ratio=None)
                if limits is not None:
                    sample["interaction_ratio"] = math.hypot(*(local/limits))
                samples.append(sample)
                for name in ("resultant_Pa","interaction_ratio"):
                    value = sample[name]
                    if value is not None and (name not in peaks or value > peaks[name]["value"]):
                        peaks[name] = dict(weld=key,end=len(samples)-1,value=value)
            components.extend(line_forces)
            totals = [math.fsum(col) for col in zip(*line_forces)]
            rows[key] = dict(length_m=w.length,area_m2=w.area,axes=w.axes.tolist(),
                             force_N=totals[:3],moment_at_centre_Nm=totals[3:],ends=samples)
        residual = _sum(components,target.tolist())
        strain = math.fsum(energy)
        work = float(target @ movement)/2
        if strain<0. or not math.isclose(work,strain,rel_tol=1e-8,abs_tol=1e-14):
            raise AnalysisError("Spatial weld stress recovery failed the energy check")
        return dict(
            area_m2=self.area,centre_m=self.centre.tolist(),force_N=force.tolist(),moment_at_centre_Nm=moment.tolist(),
            translation_m=movement[:3].tolist(),rotation_rad=movement[3:].tolist(),welds=rows,peaks=peaks,
            strain_energy_J=strain,external_work_J=work,equilibrium_residual=residual,
            scaled_condition_number=condition,review_required=True,issue_allowed=False,
            scope="Rigid parts with small relative movement. Independent elastic springs act along the line, "
                  "across its effective throat and normal to the throat. No plastic redistribution, "
                  "thermal stress, fatigue, root stress or resistance check.",
        )


@numerical
def spatial_weld_group(welds,action,limits=None):
    """Resolve an arbitrary spatial load on straight effective throat lines."""
    return _Group(welds).solve(action,_limits(limits))


def _section(spatial,rafter):
    _keys(rafter,("source","flange_thickness_m","web_thickness_m"))
    _label(rafter["source"],"verified sharp rafter profile")
    flange,web = [_number(rafter[key],key,positive=True)
                  for key in ("flange_thickness_m","web_thickness_m")]
    model = spatial["model"]
    widths = {(row["size"][0],row["size"][2]) for row in model["elements"] if row["type"]=="rafter"}
    if len(widths)!=1:
        raise AnalysisError("Supply a common rectangular rafter envelope with width X and depth Z")
    width,depth = widths.pop()
    if width <= web or depth <= 2*flange:
        raise AnalysisError("The web and flanges do not fit within the rafter envelope")
    h = depth-2*flange
    properties = dict(section_area=2*width*flange+h*web,
                      inertia=(width*depth**3-(width-web)*h**3)/12,
                      inertia_y=(flange*2*width**3+h*web**3)/12)
    if spatial.get("profiles") is not None:
        members={uid:g["section_profile"] for g in spatial["profiles"]["groups"].values() for uid in g["members"]}
        for row in model["elements"]:
            if row["type"]!="rafter":
                continue
            shape=members[row["id"]]
            if (shape["shape"]!="i" or not math.isclose(shape["web_thickness_m"],web,rel_tol=1e-9)
                    or not math.isclose(shape["flange_thickness_m"],flange,rel_tol=1e-9)):
                raise AnalysisError("Weld layout requires the selected sharp I rafter profile at "+row["id"])
    else:
        params = model["params"]
        for key,value in properties.items():
            expected = spatial["primary"][key] if key=="inertia_y" else params[key]
            if not math.isclose(expected,value,rel_tol=1e-6):
                raise AnalysisError("Rafter section disagrees with the spatial frame "+key)
    return dict(rafter,width_m=width,depth_m=depth,**properties)


def _fillet(spec):
    keys = ("plate_leg_m","member_leg_m","effective_throat_m","setback_m","density_kg_m3",
            "minimum_edge_m","hardware_projection_m")
    _keys(spec,(*keys,"stiffness_N_m3","material","source"))
    _label(spec["source"],"weld source")
    _label(spec["material"],"weld material")
    for key in keys:
        _number(spec[key],key,positive=True)
    _positive(spec["stiffness_N_m3"],"directional weld stiffness")


def _bead(name,joint,weld,mid,length,plate_direction,member_direction):
    """Create the exact triangular prism and the line at mid effective throat."""
    p,m = np.array(plate_direction),np.array(member_direction)
    tangent = np.cross(p,m)
    sine = math.hypot(*tangent)
    tangent /= sine
    across = np.cross(tangent,p)
    leg = weld["plate_leg_m"]
    a,b = leg*p,weld["member_leg_m"]*m
    normal = (a-b)/math.dist(a,b)
    throat = a - (a @ normal)*normal
    height = math.hypot(*throat)
    effective = weld["effective_throat_m"]
    if (a @ normal)<=0. or (b @ normal)>=0. or effective>height+1e-12:
        raise AnalysisError("The requested throat is outside the triangular fillet at "+name)
    inset = weld["setback_m"]
    if length<=2*inset+1e-8:
        raise AnalysisError("The end setbacks leave no effective weld length at "+name)
    length -= 2*inset
    first = np.asarray(mid)-length/2*tangent
    last = first+length*tangent
    centre = effective/2*throat/height
    line = dict(start_m=(first+centre).tolist(),end_m=(last+centre).tolist(),
                effective_throat_m=effective,normal=normal.tolist(),
                source=weld["source"],stiffness_N_m3=list(weld["stiffness_N_m3"]))
    u = float(b @ p)
    xmin,xmax = min(0.,u),max(leg,u)
    v = float(b @ across)
    section = [[-xmin,0.],[leg-xmin,0.],[u-xmin,v]]
    axes = np.array(joint["axes"])
    corner = np.array(joint["plate_centre_at_column_m"])+axes.T @ (first+xmin*p)
    volume = leg*v*length/2
    mass = volume*weld["density_kg_m3"]
    product = dict(
        type="weld",material=weld["material"],size=[xmax-xmin,v,length],origin=corner.tolist(),
        axes=(np.array([p,across,tangent]) @ axes).tolist(),profile=section,sources=[weld["source"]],
        quantities=dict(weld_length_m=length,weld_volume_m3=volume,weld_mass_kg=mass),
    )
    bead = dict(start_m=first.tolist(),end_m=last.tolist(),plate_toe=a.tolist(),member_toe=b.tolist(),
                geometric_throat_m=height,**product["quantities"])
    return line,product,bead


def _clearance(joint,detail,weld,rectangles,beads,angle):
    bolt = detail["bolt"]
    plate = detail["plate"]
    projection = weld["hardware_projection_m"]
    if projection < bolt["length_m"]-detail["column_grip_m"]-plate["thickness_m"]-1e-12:
        raise AnalysisError("The hardware projection must include the full projecting bolt shaft")
    clearance = bolt["clear_diameter_m"]/2
    half = np.array([plate["width_m"],plate["height_m"]])/2
    edges = []
    sweep = {}
    for name,(x,y,width,height) in rectangles.items():
        low = np.array([x,y])
        high = low+[width,height]
        edges.extend(half-np.maximum(np.abs(low),np.abs(high)))
        sweep[name] = low,high+[0.,math.tan(angle)*projection]
    for name,row in beads.items():
        ends = np.array([row["start_m"],row["end_m"]])[:,:2]
        toe = ends+row["plate_toe"][:2]
        # Each toe and root sweeps parallel to a local X or Y axis.
        edges.extend(half-np.max(np.abs(toe),axis=0))
        scale = min(1.,projection/row["member_toe"][2])
        footprint = np.vstack([ends,toe,ends+scale*np.array(row["member_toe"][:2])])
        sweep["bead-"+name] = footprint.min(axis=0),footprint.max(axis=0)
    if min(edges) < weld["minimum_edge_m"]-1e-12:
        raise AnalysisError("The projected rafter or weld reaches the specified plate edge clearance")
    gaps = []
    for tag,pos in joint["hole_centres_xy_m"].items():
        for name,(low,high) in sweep.items():
            diff = np.array(pos)-np.clip(pos,low,high)
            gap = math.hypot(*diff)-clearance
            if gap <= 1e-12:
                raise AnalysisError(f"The hardware envelope at {tag} meets {name}")
            gaps.append((gap,tag,name))
    gap,bolt_id,nearest = min(gaps)
    return dict(min_plate_edge_m=float(min(edges)),min_hardware_gap_m=gap,bolt=bolt_id,nearest_feature=nearest)


def _layout(uid,joint,detail,section,weld,angle):
    """Eight straight beads at the projected cut of a symmetric sharp I rafter."""
    c,s = math.cos(angle),math.sin(angle)
    a = section["width_m"]/2
    h = section["depth_m"]/(2*c)
    b = section["web_thickness_m"]/2
    g = h-section["flange_thickness_m"]/c
    y = joint["rafter_intercept_from_centre_m"]
    z = detail["plate"]["thickness_m"]
    if weld["setback_m"] <= max(weld["plate_leg_m"],weld["member_leg_m"]*math.tan(angle)):
        raise AnalysisError("The setback must clear both the corner and the inclined flange")
    rectangles = dict(web=[-b,y-g,2*b,2*g],upper=[-a,y+g,2*a,h-g],lower=[-a,y-h,2*a,h-g])
    parts,lines,beads = [],{},{}
    def add(name,mid,length,offset,along):
        line,part,bead = _bead(name,joint,weld,mid,length,offset,along)
        line_id = uid+"-weld-"+name
        part.update(id=line_id,parent=uid)
        parts.append(part)
        lines[name] = line
        beads[name] = dict(bead,id=line_id)

    for side,i in (("left",-1),("right",1)):
        add("web-"+side,[b*i,y,z],2*g,[i,0.,0.],[0.,0.,1.])
    for flange,j in (("upper",1),("lower",-1)):
        add(flange+"-outer",[0.,y+j*h,z],2*a,[0.,j,0.],[0.,s,c])
        for side,i in (("left",-1),("right",1)):
            add(flange+"-inner-"+side,[i*(a+b)/2,y+j*g,z],a-b,[0.,-j,0.],[0.,s,c])
    checks = _clearance(joint,detail,weld,rectangles,beads,angle)
    return dict(welds=lines,beads=beads,rafter_cut_xywh_m=rectangles,**checks),parts


def _basis(study,detail,locked,rafter,weld):
    from ._analysis_end_plate import knee_action_basis
    from ._analysis_knees import portal_knees
    from .exchange import clashes
    from ._exchange_geometry import solid

    base = knee_action_basis(study,detail,locked)
    spatial = (study["input"]["study"] if study["operation"]=="warehouse_footings" else study)["input"]
    model = spatial["model"]
    geometry = portal_knees(model,detail,locked)["detail_model"]
    section = _section(spatial,rafter)
    _fillet(weld)
    angle = math.radians(model["params"]["pitch"])
    totals = dict(weld_length_m=0.,weld_volume_m3=0.,weld_mass_kg=0.)
    joints = {}
    for uid,joint in sorted(base["joints"].items()):
        selected = base["templates"][joint["detail_sha256"]]
        layout,products = _layout(uid,joint,selected,section,weld,angle)
        joints[uid] = dict(joint,**layout)
        for product in products:
            try:
                body = solid(product)
            except ValueError as error:
                raise AnalysisError(str(error)) from error
            if not math.isclose(body.volume,product["quantities"]["weld_volume_m3"],rel_tol=1e-8):
                raise AnalysisError("Weld cross section and extrusion volume disagree")
            for key in totals:
                totals[key] += product["quantities"][key]
            geometry["elements"].append(product)
            geometry["connections"].append(dict(id=product["id"]+"-bond",source=weld["source"],
                                                 **{"from":product["id"],"to":uid+"-plate"}))
    if len(joints)*len(base["cases"])>512:
        raise AnalysisError("Use at most 512 joint and combination pairs for the weld study")
    try:
        conflicts = clashes(geometry)["issues"]
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    if conflicts:
        raise AnalysisError("Resolve physical bead or detail overlaps before the weld calculation")
    digest = fingerprint(dict(schema="knee-welds-v1",study=study,detail=detail,locked=locked,rafter=rafter,weld=weld))
    info = dict(
        basis_sha256=digest,knee_action_sha256=base["basis_sha256"],source_sha256=base["study_sha256"],
        revision=base["revision"],source=base["source"],section=section,totals=totals,
        cases=base["cases"],joints=joints,templates=base["templates"],issue_allowed=False,review_required=True,
    )
    return info,geometry


@numerical
def knee_weld_basis(study,detail,locked,rafter,weld):
    """Check projected rafter geometry, bead lengths and fastener envelopes."""
    info,geometry = _basis(study,detail,locked,rafter,weld)
    return dict(info,detail_model=geometry)


@numerical
def portal_knee_welds(study,detail,locked,rafter,weld,basis_sha256,limits=None):
    """Transfer the full cut action to the elastic weld group at each rafter end."""
    basis,geometry = _basis(study,detail,locked,rafter,weld)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("The weld basis changed. Review the frame, member profile and detail")
    allowed = _limits(limits)
    results,peaks = {},{}
    for uid,joint in basis["joints"].items():
        group = _Group(joint["welds"])
        results[uid] = {}
        for case,row in joint["cases"].items():
            # The input action is already reduced to the plate-column face
            # centre. The weld solve translates its moment to the throat group.
            action = dict(row["action"],xyz_m=[0.,0.,0.])
            out = group.solve(action,allowed)
            results[uid][case] = out
            for metric,peak in out["peaks"].items():
                if metric not in peaks or peak["value"]>peaks[metric]["value"]:
                    peaks[metric] = dict(peak,joint=uid,case=case)
    return dict(
        basis=basis,detail_model=geometry,responses=results,peaks=peaks,limits=limits,
        issue_allowed=False,review_required=True,
        warnings=["Check the brace load path and weld assumptions. The rafter cut supplies all actions.",
                  "The detail model omits columns and rafters. The solids represent nominal fillet geometry."],
        scope="Sharp I-section end cuts and triangular weld beads with supplied effective throats. "
              "Small elastic movements between rigid parts. The frame keeps its original joint stiffness. "
              "No end returns, root gaps, prying, fatigue, thermal distortion or code resistance.",
    )
