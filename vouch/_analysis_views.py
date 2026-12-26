"""Static engineering diagrams and VTK XML from a single, checked study."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from .typography import BODY, TITLE
from .analysis import AnalysisError
from ._analysis_loads import fingerprint


@dataclass
class Mesh:
    vtk_type: int
    quantity: str
    label: str
    unit: str
    points: list = field(default_factory=list)
    vectors: list = field(default_factory=list)
    names: list = field(default_factory=list)
    cells: list = field(default_factory=list)
    elements: list = field(default_factory=list)
    values: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    relative: bool = False
    selection: str = ""
    spatial: bool = False
    actual_shape: bool = False
    point_extra: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)

    def point(self, key, coord, displacement):
        self.points.append(tuple(coord))
        self.vectors.append(tuple(displacement))
        self.names.append(key)

    def element(self, key, indices, value):
        self.elements.append(key)
        self.cells.append(tuple(indices))
        self.values.append(value)


def _coordinates(mesh, nodes, displacements, *, plate=False):
    index = {}
    for key, xyz in nodes.items():
        index[key] = len(mesh.points)
        u = displacements[key]
        if plate:
            u = [0., 0., u[0]]
        elif mesh.vtk_type == 3:
            u = [u[0], u[1], 0.]
        mesh.point(key, list(xyz) + [0.]*(3-len(xyz)), u[:3])
    return index


def _laminate(data, selection):
    from ._analysis_panels import _COMPONENTS

    parts = (selection or _COMPONENTS[0]).split("/",2) if isinstance(selection,(str,type(None))) else []
    if len(parts) not in (1,3) or parts[0] not in _COMPONENTS:
        raise AnalysisError("Choose normal_1_Pa, normal_2_Pa or shear_12_Pa for a panel field")
    folded="panels" in data["basis"]
    if folded:
        sequences={k:list(p["interfaces"]) for k,p in data["basis"]["panels"].items()}
        layers=set.intersection(*(set(v) for v in sequences.values()))
    else:
        layers = list(data["basis"]["interfaces"])
    component = parts[0]
    field = _COMPONENTS.index(component)
    label = ("Material 1", "Material 2", "In-plane shear")[field]
    if len(parts) == 3:
        _,face,layer = parts
        if face not in ("negative","positive") or layer not in layers:
            raise AnalysisError("Choose a known layer and a positive or negative face")
        mesh = Mesh(9,"signed_"+component,label+" at the selected layer face centre","Pa")
        mesh.selection = label + " / " + layer + " / " + face
    else:
        mesh = Mesh(9,"absolute_peak_"+component,label+" magnitude over layer corners","Pa")
        mesh.selection = label + " / absolute peak"
    index = _coordinates(mesh,data["nodes"],data["displacements"])
    cells = list(data["elements"].values())
    for key,row in data["elements"].items():
        stress = (row["layer_faces"][layer][face][field] if len(parts)==3
                  else abs(row["peaks"][component]["signed_Pa"]))
        mesh.element(key,[index[n] for n in row["nodes"]],stress)
    for key in _COMPONENTS:
        mesh.extra["governing_"+key] = [cell["peaks"][key]["signed_Pa"] for cell in cells]
    mesh.extra["peak_layer_from_negative_face"] = [
        1+(sequences[c["panel"]] if folded else layers).index(c["peaks"][component]["layer"]) for c in cells]
    if folded:
        mesh.spatial=True
        mesh.extra["net_traction_Pa"]=[cell["net_traction_Pa"] for cell in cells]
        for i,k in enumerate(("local_x","local_y","normal")):
            mesh.extra[k]=[data["basis"]["panels"][c["panel"]]["axes"][i] for c in cells]
    mesh.extra["peak_z_m"] = [c["peaks"][component]["z_m"] for c in cells]
    for key in ("pressure_Pa","strain_mid","curvature_per_m","membrane_N_per_m","moments_Nm_per_m",
                "shear_N_per_m","strain_energy_J"):
        mesh.extra[key] = [cell[key] for cell in cells]
    return mesh


def _continuum(data):
    solid = "volume_m3" in data
    if solid:
        mesh = Mesh(10, "von_mises_Pa", "Element von Mises stress", "Pa")
        extra = ("stress_Pa", "strain", "volume_m3")
    else:
        mesh = Mesh(9, "max_skin_von_mises_Pa", "Larger skin von Mises stress", "Pa")
        extra = ("stress_plus_Pa", "stress_minus_Pa", "curvature_per_m",
                 "strain_mid", "moments_Nm_per_m", "shear_N_per_m", "pressure_Pa")
    index = _coordinates(mesh, data["nodes"], data["displacements"], plate=data.get("kind") == "plate")
    for key, cell in data["elements"].items():
        stress = cell["von_mises_Pa"] if solid else max(cell["von_mises_plus_Pa"], cell["von_mises_minus_Pa"])
        mesh.element(key, [index[n] for n in cell["nodes"]], stress)
    for name in extra:
        mesh.extra[name] = [cell[name] for cell in data["elements"].values()]
    return mesh


def _frame(nodes, result):
    mesh = Mesh(3, "axial_stress_Pa", "Mean axial stress at segment centres", "Pa")
    bending = []
    for name, member in result["members"].items():
        a, b = nodes[member["start"]], nodes[member["end"]]
        samples = member["stations"]
        forces = member["local_end_actions_N_N_Nm"]
        load = -(forces[1]+forces[4])/member["length_m"]
        for i, point in enumerate(samples):
            t = i/(len(samples)-1)
            coords = [(1-t)*x + t*y for x, y in zip(a, b)] + [0.]
            mesh.point([name, i], coords, (point["ux_m"], point["uy_m"], 0.))
            if i:
                last = len(mesh.points)-1
                mesh.element(name, [last-1, last], (samples[i-1]["axial_Pa"]+point["axial_Pa"])/2)
                if member["kind"] == "frame":
                    x = (samples[i-1]["x_m"] + point["x_m"])/2
                    bending.append(-forces[2] + forces[1]*x + load*x*x/2)
    if len(bending) == len(mesh.cells):
        if max(map(abs, mesh.values)) < 1e-9 and max(map(abs, bending)) > 1e-9:
            mesh.extra[mesh.quantity] = mesh.values
            mesh.quantity, mesh.label, mesh.unit = "moment_Nm", "Bending moment at segment centres", "Nm"
            mesh.values = bending
        else:
            mesh.extra["moment_Nm"] = bending
    return mesh


def _space_frame(nodes, data):
    mesh = Mesh(3, "axial_stress_Pa", "Mean axial stress at segment centres", "Pa", spatial=True)
    bending, torsion, strain = [], [], []
    for uid, member in data["members"].items():
        a, b = nodes[member["start"]], nodes[member["end"]]
        samples = member["stations"]
        for i, row in enumerate(samples):
            t = i/(len(samples)-1)
            mesh.point([uid, i], [(1-t)*x + t*y for x, y in zip(a, b)], row["translation_m"])
            if i == 0:
                continue
            left = samples[i-1]
            last = len(mesh.points)-1
            mesh.element(uid, [last-1, last], (left["axial_Pa"] + row["axial_Pa"])/2)
            if member["kind"] == "truss":
                bending.append(0.)
                torsion.append(0.)
                strain.append(0.)
            else:
                if "shear" in member:
                    strain.append(math.hypot(*((a+b)/2 for a,b in zip(
                        left["shear_strain_local_yz"], row["shear_strain_local_yz"]))))
                # Interpolate quadratic moment diagrams exactly at cell centres.
                _, qy, qz = member["local_line_load_N_m"]
                dx = row["x_m"]-left["x_m"]
                tx, my, mz = [(x+y)/2 for x, y in zip(left["moment_local_Nm"], row["moment_local_Nm"])]
                torsion.append(tx)
                bending.append(math.hypot(my + qz*dx**2/8, mz - qy*dx**2/8))
    mesh.extra.update(bending_resultant_Nm=bending, torsion_Nm=torsion)
    if "shear_strain_energy_J" in data and len(strain)==len(mesh.values):
        mesh.extra["transverse_shear_strain"] = strain
    if max(map(abs, mesh.values)) < 1e-9 and max(bending+list(map(abs, torsion))) > 1e-9:
        mesh.extra[mesh.quantity] = mesh.values
        if max(bending) >= max(map(abs, torsion)):
            mesh.quantity, mesh.label = "bending_resultant_Nm", "Bending magnitude at segment centres"
        else:
            mesh.quantity, mesh.label = "torsion_Nm", "Signed torque at segment centres"
        mesh.values, mesh.unit = mesh.extra.pop(mesh.quantity), "Nm"
    return mesh


def _chosen(entries, selection, prefix):
    if selection is None:
        raise AnalysisError(f"Select a {prefix} from 1 to {len(entries)}")
    try:
        index = int(selection)
    except (TypeError, ValueError) as error:
        raise AnalysisError(f"Select a {prefix} by one-based index") from error
    if str(index) != str(selection) or not 1 <= index <= len(entries):
        raise AnalysisError(f"Select a {prefix} from 1 to {len(entries)}")
    return entries[index-1], f"{prefix.title()} {index}"


def _modal(inputs, data, selection):
    mode, label = _chosen(data["modes"], selection, "mode")
    mesh = Mesh(3, "mode_amplitude", "Segment modal amplitude", "relative", relative=True)
    if "frequency_Hz" in mode:
        mesh.selection = f"{label}   /   {mode['frequency_Hz']:.6g} Hz"
    else:
        mesh.selection = f"{label}   /   Load multiplier {mode['critical_factor']:.6g}"
    return _flex_path(mesh, inputs, data, mode["shape"], mode["end_rotations"])


def _spatial_mode(data,selection):
    mesh = Mesh(3,"mode_amplitude","Translation amplitude","relative",relative=True,spatial=True)
    if "results" in data:
        name,_,rank = selection.rpartition("/") if isinstance(selection,str) else ("","","")
        if name not in data["results"] or not data["results"][name]["modes"]:
            raise AnalysisError("Select path/rank for a calculated buckling mode")
        mode,label = _chosen(data["results"][name]["modes"],rank,"mode")
        mesh.selection = f"{_display_text(name,10)}/{label} x{mode['critical_factor']:.6g}"
    else:
        mode,label = _chosen(data["modes"],selection,"mode")
        mesh.selection = f"{label}   /   {mode['frequency_Hz']:.6g} Hz"
    return _spatial_path(data,mode,mesh)


def _spatial_path(data,mode,mesh):
    from ._analysis_spatial_system import shape_at

    rotations,twists = [],[]
    for uid,(i,j) in data["element_nodes"].items():
        a,b = data["nodes"][i],data["nodes"][j]
        axis = data["local_axes_global"].get(uid)
        for index in range(9):
            t = index/8
            u,_ = shape_at(data,mode,uid,t)
            mesh.point([uid,index],[(1.-t)*x+t*y for x,y in zip(a,b)],u)
            if index:
                last = len(mesh.points)-1
                mesh.element(uid,[last-1,last],max(math.hypot(*v) for v in mesh.vectors[-2:]))
                _,r = shape_at(data,mode,uid,t-1/16)
                rotations.append(r)
                twists.append(sum(x*y for x,y in zip(axis[0],r)) if axis else 0.)
    mesh.extra.update(section_rotation=rotations,local_twist=twists)
    if not mesh.relative:
        mesh.extra={"section_rotation_rad":rotations,"local_twist_rad":twists}
        return mesh
    if max(mesh.values)<1e-10*max(map(abs,twists)):
        mesh.extra[mesh.quantity] = mesh.values
        mesh.quantity,mesh.label = "local_twist","Local twist amplitude"
        mesh.values = mesh.extra.pop(mesh.quantity)
    return mesh


def _flex_path(mesh, inputs, data, shape, rotations):
    """Interpolate translations with both independent released end rotations."""
    for name, segments in sorted(data["segments"].items()):
        source = inputs["members"][name]
        for segment in segments:
            a, b = data["element_nodes"][segment]
            ax, ay = data["nodes"][a]
            bx, by = data["nodes"][b]
            ux, uy, _ = shape[a]
            vx, vy, _ = shape[b]
            length = math.hypot(bx-ax, by-ay)
            c, s = (bx-ax)/length, (by-ay)/length
            for j in range(9):
                t = j/8
                dx, dy = (1-t)*ux+t*vx, (1-t)*uy+t*vy
                if source["kind"] == "frame":
                    r, q = rotations[segment]
                    v1, v2 = -s*ux+c*uy, -s*vx+c*vy
                    v = ((1-t)**2*((1+2*t)*v1+length*t*r)
                         +t*t*((3-2*t)*v2-length*(1-t)*q))
                    correction = v-((1-t)*v1+t*v2)
                    dx, dy = dx-s*correction, dy+c*correction
                mesh.point([segment, j], ((1-t)*ax+t*bx, (1-t)*ay+t*by, 0.), (dx, dy, 0.))
                if j:
                    last = len(mesh.points)-1
                    mesh.element(segment, [last-1, last],
                                 max(math.hypot(*v) for v in mesh.vectors[-2:]))
    return mesh


def _history(inputs, data, operation, selection):
    bar = operation == "nonlinear_truss"
    row, label = _chosen(data["steps" if bar else "samples"], selection, "sample")
    if bar:
        mesh = Mesh(3, "axial_stress_Pa", "Current axial stress", "Pa")
        mesh.selection = f"{label}   /   Load fraction {row['fraction']:.6g}"
    else:
        mesh = Mesh(3, "peak_node_motion_m", "Larger end displacement", "m")
        mesh.selection = f"{label}   /   {row['time_s']:.6g} s"
    index = _coordinates(mesh, inputs["nodes"], row["displacements"])
    for name, member in inputs["members"].items():
        pair = [index[member[k]] for k in ("start", "end")]
        scalar = (row["members"][name]["axial_Pa"] if bar
                  else max(math.hypot(*mesh.vectors[i]) for i in pair))
        mesh.element(name, pair, scalar)
    return mesh


def _deformed_spatial_frame(data,selection):
    step,label=_chosen(data["steps"],selection,"increment")
    mesh=Mesh(3,"axial_force_N","Mean chord force","N",spatial=True,actual_shape=True)
    mesh.selection=f"Step {step['increment']} x {step['load_factor']:.6g}"
    strains,rotations=[],[]
    for name,(a,b) in data["element_nodes"].items():
        item=step["members"][name]
        initial=[data["nodes"][key] for key in (a,b)]
        current=[[x+y for x,y in zip(p,step["displacements"][key])] for p,key in zip(initial,(a,b))]
        beam=name in data["local_axes_global"]
        if beam:
            axis=data["local_axes_global"][name][0]
            vectors=[]
            for key in (a,b):
                R=(step["release_rotation_matrices"][name] if data["released_nodes"].get(name)==key
                   else step["rotation_matrices"][key])
                vectors.append([math.fsum(x*y for x,y in zip(row,axis)) for row in R])
            length=math.dist(*initial)
            angle=max(math.hypot(*v) for v in item["relative_rotations_rad"])
        count=6 if beam else 1
        for i in range(count+1):
            t=i/count
            point=[x+(y-x)*t for x,y in zip(*initial)]
            if beam:
                # Same cubic centreline as the work of the dead line force.
                pos=[x+(y-x)*t*t*(3.-2.*t)+length*t*(1.-t)*((1.-t)*p-t*q)
                     for (x,y),(p,q) in zip(zip(*current),zip(*vectors))]
            else:
                pos=[x+(y-x)*t for x,y in zip(*current)]
            mesh.point([name,i],point,[x-y for x,y in zip(pos,point)])
            if i:
                j=len(mesh.points)-1
                mesh.element(name,[j-1,j],item["axial_N"])
                strains.append(item["axial_strain"])
                rotations.append(angle if beam else 0.)
    mesh.extra.update(chord_strain=strains,max_relative_rotation_rad=rotations)
    if max(map(abs,strains))<1.e-12:
        mesh.extra[mesh.quantity]=mesh.values
        mesh.quantity,mesh.label,mesh.unit="translation_m","Translation magnitude at display segments","m"
        mesh.values=[.5*(math.hypot(*mesh.vectors[i])+math.hypot(*mesh.vectors[j])) for i,j in mesh.cells]
    if all(abs(p[2]-mesh.points[0][2])<1.e-12 and abs(u[2])<1.e-12 for p,u in zip(mesh.points,mesh.vectors)):
        mesh.spatial=False
    return mesh


def _deformed_frame(data, selection):
    step, label = _chosen(data["steps"], selection, "sample")
    mesh = Mesh(3, "moment_Nm", "Current bending moment at segment centres", "Nm", actual_shape=True)
    mesh.selection = f"{label}   /   Load fraction {step['fraction']:.6g}"
    axial = []
    for name, (a, b) in data["element_nodes"].items():
        row = step["members"][name]
        x, y = data["nodes"][a]
        dx, dy = data["nodes"][b][0]-x, data["nodes"][b][1]-y
        ux, uy, _ = step["displacements"][a]
        vx, vy, _ = step["displacements"][b]
        c = (dx+vx-ux)/row["length_m"]
        s = (dy+vy-uy)/row["length_m"]
        r1, r2 = row.get("local_end_rotation_rad", (0., 0.))
        m1, m2 = row.get("section_moments_Nm", (0., 0.))
        for j in range(9):
            t = j/8
            v = math.hypot(dx, dy)*t*(1-t)*((1-t)*r1-t*r2)
            mesh.point([name, j], (x+t*dx, y+t*dy, 0.),
                       ((1-t)*ux+t*vx-s*v, (1-t)*uy+t*vy+c*v, 0.))
            if j:
                last = len(mesh.points)-1
                mesh.element(name, [last-1, last], m1+(m2-m1)*(j-.5)/8)
                axial.append(row["axial_Pa"])
    mesh.extra["axial_stress_Pa"] = axial
    return mesh


def _weld_selection(data,selection):
    if selection is None:
        peak = data["peaks"]["resultant_Pa"]
        selection = peak["joint"]+"/"+peak["case"]
    if not isinstance(selection,str) or "/" not in selection:
        raise AnalysisError("Select a joint and load combination such as F002-south-knee/wind")
    uid,case = selection.split("/",1)
    if case not in data["responses"].get(uid,{}):
        raise AnalysisError("The selected joint and combination have no weld result")
    return selection,data["basis"]["joints"][uid],data["responses"][uid][case]


def _weld_mesh(result,selection="",joint=None):
    from ._exchange_geometry import transform

    mesh = Mesh(3,"peak_throat_stress_Pa","Peak throat stress per interval","Pa",spatial=True,
                selection=selection)
    axes = joint["axes"] if joint else None
    components = ("along_Pa","across_Pa","normal_Pa")
    mesh.extra = {key:[] for key in components}
    for key,line in result["welds"].items():
        a,b = line["ends"]
        uid = joint["beads"][key]["id"] if joint else key
        def values(field,t):
            return [(1-t)*u+t*v for u,v in zip(a[field],b[field])]
        for i in range(9):
            t = i/8
            p = values("xyz_m",t)
            d = values("movement_m",t)
            if axes:
                p = transform(joint["plate_centre_at_column_m"],axes,p)
                d = transform([0.,0.,0.],axes,d)
            mesh.point([uid,i],p,d)
            if i:
                ends = (values("components_Pa",t-1/8),values("components_Pa",t))
                high = max(ends,key=lambda e:math.hypot(*e))
                last = len(mesh.points)-1
                mesh.element(uid,[last-1,last],math.hypot(*high))
                for name,v in zip(components,high):
                    mesh.extra[name].append(v)
    return mesh


def _profile_mesh(data):
    from ._analysis_round import circular_midpoints

    mesh = _space_frame(data["nodes"], data)
    mesh.extra[mesh.quantity] = mesh.values
    mesh.values = []
    circular = False
    for uid, member in data["members"].items():
        if member["kind"]=="truss":
            mesh.values.extend(r["axial_Pa"] for r in member["stations"][1:])
            continue
        if "annulus" in data["basis"]["profiles"][uid]:
            mesh.values.extend(circular_midpoints(uid,member,data["basis"]))
            circular = True
            continue
        # Recover the signed corner stress at the centre of each plotted interval.
        prop = data["basis"]["members"][uid]
        _, qy, qz = member["local_line_load_N_m"]
        for a,b in zip(member["stations"], member["stations"][1:]):
            dx = b["x_m"]-a["x_m"]
            normal = []
            for key, (y,z) in prop["fibres"].items():
                avg = (a["normal_stress_Pa"][key]+b["normal_stress_Pa"][key])/2
                normal.append(avg+dx**2/8*(qz*z/prop["inertia_y"]+qy*y/prop["inertia_z"]))
            mesh.values.append(max(normal,key=abs))
    mesh.quantity = "governing_corner_Pa"
    mesh.label, mesh.unit = "Signed corner stress at segment centres", "Pa"
    if circular:
        mesh.quantity = "governing_surface_Pa"
        mesh.label = "Signed normal stress at segment centres"
    return mesh


def study_mesh(request, report, selection=None):
    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale study result")
    op, inputs, data = request["operation"], request["input"], report["result"]
    if op=="spatial_history":
        key=str(selection)
        if key not in data["snapshots"]:
            raise AnalysisError("Select a retained one-based time sample")
        state=data["snapshots"][key]
        mesh=Mesh(3,"sampled_translation_m","Relative translation","m",spatial=True,
                  selection=f"{key}   /   {state['time_s']:.6g} s")
        return _spatial_path(data,state,mesh)
    if op=="spatial_spectrum":
        axis,_,rank=selection.rpartition("/") if isinstance(selection,str) else ("","","")
        if axis not in data["directions"]:
            raise AnalysisError("Select a spectrum direction and one-based mode as direction/rank")
        row,label=_chosen(data["directions"][axis]["modes"],rank,"mode")
        mesh=_spatial_mode(data,rank)
        amplitude=row["modal_coordinate_sqrt_kg_m"]
        mesh.relative=False
        mesh.vectors=[tuple(x*amplitude for x in v) for v in mesh.vectors]
        mesh.extra["section_rotation_rad"]=[
            [v*amplitude for v in r] for r in mesh.extra.pop("section_rotation")]
        if mesh.quantity=="local_twist":
            mesh.quantity,mesh.label,mesh.unit="local_twist_rad","Individual mode twist","rad"
            mesh.values=[v*amplitude for v in mesh.values]
            mesh.extra["translation_m"]=[v*abs(amplitude) for v in mesh.extra.pop("mode_amplitude")]
        else:
            mesh.quantity,mesh.label,mesh.unit="modal_translation_m","Individual mode translation","m"
            mesh.values=[v*abs(amplitude) for v in mesh.values]
            mesh.extra["local_twist_rad"]=[v*amplitude for v in mesh.extra.pop("local_twist")]
        mesh.selection=f"{_display_text(axis,14)}/{label}"
        return mesh
    if op in ("spatial_modal","spatial_buckling"):
        return _spatial_mode(data,selection)
    if op=="spatial_corotational":
        return _deformed_spatial_frame(data,selection)
    if op == "member_weight":
        from ._analysis_weight_views import weight_mesh
        return weight_mesh(data, selection)
    if op in ("shell_frame","warehouse_roof"):
        if selection=="frame":
            view=_space_frame(data["replay_study"]["input"]["nodes"],data["frame"])
            view.selection="frame"
            return view
        return _laminate(data["shell"],selection)
    if op=="warehouse_soil_frame":
        from ._analysis_soil_view import frame_mesh
        return frame_mesh(data,selection)
    if op in ("foundation_contact","warehouse_pad_contact") and selection=="contact":
        from ._analysis_soil_view import soil_mesh
        return soil_mesh(data)
    if op in ("quadratic_solid","warehouse_pad_solid","foundation_contact","warehouse_pad_contact"):
        from ._analysis_brick_view import brick_mesh
        return brick_mesh(data,selection)
    if op=="flexible_plate":
        choices={
            "contact":("mean_pressure_Pa","Mean contact pressure over each cell","Pa"),
            "bending":("bending_face_von_mises_Pa","Peak face stress from gross bending","Pa"),
            "movement":("mean_w_m","Mean transverse displacement","m"),
            "fraction":("contact_fraction","Compressed share of cell area","1")}
        if selection is None:
            selection="contact"
        if not isinstance(selection,str) or selection not in choices:
            raise AnalysisError("Select contact, bending, movement or fraction for a flexible plate")
        values=data["mesh"]
        mesh=Mesh(9,*choices[selection])
        mesh.selection=selection
        for i,((x,y),motion) in enumerate(zip(values["points_xy_m"],values["motion_m_rad_rad"])):
            mesh.point(i,[x,y,0.],[0.,0.,motion[0]])
        for i,vertices in enumerate(values["elements"]):
            mesh.element(str(i),vertices,values["fields"][mesh.quantity][i])
        mesh.extra={k:v for k,v in values["fields"].items() if k!=mesh.quantity}
        return mesh
    if op=="spatial_bracing" and selection in (None,"link_force","change","unused"):
        mesh=_space_frame(data["nodes"],data)
        flags,engaged,forces,changes,free=[],[],[],[],[]
        for member in data["members"].values():
            link=member.get("brace",{})
            n=len(member["stations"])-1
            flags.extend([float(bool(link))]*n)
            engaged.extend([float(link.get("engaged",False))]*n)
            forces.extend([link.get("axial_N",0.)]*n)
            changes.extend([link.get("change_N",0.)]*n)
            free.extend([link.get("unused_travel_m",0.)]*n)
        mesh.extra.update(is_link=flags,engaged_link=engaged,axial_link_N=forces,
                          force_change_N=changes,unused_travel_m=free)
        if selection:
            mesh.extra[mesh.quantity]=mesh.values
            mesh.quantity,mesh.label,mesh.unit={
                "link_force":("axial_link_N","Link force. Beams show zero","N"),
                "change":("force_change_N","Link force change from bilateral","N"),
                "unused":("unused_travel_m","Unused travel of one-way links","m")
            }[selection]
            mesh.values=mesh.extra.pop(mesh.quantity)
            mesh.selection=selection
        return mesh
    if op=="spatial_thermal" and selection in (None,"temperature","free_strain","total_strain"):
        mesh=_space_frame(data["nodes"],data)
        changes,free,total=[],[],[]
        for member in data["members"].values():
            start,end=member["thermal"]["change_C"]
            stations=member["stations"]
            for index,(left,right) in enumerate(zip(stations,stations[1:])):
                changes.append(start+(end-start)*((index+.5)/(len(stations)-1)))
                free.append((left["free_axial_strain"]+right["free_axial_strain"])/2.)
                total.append((left["total_axial_strain"]+right["total_axial_strain"])/2.)
        mesh.extra.update(temperature_change_C=changes,free_axial_strain=free,total_axial_strain=total)
        if selection:
            mesh.extra[mesh.quantity]=mesh.values
            mesh.quantity,mesh.label,mesh.unit={
                "temperature":("temperature_change_C","Centroid temperature change","deg C"),
                "free_strain":("free_axial_strain","Free axial strain","1"),
                "total_strain":("total_axial_strain","Total axial strain","1")
            }[selection]
            mesh.values=mesh.extra.pop(mesh.quantity)
            mesh.selection=selection
        return mesh
    if op in ("space_frame", "profile_frame", "spatial_thermal", "spatial_bracing") and selection == "shear":
        mesh = _space_frame(inputs["nodes"] if op == "space_frame" else data["nodes"], data)
        if "transverse_shear_strain" not in mesh.extra:
            raise AnalysisError("Supply effective areas for all frame members before plotting shear strain")
        mesh.extra[mesh.quantity] = mesh.values
        mesh.quantity, mesh.unit = "transverse_shear_strain", "1"
        mesh.label = "Transverse shear strain magnitude at segment centres"
        mesh.values = mesh.extra.pop(mesh.quantity)
        mesh.selection = "shear"
        return mesh
    if selection is not None and op not in ("panel_refinement", "folded_refinement", "warehouse_roof_refinement", "laminated_panel", "folded_shell", "portal_sizing", "combinations", "modal", "buckling", "nonlinear_truss",
                                            "transient", "portal_pressures", "seismic_spectrum", "seismic_history",
                                            "roof_truss", "braced_bays", "warehouse_space", "warehouse_footings", "warehouse_soil_cases", "spatial_cases",
                                            "portal_knee_welds", "member_deflection", "nonlinear_frame"):
        raise AnalysisError("This operation has no case or sample selector")
    if op=="member_deflection":
        from ._analysis_beam_views import deflection_mesh
        return deflection_mesh(data,selection)
    if op in ("panel_refinement","folded_refinement","warehouse_roof_refinement"):
        from .analysis_studies import run_study

        refined = run_study(data["final_study"])
        if data["series"][-1]["input_sha256"] != refined["input_sha256"]:
            raise AnalysisError("Stale refined panel")
        if op=="warehouse_roof_refinement":
            return study_mesh(data["final_study"],refined,selection)
        return _laminate(refined["result"], selection)
    if op in ("laminated_panel","folded_shell"):
        return _laminate(data, selection)
    if op in ("surface", "solid", "solid_box"):
        return _continuum(data)
    if op == "frame":
        return _frame(inputs["nodes"], data)
    if op=="spatial_weld_group":
        return _weld_mesh(data)
    if op=="portal_knee_welds":
        name,joint,row = _weld_selection(data,selection)
        return _weld_mesh(row,name,joint)
    if op == "space_frame":
        return _space_frame(inputs["nodes"], data)
    if op == "profile_frame":
        return _profile_mesh(data)
    if op in ("warehouse_space", "warehouse_footings", "warehouse_soil_cases", "spatial_cases"):
        if not isinstance(selection, str) or selection not in data["combinations"]:
            raise AnalysisError("Select a named spatial load combination")
        if selection in data.get("blocked", []):
            raise AnalysisError("The selected combination has no stable contact result")
        analysis=data["combinations"][selection]["results"]
        if op in ("warehouse_space","warehouse_soil_cases") and "physical" in data["basis"]:
            source=data["basis"] if op=="warehouse_space" else dict(data["basis"],model=data["frame_model"])
            ids={segment:physical for physical,parts in data["segments"].items() for segment in parts}
            basis=dict(nodes=data["nodes"],
                       profiles={k:source["physical"]["profiles"][uid] for k,uid in ids.items()},
                       members={k:source["model"]["members"][uid] for k,uid in ids.items()})
            mesh=_profile_mesh(dict(analysis,basis=basis,nodes=data["nodes"]))
            mesh.label="Signed normal stress at segment centres"
        else:
            mesh = _space_frame(data["nodes"], analysis)
        mesh.selection = selection
        return mesh
    if op in ("roof_truss", "braced_bays"):
        if not isinstance(selection, str) or selection not in data["cases"]:
            raise AnalysisError("Select a named joint load case")
        case = data["cases"][selection]
        mesh = _frame(data["model"]["nodes"], case["results"])
        inactive = len(data["model"]["members"]) - len(case["results"]["members"])
        mesh.selection = selection + (f"   /   {inactive} inactive omitted" if inactive else "")
        return mesh
    if op == "warehouse" and data["status"] == "calculated":
        return _frame(data["geometry"]["nodes"], data["results"])
    if op == "combinations":
        if not isinstance(selection, str) or selection not in data["combinations"]:
            raise AnalysisError("Select one named load combination")
        mesh = _frame(data["nodes"], data["combinations"][selection]["results"])
        mesh.selection = selection
        return mesh
    if op == "portal_sizing":
        from ._analysis_sizing import sizing_frame
        from ._analysis_loads import solve_combinations

        parts = selection.split("/",2) if isinstance(selection,str) else []
        if len(parts) != 3 or data["candidates"].get(parts[0],{}).get("status") != "calculated":
            raise AnalysisError("Select a calculated trial, frame and combination such as S0013/F001/wind")
        trial, frame, name = parts
        source = sizing_frame(**inputs,candidate=trial,frame=frame)
        case = solve_combinations(**source["input"])
        if name not in case["combinations"]:
            raise AnalysisError("Select a known combination from the trial")
        mesh = _frame(case["nodes"],case["combinations"][name]["results"])
        mesh.selection = selection
        return mesh
    if op == "portal_pressures":
        frame, _, name = (selection if isinstance(selection, str) else "").partition("/")
        if frame not in data["frames"] or name not in data["frames"][frame]["combinations"]:
            raise AnalysisError("Select a frame and combination such as F001/gravity")
        info = data["frames"][frame]
        mesh = _frame(info["nodes"], info["combinations"][name]["results"])
        mesh.selection = selection
        return mesh
    if op in ("modal", "buckling"):
        return _modal(inputs, data, selection)
    if op == "seismic_history":
        step, label = _chosen(data["samples"], selection, "sample")
        mesh = Mesh(3, "relative_translation_m", "Translation relative to the ground", "m")
        mesh.selection = f"{label}   /   {step['time_s']:.6g} s"
        return _flex_path(mesh, inputs["model"], data, step["displacements"], step["end_rotations"])
    if op == "seismic_spectrum":
        mesh = _modal(inputs["model"], data, selection)
        mode, _ = _chosen(data["modes"], selection, "mode")
        amplitude = mode["modal_coordinate_sqrt_kg_m"]
        mesh.vectors = [tuple(x*amplitude for x in vector) for vector in mesh.vectors]
        mesh.values = [x*abs(amplitude) for x in mesh.values]
        mesh.relative = False
        mesh.quantity, mesh.label, mesh.unit = "modal_translation_m", "Individual modal translation", "m"
        return mesh
    if op in ("nonlinear_truss", "transient"):
        return _history(inputs, data, op, selection)
    if op == "nonlinear_frame":
        return _deformed_frame(data, selection)
    raise AnalysisError("No solved display field is available for this operation")


def _array(parent, name, rows, dtype="Float64", **attrs):
    n = len(rows[0]) if isinstance(rows[0], (tuple, list)) else 1
    element = ET.SubElement(parent, "DataArray", type=dtype, Name=name, format="ascii",
                            NumberOfComponents=str(n), **attrs)
    values = rows if n == 1 else (v for row in rows for v in row)
    element.text = " ".join(map(str, values))


def as_vtu(mesh, report):
    """Serial VTK XML with original coordinates and unscaled movement vectors."""
    root = ET.Element("VTKFile", type="UnstructuredGrid", version="0.1", byte_order="LittleEndian")
    grid = ET.SubElement(root, "UnstructuredGrid")
    identifiers = {
        "input_sha256": report["input_sha256"], "operation": report["operation"],
        "revision": report["revision"], "review_required": True, "issue_allowed": False,
        "selection": mesh.selection, "point_ids": mesh.names, "cell_ids": mesh.elements,
    }
    identifiers.update(mesh.metadata)
    raw = json.dumps(identifiers, separators=(",", ":"), sort_keys=True).encode()
    _array(ET.SubElement(grid, "FieldData"), "VouchMetadataUTF8", list(raw), "UInt8",
           NumberOfTuples=str(len(raw)))
    part = ET.SubElement(grid, "Piece", NumberOfPoints=str(len(mesh.points)),
                        NumberOfCells=str(len(mesh.cells)))
    vector = "mode_shape" if mesh.relative else "displacement_m"
    point_data=ET.SubElement(part,"PointData",Vectors=vector)
    _array(point_data,vector,mesh.vectors)
    for key,rows in mesh.point_extra.items():
        _array(point_data,key,rows)
    data = ET.SubElement(part, "CellData", Scalars=mesh.quantity)
    _array(data, mesh.quantity, mesh.values)
    for key, rows in mesh.extra.items():
        _array(data, key, rows)
    _array(ET.SubElement(part, "Points"), "coordinates_m", mesh.points)
    cells = ET.SubElement(part, "Cells")
    _array(cells, "connectivity", [n for c in mesh.cells for n in c], "Int32")
    _array(cells, "offsets", [(i+1)*len(c) for i, c in enumerate(mesh.cells)], "Int32")
    _array(cells, "types", [mesh.vtk_type]*len(mesh.cells), "UInt8")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _facets(mesh):
    if mesh.vtk_type==29:
        from ._analysis_brick_view import facets
        return facets(mesh)
    if mesh.vtk_type != 10:
        return list(enumerate(mesh.cells))
    faces = {}
    for index, cell in enumerate(mesh.cells):
        for k in range(4):
            triangle = tuple(sorted(cell[:k] + cell[k+1:]))
            if triangle in faces:
                del faces[triangle]
            else:
                faces[triangle] = (index, cell[k])
    visible = []
    for triangle, (index, opposite) in faces.items():
        a, b, c = [mesh.points[i] for i in triangle]
        u, v = [[x-y for x, y in zip(point, a)] for point in (b, c)]
        normal = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        inward = sum(x*(b-a0) for x, b, a0 in zip(normal, mesh.points[opposite], a))
        if inward*sum(normal) < 0:
            visible.append((index, triangle))
    return sorted(visible, key=lambda row: sum(sum(mesh.points[i]) for i in row[1]))


def _display_text(value, limit):
    value = json.dumps(str(value), ensure_ascii=True)[1:-1]
    return value if len(value) <= limit else value[:limit-3] + "..."


def _interpolate(start, end, fraction):
    channels = []
    for n in (1, 3, 5):
        a, b = int(start[n:n+2], 16), int(end[n:n+2], 16)
        channels.append(round(a + fraction*(b-a)))
    return "#" + "".join(f"{x:02x}" for x in channels)


def _project(points, iso):
    if not iso:
        return [(x, -y) for x, y, z in points]
    if iso == "alternate":
        points = [(-y, x, z) for x, y, z in points]
    return [((x-y)/math.sqrt(2), (x+y-2*z)/math.sqrt(6)) for x, y, z in points]


def _fit(points, centre):
    low, high = zip(*[(min(axis), max(axis)) for axis in zip(*points)])
    spread = max(high[0]-low[0], high[1]-low[1])
    if spread <= 0.:
        raise AnalysisError("No visible extent in this projection")
    scale = 236/spread
    return [(centre + scale*(x-(high[0]+low[0])/2),
             186 + scale*(y-(high[1]+low[1])/2)) for x, y in points]


class _Sheet:
    """One page in drawing millimetres. Optional PDF uses identical path coordinates."""

    def __init__(self, report, title, canvas):
        from .drawings import PAGE, MM

        self.canvas = canvas
        self.width, self.height = PAGE
        self.root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=f"{self.width}mm",
                               height=f"{self.height}mm", viewBox=f"0 0 {self.width} {self.height}",
                               role="img", **{"data-input-sha256": report["input_sha256"]})
        ET.SubElement(self.root, "title").text = title
        if canvas:
            canvas.scale(MM, MM)

    def line(self, points, colour, weight, *, fill="none", dashed=False, close=True, **extra):
        from .drawings import HexColor

        tag = "polygon" if close and len(points) > 2 else "polyline"
        attrs = {"points": " ".join(f"{x:.6f},{y:.6f}" for x, y in points),
                 "stroke": colour, "stroke-width": str(weight), "fill": fill,
                 "stroke-linecap": "round", "stroke-linejoin": "round"}
        if dashed:
            attrs["stroke-dasharray"] = "4 2"
        ET.SubElement(self.root, tag, {**attrs, **extra})
        c = self.canvas
        if c:
            c.setLineWidth(weight)
            c.setStrokeColor(HexColor(colour))
            c.setDash([4, 2] if dashed else [])
            c.setLineJoin(1)
            c.setLineCap(1)
            if fill != "none":
                c.setFillColor(HexColor(fill))
            shape = c.beginPath()
            for i, (x, y) in enumerate(points):
                (shape.lineTo if i else shape.moveTo)(x, self.height-y)
            if close and len(points) > 2:
                shape.close()
            c.drawPath(shape, stroke=1, fill=int(fill != "none"))

    def text(self, x, y, value, size=4.5, *, anchor="start", colour=None, bold=False):
        from .drawings import INK, HexColor

        colour = colour or INK
        attrs = {"x": str(x), "y": str(y), "font-size": str(size), "text-anchor": anchor,
                 "font-family": "Inter,Arial,sans-serif", "fill": colour,
                 "font-weight": "bold" if bold else "normal"}
        ET.SubElement(self.root, "text", attrs).text = value
        c = self.canvas
        if c:
            c.setFont(TITLE if bold else BODY, size)
            c.setFillColor(HexColor(colour))
            draw = {"start": c.drawString, "middle": c.drawCentredString, "end": c.drawRightString}
            plain = value.encode("ascii", "replace").decode()
            draw[anchor](x, self.height-y, plain)

    def ramp(self, x, y, width, height, varying):
        from .drawings import FILL, INK, HexColor

        gradient = ET.SubElement(ET.SubElement(self.root, "defs"), "linearGradient", id="scale")
        ET.SubElement(gradient, "stop", offset="0", **{"stop-color": FILL})
        ET.SubElement(gradient, "stop", offset="1", **{"stop-color": INK})
        ET.SubElement(self.root, "rect", x=str(x), y=str(y), width=str(width), height=str(height),
                      fill="url(#scale)" if varying else _interpolate(FILL, INK, .5))
        if self.canvas:
            c = self.canvas
            for i in range(128):
                colour = _interpolate(FILL, INK, i/127 if varying else .5)
                c.setFillColor(HexColor(colour))
                c.rect(x+i*width/128, self.height-y-height, width/128+.01, height, fill=1, stroke=0)

    def circle(self, x, y, radius, colour, weight, fill, **extra):
        from .drawings import HexColor

        ET.SubElement(self.root, "circle", cx=str(x), cy=str(y), r=str(radius), stroke=colour,
                      fill=fill, **{"stroke-width": str(weight), **extra})
        if self.canvas:
            c = self.canvas
            c.setLineWidth(weight)
            c.setStrokeColor(HexColor(colour))
            c.setFillColor(HexColor(fill))
            c.setDash([])
            c.circle(x, self.height-y, radius, fill=1, stroke=1)

    def finish(self):
        if self.canvas:
            self.canvas.showPage()
        return ET.tostring(self.root, encoding="utf-8", xml_declaration=True)


def as_svg(mesh, report, canvas=None):
    """One A2 engineering review sheet with a field and an amplified displacement."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["operation"]=="warehouse_soil_frame" and mesh.vtk_type in (28,29):
        from ._analysis_soil_view import group_sheet,_joint
        if mesh.selection=="contact":
            return group_sheet(report,canvas)
        key=mesh.selection.partition("/")[2]
        data=report["result"]
        sub=_joint(data,key)
        sub["cells"]=data["basis"]["pads"][key]["cells"]
        report=dict(report,result=sub)
    if mesh.vtk_type==28:
        from ._analysis_soil_view import soil_sheet
        return soil_sheet(report,canvas)
    sheet = _Sheet(report, mesh.label + " and deformed shape. Review only.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(297, 39), (297, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Structural study", 8, bold=True)
    operation = report["operation"].replace("_", " ").title()
    text(576, 27, _display_text(operation + ("   /   " + mesh.selection if mesh.selection else ""), 56),
         6, anchor="end")
    text(18, 54, mesh.label + f" ({mesh.unit})", 5.6, bold=True)
    text(305, 54, "Mode shape" if mesh.relative else "Deformed shape", 5.6, bold=True)
    text(288, 54, "Isometric" if mesh.vtk_type == 10 or mesh.spatial else "X right   /   Y up",
         4, anchor="end", colour=DIM)
    text(576, 54, "Isometric" if mesh.vtk_type != 3 or mesh.spatial else "X right   /   Y up",
         4, anchor="end", colour=DIM)
    facets = _facets(mesh)
    lines = mesh.vtk_type == 3
    low, high = min(mesh.values), max(mesh.values)
    varying = high-low > 1e-10*max(1., abs(low), abs(high))
    peak = max(math.hypot(*v) for v in mesh.vectors)
    span = max(max(axis)-min(axis) for axis in zip(*mesh.points))
    scale = span*.1/peak if peak > 1e-13*span and not mesh.actual_shape else 1.
    deflected = [tuple(p+scale*d for p, d in zip(pt, vector))
                 for pt, vector in zip(mesh.points, mesh.vectors)]
    camera = mesh.spatial
    if mesh.spatial and max(max(a)-min(a) for a in zip(*_project(mesh.points, True))) < 1e-6*span:
        camera = "alternate"
    left = _fit(_project(mesh.points, camera or mesh.vtk_type == 10), 153.5)
    right = _fit(_project(mesh.points + deflected, camera or not lines), 440.5)
    fine_plate = report["operation"]=="flexible_plate" and len(mesh.cells)>1280
    for i, vertices in facets:
        t = (mesh.values[i]-low)/(high-low) if varying else .5
        shade = _interpolate(FILL, INK, t)
        attrs = {"data-cell-index": str(i), "data-value": str(mesh.values[i])}
        line([left[k] for k in vertices], shade if lines or fine_plate else DIM,
             LINE["cut"]*4 if lines else LINE["grid"], fill="none" if lines else shade, **attrs)
    if fine_plate:
        # Use full resolution along each displayed section and retain the
        # original perimeter. Drawing every element edge obscures the field.
        nx,ny=report["result"]["cells"]
        curves=[]
        for n,m,step,span in ((nx,ny,1,nx+1),(ny,nx,nx+1,1)):
            for i in sorted(set(range(0,n,math.ceil(n/20)))|{n}):
                curve=[i*step+j*span for j in range(m+1)]
                curves.append(curve)
                if i in (0,n):
                    line([left[k] for k in curve],INK,LINE["edge"],close=False)
                    line([right[k] for k in curve],DIM,LINE["edge"],dashed=True,close=False)
        for curve in curves:
            line([right[k+len(mesh.points)] for k in curve],INK,LINE["edge"],close=False)
    else:
        for i, vertices in facets:
            line([right[k+len(mesh.points)] for k in vertices], INK,
                 LINE["cut"]*2 if lines else LINE["edge"], fill="none" if lines else FILL)
        if mesh.vtk_type==29:
            from ._analysis_brick_view import outline
            for vertices in outline(mesh):
                line([right[k] for k in vertices],DIM,LINE["edge"],dashed=True)
        else:
            for i, vertices in facets:
                line([right[k] for k in vertices], DIM, LINE["edge"], dashed=True)
    if mesh.vtk_type==29:
        text(18,63,"Exterior faces show values for the complete adjoining brick.",4.,colour=DIM)
        data=report["result"]
        nx,ny,nz=data["cells"]
        text(305,63,f"{nx} x {ny} x {nz}   /   27 nodes per brick   /   Quadratic displacement",4.,colour=DIM)
    if report["operation"]=="flexible_plate":
        basis=report["result"]["basis"]
        app=basis["application"]
        factor=app["action_factor"]
        text(18,63,f"Load factor  {factor:.5g}    /    Gross plate bending    /    Holes excluded from contact",4.,colour=DIM)
        caption=("Selected grid lines. Dashed perimeter before displacement." if fine_plate else
                 "The plate mesh represents the full rectangle. Review the enlarged movement.")
        text(305,63,caption,4.,colour=DIM)
        width,height=basis["plate"]["size_m"]
        f=(left[-1][0]-left[0][0])/width
        def loc(x,y,z=None):
            return left[0][0]+f*(x+width/2),left[0][1]-f*(y+height/2)
        def boundary(box,dash):
            x,y,X,Y=box
            line([loc(x,y),loc(X,y),loc(X,Y),loc(x,Y)],INK,LINE["edge"],dashed=dash)
        boundary(basis["contact"]["bounds_xy_m"],True)
        if app["kind"]=="normal_patch":
            boundary(app["bounds_xy_m"],False)
        elif app["kind"]=="column_faces":
            for uid,face in sorted(basis["column_faces"].items()):
                line([loc(*xy) for xy in face["corners_xy_m"]],INK,LINE["cut"],**{"data-column":uid})
        else:
            for uid,weld in sorted(basis["lines"].items()):
                line([loc(*p["xyz_m"]) for p in weld["ends"]],INK,LINE["cut"],close=False,**{"data-weld":uid})
        for uid,bolt in sorted(basis["bolts"].items()):
            cx,cy=loc(*bolt["xy_m"])
            for name,diameter in (("bearing",app["bearing_diameter_m"]),("bore",bolt["hole_diameter_m"])):
                r=f*diameter/2.
                outline=[(cx+r*math.cos(i*math.pi/24),cy+r*math.sin(i*math.pi/24)) for i in range(48)]
                fill=PAPER if name=="bore" and mesh.selection in ("contact","fraction") else "none"
                line(outline,INK,LINE["edge"],fill=fill,**{"data-"+name:uid})
    if report["operation"]=="spatial_bracing":
        data=report["result"]
        counts=data["checks"]["state_counts"]
        text(18,63,"    /    ".join(f"{counts[k]} {k}" for k in
             ("bilateral","tension","compression","slack","neutral")),4.,colour=DIM)
        text(305,63,"Link ends    /    Open circles at the original positions. Solid dots after movement.",4.,colour=DIM)
        names={}
        for index,(uid,station) in enumerate(mesh.names):
            m=data["members"][uid]
            if "brace" in m and station in (0,len(m["stations"])-1):
                names[m["start"] if station==0 else m["end"]]=index
        for uid,index in sorted(names.items()):
            sheet.circle(*right[index],LINE["cut"]*3,DIM,LINE["edge"],PAPER,
                         **{"data-link-end":uid})
        for uid,index in sorted(names.items()):
            sheet.circle(*right[index+len(mesh.points)],LINE["cut"]*2,INK,LINE["edge"],INK,
                         **{"data-moved-end":uid})
    sheet.ramp(28, 320, 251, 6, varying)
    text(28, 337, f"Min  {low:.6g}")
    text(279, 337, f"Max  {high:.6g}", anchor="end")
    text(305, 325, "Dashed lines show the original geometry.")
    if mesh.relative:
        text(305, 337, "Relative mode amplitude only. The shape has no physical displacement scale.")
    else:
        text(305, 337, f"Largest sampled translation  {peak*1000:.6g} mm     /     Display factor  {scale:.6g}")
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    axes="Warehouse axes" if mesh.metadata.get("coordinate_system")=="warehouse" else "Local axes"
    text(576, 377, f"{len(mesh.cells)} display cells    /    {axes}", 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    FEA-01", 4.5, anchor="end")
    return sheet.finish()


def pressure_map(request, report, case_name, canvas=None):
    """Unfolded member fractions and the associated applied actions on each frame."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale pressure map")
    data = report["result"]
    if case_name not in data["actions"]:
        raise AnalysisError("Select an original case such as case/W")
    case = request["input"]["cases"][case_name]
    coupled = report["operation"] == "warehouse_space"
    length = (request["input"]["model"]["params"] if coupled else request["input"]["portal"])["length"]
    frames = data["frames"]
    action = data["actions"][case_name]
    if "member_weight" in action:
        from ._analysis_weight_views import weight_sheet
        return weight_sheet(request,report,case_name,canvas)
    zones = action["zones"]
    faces = data["basis"]["faces"]
    labels = {
        "south_wall": ("South wall", "base to eave"),
        "south_roof": ("South roof", "eave to ridge"),
        "north_roof": ("North roof", "ridge to eave"),
        "north_wall": ("North wall", "eave to base"),
    }
    directions = {
        "outward_normal": "Positive outwards, negative inwards. Signed net pressure per surface area.",
        "downward_plan": "Positive downwards per horizontal plan area.",
        "downward_surface": "Positive downwards per actual sloping area.",
    }
    visible = [face for face in labels if any(z["face"] == face for z in zones.values())]
    values = [zone["pressure_Pa"] for zone in zones.values()]
    low, high = min(values), max(values)
    sheet = _Sheet(report, "Unfolded surface pressure and frame actions. Review only.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(374, 39), (374, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Surface pressure", 8, bold=True)
    text(576, 27, "Case   " + _display_text(case_name, 32) + "   /   " + case["category"],
         6, anchor="end")
    text(18, 54, "Unfolded pressure zones   /   Pa", 5.6, bold=True)
    text(366, 54, f"East to west   /   {length:g} m", anchor="end", colour=DIM)
    text(18, 65, directions[case["direction"]])
    text(382, 54, "Applied frame actions", 5.6, bold=True)
    text(382, 65, "One case before combination factors. Forces in kN.")
    X, Y, W, H = 72, 86, 291, 210
    height = H/len(visible)
    positions = {uid: X+row["distance_from_east_m"]*W/length for uid, row in frames.items()}
    prepared = []
    for i, face in enumerate(visible):
        top = Y + i*height
        mid = top + height/2
        text(18, mid-7, labels[face][0], bold=True)
        text(18, mid+1, labels[face][1], 3.8, colour=DIM)
        text(18, mid+10, f"{faces[face]['length_m']:.5g} m", 4, colour=DIM)
        for key, row in sorted(zones.items()):
            if row["face"] != face:
                continue
            a, b = [X+W*row[d]/length for d in ("east", "west")]
            u, v = [top+height*row[d] for d in ("start", "end")]
            value = row["pressure_Pa"]
            colour = (value-low)/(high-low) if high != low else .5
            shade = _interpolate(FILL, INK, colour)
            attrs = {"data-zone": json.dumps(key, ensure_ascii=True)[1:-1],
                     "data-face": face, "data-pressure-pa": str(value)}
            line([(a, u), (b, u), (b, v), (a, v)], PAPER, LINE["dimension"], fill=shade, **attrs)
            label = f"{value:+.5g}"
            if b-a >= 3.3*len(label) and v-u >= 7:
                prepared.append(((a+b)/2, (u+v)/2, label, PAPER if colour > .48 else INK))
    interval = math.ceil((len(frames)-1)/12)
    for i, (key, station) in enumerate(positions.items()):
        if (i % interval == 0 and len(frames)-1-i >= interval) or i == len(frames)-1:
            text(station, Y-4, key, 3.7, anchor="middle", colour=DIM)
        line([(station, Y), (station, Y+H)], DIM, LINE["grid"], dashed=True)
    for x, y, label, fill in prepared:
        text(x, y+1.7, label, 4.8, anchor="middle", colour=fill, bold=True)
    text(18, 309, "Member fractions run from top to bottom. Dashed lines show frame axes.")
    sheet.ramp(72, 318, 291, 5.5, low != high)
    text(72, 335, f"Min   {low:.6g} Pa")
    text(363, 335, f"Max   {high:.6g} Pa", anchor="end")
    headers = [(382, "Frame"), (457, "West (m)"), (513, "North"), (572, "Up")]
    for x, label in headers:
        text(x, 82, label, 4.5, bold=True, anchor="start" if x == 382 else "end")
    line([(382, 86), (574, 86)], DIM, LINE["edge"])

    def row(y, name, d, fx, fy, bold=False):
        text(382, y, name, bold=bold)
        if d is not None:
            text(457, y, f"{d:.5g}", anchor="end")
        for x, f in ((513, fx), (572, fy)):
            text(x, y, f"{f/1000:+.6g}", anchor="end", bold=bold)

    for i, (uid, frame) in enumerate(frames.items()):
        if len(frames) > 13 and i == 6:
            text(382, 97+12*i, f"{len(frames)-12} intermediate rows in the JSON record.", 4, colour=DIM)
        if len(frames) > 13 and 6 <= i < len(frames)-6:
            continue
        y = 97+12*(i if i < 6 or len(frames) <= 13 else i-len(frames)+13)
        components = []
        for tag, entry in frame["transfers"][case_name].items():
            zone = zones[tag]
            distance = faces[zone["face"]]["length_m"]*(zone["end"]-zone["start"])
            components.append([f*distance for f in entry["global_N_m"]])
        row(y, uid, frame["distance_from_east_m"], *[math.fsum(k) for k in zip(*components)])
    applied = action["applied"]
    line([(382, 252), (574, 252)], DIM, LINE["edge"])
    row(262, "Total", None, applied["transverse_N"], applied["vertical_N"], True)
    text(382, 279, "Load transfer", bold=True)
    text(382, 290, "Simple spans between transverse frames.")
    text(382, 301, "End actions are separate from this map." if coupled else "No end-wall or longitudinal actions.")
    text(382, 312, "Check the site and pressure source separately.")
    text(382, 330, "Source   " + _display_text(case["source"], 38), 4, colour=DIM)
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, f"{len(zones)} zones    /    {len(frames)} frames", 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    LOAD-01", anchor="end")
    return sheet.finish()


def end_pressure_map(request, report, case_name, canvas=None):
    """Display the two end panel layouts, net pressures and transferred joint forces."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale end pressure map")
    data = report["result"]
    if case_name not in data["actions"] or not data["actions"][case_name]["end_actions"]:
        raise AnalysisError("Choose a wind case with end loads, such as end/W")
    actions = data["actions"][case_name]["end_actions"]
    basis, forces = data["basis"], data["case_loads"][case_name]["nodal"]
    panels = basis["end_panels"]
    model = basis["frame_model"]["nodes"]
    width, height = model["right_base"][0], model["ridge"][1]
    scale = min(248/width, 112/height)
    values = [item["pressure_Pa"] for item in actions.values()]
    low, high = min(values), max(values)
    sheet = _Sheet(report, "End wall pressure transfer. Review only.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(297, 39), (297, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   End wall loads", 8, bold=True)
    text(576, 27, "Case   " + _display_text(case_name, 38), 6, anchor="end")
    for col, (face, sign) in enumerate((("East", 1), ("West", -1))):
        x = 18+col*287
        frame = "F000" if col == 0 else f"F{len(data['frames'])-1:03}"
        text(x, 54, face+" end   /   "+frame, 5.6, bold=True)
        text(x+270, 54, "South at left   /   Z up", 4, anchor="end", colour=DIM)
        text(x, 65, f"Positive pressure acts outwards along {'+X' if sign > 0 else '-X'}.")
        left, base = x+135-width*scale/2, 132+height*scale/2
        text(x, 205, "Panel", bold=True)
        for dx, heading in ((145, "Area (m2)"), (202, "Net (Pa)"), (270, "Fx (kN)")):
            text(x+dx, 205, heading, anchor="end", bold=True)
        line([(x, 209), (x+270, 209)], DIM, LINE["edge"])
        source, target = 0., 0.
        count = 0
        for uid, panel in sorted(panels.items()):
            if panel["frame"] != frame:
                continue
            pressure = actions[uid]["pressure_Pa"]
            force = actions[uid]["applied_fx_N"]/1000
            source += force
            t = (pressure-low)/(high-low) if low != high else .5
            fill = _interpolate(FILL, INK, t)
            points = [(left+y*scale, base-z*scale) for y, z in panel["profile_yz_m"]]
            line(points, DIM, LINE["edge"], fill=fill,
                 **{"data-panel": uid, "data-pressure-pa": str(pressure), "data-force-kn": str(force)})
            y = 219+10*count
            text(x, y, uid)
            for dx, value in ((145, panel["area_m2"]), (202, pressure), (270, force)):
                text(x+dx, y, f"{value:.7g}", anchor="end")
            count += 1
        text(x, 269, "Joint forces along +X   /   kN", bold=True)
        line([(x, 273), (x+270, 273)], DIM, LINE["edge"])
        for j, key in enumerate(("left_base", "left_eave", "ridge", "right_eave", "right_base")):
            uid = frame+"/"+key
            force = forces.get(uid, [0.])[0]/1000
            target += force
            text(x, 283+10*j, uid)
            text(x+270, 283+10*j, f"{force:+.7g}", anchor="end")
        line([(x, 328), (x+270, 328)], DIM, LINE["edge"])
        text(x, 339, f"Panels   {source:+.7g} kN", bold=True)
        text(x+270, 339, f"Joints   {target:+.7g} kN", anchor="end", bold=True)
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Bilinear rectangle and linear gable shares", 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    LOAD-02", anchor="end")
    return sheet.finish()


def appendix(request, report):
    """Return the applicable vector review sheets for the PDF calculation record."""
    from io import BytesIO
    from .drawings import PAGE, MM, Canvas

    operation = report["operation"]
    data = report["result"]
    selections, cases, knees = [], [], []
    if operation in ("frame", "space_frame", "profile_frame", "spatial_thermal", "spatial_bracing", "spatial_weld_group", "surface", "solid", "solid_box") or (
        operation == "warehouse" and data["status"] == "calculated"
    ):
        selections.append(None)
        if operation=="spatial_thermal":
            selections.extend(("temperature","total_strain"))
        if operation=="spatial_bracing":
            selections.extend(("link_force","change","unused"))
        if (operation in ("space_frame","profile_frame","spatial_thermal","spatial_bracing") and "shear_strain_energy_J" in data
                and all(m["kind"] == "truss" or "shear" in m for m in data["members"].values())):
            selections.append("shear")
    elif operation=="warehouse_soil_refinement":
        selections=[None]
    elif operation=="warehouse_soil_frame":
        selections=["frame","contact","contact/"+data["peaks"]["minimum_contact_fraction"]["support"]]
    elif operation in ("foundation_contact","warehouse_pad_contact"):
        selections=["contact","stress","movement"]
    elif operation in ("quadratic_solid","warehouse_pad_solid"):
        selections=["stress","tension","movement"]
    elif operation=="flexible_plate":
        selections=["contact","bending","movement"]
    elif operation == "member_actions":
        selections = sorted(data["members"])
    elif operation == "member_weight":
        selections = sorted(data["changes"])
    elif operation in ("panel_refinement","folded_refinement","warehouse_roof_refinement"):
        selections = ["normal_1_Pa"]
    elif operation == "spatial_mode_refinement":
        selections = sorted(data["mass_targets"])
    elif operation == "spatial_buckling":
        selections = [name+"/1" for name,row in data["results"].items() if row["modes"]]
    elif operation == "spatial_spectrum":
        for axis,row in data["directions"].items():
            peak=max(row["modes"],key=lambda m:abs(m["base_along_input_N"]))
            selections.append(axis+"/"+str(peak["rank"]))
    elif operation in ("shell_frame","warehouse_roof"):
        selections = ["frame", "normal_1_Pa", "normal_2_Pa", "shear_12_Pa"]
    elif operation in ("laminated_panel","folded_shell"):
        selections = ["normal_1_Pa", "normal_2_Pa", "shear_12_Pa"]
    elif operation == "spatial_cases":
        selections = sorted(data["combinations"])
    elif operation == "warehouse_space":
        cases = sorted(data["actions"])
        selections = sorted(data["combinations"])
    elif operation in ("warehouse_footings","warehouse_soil_cases"):
        selections = sorted(data["combinations"].keys()-set(data["blocked"]))
    elif operation == "portal_knee_welds":
        for peak in data["peaks"].values():
            selector = peak["joint"]+"/"+peak["case"]
            if selector not in selections:
                selections.append(selector)
    elif operation == "member_deflection":
        for peak in data["peaks"].values():
            selector = peak["check"]+"/"+peak["response"]
            if selector not in selections:
                selections.append(selector)
    elif operation == "portal_pressures":
        cases = sorted(data["actions"])
        for metric in ("ridge_vertical_m", "eave_transverse_m"):
            extreme = max(data["extremes"][metric].values(), key=lambda rec: abs(rec["value"]))
            choice = extreme["frame"] + "/" + extreme["combination"]
            if choice not in selections:
                selections.append(choice)
    elif operation == "portal_knees":
        templates = {}
        for uid, info in sorted(data["joints"].items()):
            templates.setdefault(info["detail_sha256"], uid)
        knees = list(templates.values())
    elif operation == "combinations":
        selections = sorted(data["combinations"])
    elif operation in ("roof_truss", "braced_bays"):
        selections = sorted(data["cases"])
    elif operation == "seismic_history":
        selections.append(data["peaks"]["relative_displacement_m"]["sample"])
    elif operation == "spatial_history":
        selections.append(data["channels"]["base/force"]["peak"]["sample"])
    elif operation == "seismic_spectrum":
        selections.append(max(data["modes"], key=lambda m: m["effective_mass_kg"])["rank"])
    elif operation in ("modal", "buckling", "spatial_modal") and data["modes"]:
        selections.append(1)
    elif operation in ("nonlinear_truss", "transient", "nonlinear_frame", "spatial_corotational"):
        selections.append(len(data["samples" if operation == "transient" else "steps"]))
    layers = sorted(data["schedule"]) if operation in (
        "straight_reinforcement", "bent_reinforcement", "reinforcement_cage") else []
    contacts = [None] if operation == "end_plate" else []
    if operation == "portal_knee_actions":
        for name in ("tension_N","shear_N","max_pressure_Pa","interaction_ratio"):
            peak = data["peaks"].get(name)
            if peak is not None:
                selector = peak["joint"]+"/"+peak["case"]
                if selector not in contacts:
                    contacts.append(selector)
    plate_group=operation=="warehouse_base_flexure" and data["status"]=="calculated"
    bases=operation=="warehouse_base_plates" and data["status"]=="calculated"
    pad_sections=operation=="warehouse_footing_sections" and data["status"]=="calculated"
    no_tension=(operation=="cracked_section" or
                operation=="warehouse_cracked_sections" and data["status"]=="calculated")
    if (not selections and not cases and not knees and not layers and not contacts and not pad_sections and not no_tension and not bases and not plate_group and
            operation not in ("moment_curvature", "member_capacity", "record_spectrum", "spatial_record_spectrum",
                              "portal_sizing", "warehouse_sizing", "warehouse_joint_assembly",
                              "warehouse_link_clearance")):
        return None
    stream = BytesIO()
    canvas = Canvas(stream, pagesize=tuple(v*MM for v in PAGE), invariant=1)
    canvas.setTitle("Vouch | Review diagrams")
    if no_tension:
        from ._analysis_cracked_view import section_comparison
        section_comparison(request,report,canvas=canvas)
    if plate_group:
        from ._analysis_base_view import flexure_pages,flexure_sheet
        for choice in flexure_pages(data):
            flexure_sheet(request,report,choice,canvas)
    if bases:
        from ._analysis_base_view import base_sheet
        base_choices=set()
        for field in ("tension_N","shear_N","max_pressure_Pa"):
            peak=data["peaks"][field]
            choice=peak["combination"]+"/"+peak["support"]
            if choice not in base_choices:
                base_sheet(request,report,choice,canvas)
                base_choices.add(choice)
    if pad_sections:
        from ._analysis_footing_view import pad_section_sheet
        selected=set()
        for name in ("flexure_Nm","vertical_shear_N","bar_tension_Pa"):
            peak=data["peaks"][name]
            choice=peak["case"]+"/"+peak["support"]
            if choice not in selected:
                pad_section_sheet(request,report,choice,canvas)
                selected.add(choice)
    if operation == "profile_frame":
        tubes = [uid for uid,info in data["basis"]["profiles"].items() if "annulus" in info]
        if tubes:
            selected = max(tubes,key=lambda uid:abs(data["normal_extrema"][uid]["absolute_peak"]["normal_Pa"]))
            circular_sheet(request,report,selected,canvas)
    if operation=="warehouse_space" and "physical" in data["basis"]:
        from ._analysis_profile_views import profile_pages,profile_sheet
        for index in range(len(profile_pages(data["basis"]["physical"]))):
            profile_sheet(request,report,index+1,canvas)
    if operation=="warehouse_roof":
        from ._analysis_warehouse_roof import roof_sheet
        roof_sheet(request,report,canvas)
    if operation in ("panel_refinement","folded_refinement","warehouse_roof_refinement"):
        panel_refinement_sheet(request, report, canvas)
    if operation in ("portal_sizing","warehouse_sizing"):
        for page in range(1, len(_sizing_pages(data))+1):
            sizing_sheet(request, report, page, canvas)
    if operation=="warehouse_joint_assembly":
        from ._analysis_joint_view import joint_sheet
        joint_sheet(request,report,canvas=canvas)
    if operation=="warehouse_link_clearance":
        from ._analysis_joint_view import link_pages,link_sheet
        for page in range(1,len(link_pages(data))+1):
            link_sheet(request,report,page,canvas)
    if operation == "record_spectrum":
        spectrum_sheet(request, report, canvas)
    if operation == "spatial_record_spectrum":
        for axis in sorted(data["directions"]):
            spectrum_sheet(request,report,canvas,axis)
    if operation in ("seismic_history","spatial_history"):
        motion_sheet(request, report, canvas)
    if operation == "moment_curvature":
        curvature_sheet(request, report, canvas)
    if operation == "member_capacity":
        for page in range(1, len(_capacity_pages(data))+1):
            capacity_sheet(request, report, page, canvas)
    for key in contacts:
        end_plate_sheet(request, report, key, canvas)
    for key in cases:
        pressure_map(request, report, key, canvas)
        if operation == "warehouse_space" and data["actions"][key]["end_actions"]:
            end_pressure_map(request, report, key, canvas)
    for uid in knees:
        knee_sheet(request, report, uid, canvas)
    for layer in layers:
        if operation == "straight_reinforcement":
            rebar_sheet(request, report, layer, canvas)
        else:
            from ._analysis_bar_views import bar_sheet
            bar_sheet(request, report, layer, canvas)
    for selection in selections:
        if operation == "spatial_spectrum":
            spatial_spectrum_sheet(request,report,selection.rsplit("/",1)[0],canvas)
        if operation == "spatial_mode_refinement":
            mode_refinement_sheet(request,report,selection,canvas)
            continue
        if operation == "member_actions":
            from ._analysis_action_views import action_sheet
            action_sheet(request,report,selection,canvas)
            continue
        if operation == "member_weight":
            from ._analysis_weight_views import weight_sheet
            weight_sheet(request,report,selection,canvas)
            continue
        if operation == "member_deflection":
            from ._analysis_beam_views import deflection_sheet
            deflection_sheet(request,report,selection,canvas)
            continue
        if operation=="warehouse_soil_refinement":
            from ._analysis_soil_view import refinement_sheet
            refinement_sheet(report,canvas)
            continue
        if operation == "warehouse_footings":
            footing_sheet(request, report, selection, canvas)
        if operation == "portal_knee_welds":
            weld_sheet(request, report, selection, canvas)
        as_svg(study_mesh(request, report, selection), report, canvas)
    canvas.save()
    return stream.getvalue()


def knee_sheet(request, report, uid, canvas=None):
    """End-plate face and projected section of one explicitly selected knee."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale knee detail")
    data = report["result"]
    if not isinstance(uid, str) or uid not in data["joints"]:
        raise AnalysisError("Choose a knee ID such as F000-south-knee")
    joint = data["joints"][uid]
    spec = data["templates"][joint["detail_sha256"]]
    bolt, pattern = spec["bolt"], spec["pattern"]
    plate, stiffeners = spec["plate"], spec["stiffeners"]
    width, height, t = [plate[k] for k in ("width_m", "height_m", "thickness_m")]
    grip = spec["column_grip_m"]
    d, hole, length = bolt["diameter_m"], bolt["hole_m"], bolt["length_m"]
    sheet = _Sheet(report, "Knee end plate and shaft layout. Independent review required.", canvas)
    line, text = sheet.line, sheet.text

    def rect(a, b, w, h, fill=FILL, dashed=False):
        line([(a, b), (a+w, b), (a+w, b+h), (a, b+h)], DIM if dashed else INK,
             LINE["dimension" if dashed else "edge"], fill=fill, dashed=dashed)

    def mm(v):
        return f"{1000*v:.6g}"

    rect(10, 10, 574, 400, PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(397, 39), (397, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Portal knee", 8, bold=True)
    text(576, 27, uid + ("   /   Locked" if joint["locked"] else "   /   Group detail"), 6, anchor="end")
    text(18, 55, "End plate   /   Local XY", 5.6, bold=True)
    text(238, 55, "Side projection   /   ZY", 5.6, bold=True)
    text(406, 55, "One joint   /   mm", 5.6, bold=True)
    text(18, 66, "Local Y points up. Shaded bands show stiffeners behind the plate.", 4, colour=DIM)
    x0, y0 = 128., 198.
    left = -grip-max((row["projection_m"] for row in stiffeners.values()), default=0.)
    right = max(t, length-grip)
    scale = min(175/width, 216/height, 138/(right-left))
    z0 = 309 - (left+right)*scale/2
    x1, y1 = x0-width*scale/2, y0-height*scale/2
    x2, y2 = x1+width*scale, y1+height*scale
    rect(x1, y1, x2-x1, y2-y1, PAPER)
    rect(z0, y1, t*scale, y2-y1)
    rect(z0-grip*scale, y1, grip*scale, y2-y1, PAPER, True)
    for rib in stiffeners.values():
        a, b, depth = [rib[k]*scale for k in ("width_m", "thickness_m", "projection_m")]
        y = y0-rib["centre_height_m"]*scale-b/2
        if "web_gap_m" in rib:
            gap=rib["web_gap_m"]*scale
            rect(x0-a/2, y, (a-gap)/2, b)
            rect(x0+gap/2, y, (a-gap)/2, b)
        else:
            rect(x0-a/2, y, a, b)
        rect(z0-grip*scale-depth, y, depth, b)
    seen = set()
    for tag, (u, v) in joint["hole_centres_xy_m"].items():
        x, y = x0+scale*u, y0-scale*v
        sheet.circle(x, y, hole*scale/2, INK, LINE["edge"], PAPER, **{"data-hole": tag})
        sheet.circle(x, y, d*scale/2, DIM, LINE["grid"], FILL, **{"data-shaft": tag})
        cross = hole*scale*.72
        line([(x-cross, y), (x+cross, y)], DIM, LINE["grid"])
        line([(x, y-cross), (x, y+cross)], DIM, LINE["grid"])
        if v not in seen:
            seen.add(v)
            rect(z0-grip*scale, y-d*scale/2, length*scale, d*scale)
    line([(x1, y1-9), (x2, y1-9)], DIM, LINE["dimension"])
    for x in (x1, x2):
        line([(x, y1-11), (x, y1-2)], DIM, LINE["dimension"])
    text(x0, y1-12, mm(width), anchor="middle")
    line([(x1-8, y1), (x1-8, y2)], DIM, LINE["dimension"])
    for y in (y1, y2):
        line([(x1-10, y), (x1-2, y)], DIM, LINE["dimension"])
    text(x1-12, y0+1.6, mm(height), 4.2, anchor="end")
    text(18, 322, "Hole centres appear as crosses. Shaft heads, washers and nuts are absent from these views.")
    text(18, 335, "Dashed lines indicate the grip allowance. The side projection combines the columns of bolts.")
    rows = [
        ("Host column", joint["column"]), ("Rafter", joint["rafter"]),
        ("Plate W x H x T", " x ".join(map(mm, (width, height, t)))),
        ("Centre height offset", mm(spec["vertical_offset_m"])), ("Column grip", mm(grip)),
        ("Assembly", _display_text(bolt["designation"], 14)), ("Shaft / bore", mm(d)+" / "+mm(hole)),
        ("Under-head length", mm(length)), ("Clear diameter", mm(bolt["clear_diameter_m"])),
        ("Grid columns x rows", f"{pattern['columns']} x {pattern['rows']}"),
        ("Pitch X / Y", mm(pattern["horizontal_m"])+" / "+mm(pattern["vertical_m"])),
        ("Grid offset X / Y", " / ".join(map(mm, pattern["centre_offset_m"]))),
        ("Minimum edge ligament", mm(joint["net_edge_min_m"])),
        ("Bolts / nuts / washers", " / ".join(str(joint["amounts"][k+"_each"])
                                              for k in ("bolts", "nuts", "washers"))),
        ("Stiffeners", str(joint["amounts"]["stiffeners_each"])),
        ("Assembly mass (kg)", f"{joint['amounts']['total_kg']:.5g}"),
    ]
    for i, (name, value) in enumerate(rows):
        y = 75+i*13
        text(406, y, name, 4.2, colour=DIM)
        text(575, y, value, 4.2, anchor="end", bold=True)
        line([(406, y+4), (575, y+4)], DIM, LINE["grid"])
    text(406, 293, "Joint reference   /   Project XYZ in m", 4.6, bold=True)
    text(406, 305, "   /   ".join(f"{v:.7g}" for v in joint["position_m"]))
    text(406, 320, "Check the section, web fit and force path.")
    text(406, 332, "No connection resistance assessment.")
    text(18, 366, "Detail source    " + _display_text(spec["source"], 65))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Detail    " + joint["detail_sha256"][:20], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    CONN-01", anchor="end")
    return sheet.finish()


def rebar_sheet(request, report, layer, canvas=None):
    """Host-plane bar grid for an individual layer. Dashed lines mark affected bars."""
    from .drawings import INK, PAPER, FILL, DIM, LINE
    from ._exchange_geometry import solid

    data = report["result"]
    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale reinforcement study")
    if not isinstance(layer, str) or layer not in data["schedule"]:
        raise AnalysisError("Select one reinforcement layer")
    host = solid(request["input"]["host"])
    details = data["schedule"][layer]
    sheet = _Sheet(report, "Projected reinforcement. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    i, j = ["xyz".index(axis) for axis in data["plane"]]
    w, h = host.size[i], host.size[j]
    scale = min(335/w, 222/h)
    left, top = 194-w*scale/2, 183-h*scale/2
    right, bottom = left+w*scale, top+h*scale
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(380, 39), (380, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Straight bar layout", 8, bold=True)
    text(576, 27, "Layer   " + _display_text(layer, 38), 6, anchor="end")
    text(18, 54, "Host   " + _display_text(host.id, 28), 5.6, bold=True)
    text(370, 54, "Local " + data["plane"].upper() + " plane", anchor="end")
    line([(left, top), (right, top), (right, bottom), (left, bottom)], INK, LINE["edge"])
    for opening in host.voids:
        if opening.centre is not None:
            a, b = opening.centre
            sheet.circle(left+a*scale, bottom-b*scale, opening.size[0]*scale/2, DIM, LINE["edge"], FILL)
        else:
            x, y, u, v = opening.rect
            polygon = [(left+scale*a, bottom-scale*b) for a, b in ((x,y), (u,y), (u,v), (x,v))]
            line(polygon, DIM, LINE["edge"], fill=FILL)
    affected = set(data["affected_bars"])
    current = 0
    for key, bar in sorted(data["bars"].items()):
        if bar["layer"] != layer:
            continue
        points = [(left+scale*p[i], bottom-scale*p[j]) for p in (bar["start_m"], bar["end_m"])]
        marked = key in affected
        current += int(marked)
        line(points, INK if marked else DIM, LINE["cut"]*1.4 if marked else LINE["edge"],
             dashed=marked, **{"data-bar": json.dumps(key, ensure_ascii=True)[1:-1]})
    text(18, 313, f"Projected axes   /   {w:.8g} x {h:.8g} m     /     Bar widths are diagrammatic.")
    text(18, 326, "Shading indicates through-openings. Dashed bars need a clearance check.")
    text(18, 339, f"Bars with a clearance warning in this layer   {current}", bold=bool(current))
    text(390, 54, "Bar schedule   /   continuous lengths", 5.6, bold=True)
    rows = [
        ("Material", _display_text(details["material"], 18)),
        ("Face", details["face"]), ("Along axis", details["direction"].upper()),
        ("Count", str(details["bar_count"])), ("Diameter (mm)", f"{details['diameter_m']*1000:.6g}"),
        ("Centre spacing (mm)", f"{details['spacing_m']*1000:.6g}"),
        ("Centre level (mm)", f"{details['centre_level_m']*1000:.6g}"),
        ("Least outer cover (mm)", f"{details['minimum_cover_m']*1000:.6g}"),
        ("Bar length (m)", f"{details['cut_length_m']:.8g}"),
        ("Layer total (m)", f"{details['total_m']:.8g}"),
        ("Layer mass (kg)", f"{details['mass_kg']:.8g}"),
    ]
    for index, (title, value) in enumerate(rows):
        y = 75+14*index
        text(390, y, title, colour=DIM)
        text(575, y, value, anchor="end", bold=True)
        line([(390, y+4), (575, y+4)], DIM, LINE["grid"])
    text(390, 240, "Review limits", 5.1, bold=True)
    stock = details["exceeds_stock_length"]
    note = ("No stock length supplied." if stock is None else
            "Bar exceeds stock length." if stock else "Within the supplied stock length.")
    text(390, 254, note, bold=stock is True)
    text(390, 267, "No bend, lap, anchorage or coupling allowance.")
    text(390, 280, "No structural or code resistance check.")
    text(390, 301, f"All layers   /   {data['total_bars']} bars", 5.1, bold=True)
    text(390, 315, f"{sum(data['counts'].values())} clearance warnings")
    text(390, 328, "Source   " + _display_text(details["source"], 36), 4, colour=DIM)
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Host    " + data["host_sha256"][:20], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Diagram only    /    BAR-01", anchor="end")
    return sheet.finish()


def _pair_plot(sheet, offset, x_label, y_label, primary, secondary, keys, *, integer_x=False):
    from .drawings import INK, PAPER, FILL, DIM, LINE

    line, text = sheet.line, sheet.text
    x, y = [0.], [0.]
    for a, b in primary + secondary:
        x.append(a)
        if b is not None:
            y.append(b)
    xmin, xmax, ymin, ymax = min(x), max(x), min(y), max(y)
    if integer_x:
        xmax = max(5,math.ceil(xmax/5)*5)
    left, right = offset+48, offset+259
    top, bottom = 85, 276
    if xmax == xmin:
        xmin, xmax = -1., 1.
    if ymax == ymin:
        ymin, ymax = -1., 1.
    text(left, 74, y_label, 4.8, bold=True)
    text((left+right)/2, 302, x_label, 4.8, anchor="middle", bold=True)
    for i in range(6):
        px = left+(right-left)*i/5
        py = bottom-(bottom-top)*i/5
        line([(px, top), (px, bottom)], FILL, LINE["edge"])
        line([(left, py), (right, py)], FILL, LINE["edge"])
        text(px, bottom+10, f"{xmin+(xmax-xmin)*i/5:.4g}", 4, anchor="middle")
        text(left-5, py+1.5, f"{ymin+(ymax-ymin)*i/5:.4g}", 4, anchor="end")

    def position(a, b):
        return (left+(a-xmin)/(xmax-xmin)*(right-left), bottom-(b-ymin)/(ymax-ymin)*(bottom-top))

    line([position(xmin, 0.), position(xmax, 0.)], DIM, LINE["edge"])
    line([position(0., ymin), position(0., ymax)], DIM, LINE["edge"])
    for index, (series, colour) in enumerate(((primary, INK), (secondary, DIM))):
        prev = None
        radius = 1.25 if len(series) < 50 else .72
        for j, (a, b) in enumerate(series, 1):
            if b is None:
                prev = None
                if index == 0:
                    px, _ = position(a, 0.)
                    for direction in (-1, 1):
                        line([(px-1.4, top-4+1.4*direction), (px+1.4, top-4-1.4*direction)],
                             DIM, LINE["cut"], **{"data-blocked": str(j)})
                continue
            point = position(a, b)
            if prev:
                line([prev, point], colour, LINE["cut"]*1.5, dashed=bool(index))
            sheet.circle(*point, radius, colour, LINE["cut"], PAPER if index else colour,
                         **{"data-curve": keys[index], "data-index": str(j),
                            "data-x": str(a), "data-y": str(b)})
            prev = point
        start = offset+23+index*129
        line([(start, 319), (start+18, 319)], colour, LINE["cut"]*1.5, dashed=bool(index))
        sheet.circle(start+9, 319, 1.25, colour, LINE["cut"], PAPER if index else colour)
        text(start+23, 320.5, keys[index], 4.4)

def curvature_sheet(request, report, canvas=None):
    """Paired moment and imposed-strain plots on the shared A2 review sheet."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale moment-curvature study")
    data = report["result"]
    sheet = _Sheet(report, "Moment response and strain boundary. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(297, 39), (297, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Section response", 8, bold=True)
    dy, dz = data["direction_yz"]
    text(576, 27, f"Curvature direction [y, z]    [{dy:.5g}, {dz:.5g}]", 6, anchor="end")
    text(18, 54, "Moment at constant axial force", 5.6, bold=True)
    text(288, 54, f"N = {data['axial_N']/1000:.5g} kN", 4.4, anchor="end", colour=DIM)
    text(305, 54, "Boundary of supplied strain ranges", 5.6, bold=True)
    text(576, 54, "Tension positive", 4.4, anchor="end", colour=DIM)

    def samples(key):
        return [(r["curvature_per_m"], r[key]/1000 if r["status"] == "calculated" else None)
                for r in data["samples"]]

    def limits(key):
        return [(r[key]["moment_parallel_Nm"]/1000, r[key]["axial_N"]/1000)
                for r in data["strain_boundary"]]

    _pair_plot(sheet, 10, "Curvature (1/m)", "Moment (kNm)", samples("moment_parallel_Nm"),
         samples("moment_perpendicular_Nm"), ("Parallel", "Perpendicular"))
    _pair_plot(sheet, 297, "Parallel moment (kNm)", "Axial force (kN)", limits("lower"), limits("upper"),
         ("Lower centre strain", "Upper centre strain"))
    blocked = len(data["blocked_samples"])
    text(18, 339, f"{len(data['samples'])} samples.  {blocked} unresolved.  Crosses above the chart mark gaps.")
    text(305, 339, "Sampled strain boundaries only. No design capacity or reduction factor.")
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Separate monotone states    /    Perfect bond", 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Section study    /    SEC-01", 4.5, anchor="end")
    return sheet.finish()


def _capacity_pages(data):
    def order(pair):
        name, row = pair
        return row["status"] != "blocked", -row.get("governing", {}).get("ratio", 0.), name

    rows = sorted(data["members"].items(), key=order)
    return [rows[i:i+24] for i in range(0, len(rows), 24)]


def capacity_sheet(request, report, page=None, canvas=None):
    """An A2 register with one peak coincident combination per member."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale member capacity study")
    data = report["result"]
    pages = _capacity_pages(data)
    rows, label = _chosen(pages, 1 if page is None else page, "page")
    sheet = _Sheet(report, "Ratios to supplied member limits. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 70, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Member limit review", 8, bold=True)
    text(576, 27, label+" of "+str(len(pages)), 6, anchor="end")
    c = data["counts"]
    text(18, 51, f"{len(data['members'])} members     /     {len(data['basis']['cases'])} cases", 5, bold=True)
    text(576, 51, "Below   {below_limit}        Near   {at_limit}        Above   {above_limit}        "
         "Blocked   {blocked}".format(**c), 5, anchor="end", bold=True)
    columns = ((18, "Member"), (157, "Domain"), (219, "Case"), (282, "Criterion"),
               (357, "x (m)"), (392, "Ratio"), (435, "Relative to supplied limit"), (548, "Status"))
    for x, title in columns:
        text(x, 65, title, 4.5, bold=True)
    peak = data["governing"]["ratio"] if data["governing"] else 0.
    high = max(1.2, peak)
    labels = dict(below_limit="Below", above_limit="Above", at_limit="Near", blocked="Blocked")
    for index, (name, item) in enumerate(rows):
        y = 78+10.6*index
        line([(18, y+3.4), (576, y+3.4)], FILL, LINE["grid"], **{"data-member-index": str(index+1)})
        text(18, y, _display_text(name, 36), 3.95)
        text(548, y, labels[item["status"]], 4.3, bold=item["status"] != "below_limit")
        if item["status"] == "blocked":
            text(157, y, "Missing member limits", 4.3, colour=DIM)
            continue
        row = item["governing"]
        text(157, y, _display_text(item["domain"], 16), 3.8)
        text(219, y, _display_text(row["case"], 16), 3.8)
        text(282, y, _display_text(row["criterion"], 18), 3.8)
        text(357, y, f"{row['x_m']:.5g}", 4.)
        text(392, y, f"{row['ratio']:.5g}", 4.3, bold=True)
        line([(435, y-1.4), (539, y-1.4)], FILL, LINE["edge"])
        line([(435, y-1.4), (435+104*row["ratio"]/high, y-1.4)], INK, LINE["cut"]*4,
             **{"data-ratio": str(row["ratio"])})
    x = 435+104/high
    line([(x, 71), (x, 70+len(rows)*10.6)], DIM, LINE["cut"], dashed=True)
    text(18, 335, "The dashed mark shows 1.0. Distance x follows the original member from its start node.")
    text(18, 345, "Each row shows the largest coincident ratio. Consult the JSON for all cases, action signs and complete identifiers.")
    text(18, 366, "Source    " + _display_text(report["source"], 70))
    text(576, 366, "Revision    " + _display_text(report["revision"], 28), anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Source study    " + data["basis"]["operation"], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Supplied limits    /    MEM-01", 4.5, anchor="end")
    return sheet.finish()


def end_plate_sheet(request, report, selection=None, canvas=None):
    """Plot samples of the compression field and paired bolt action components."""
    from ._analysis_foundations import _contact
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale plate contact study")
    data = report["result"]
    if report["operation"] == "portal_knee_actions":
        if selection is None and data["peaks"]:
            peak = data["peaks"]["tension_N"]
            selection = peak["joint"]+"/"+peak["case"]
        if not isinstance(selection, str) or "/" not in selection:
            raise AnalysisError("Select a calculated joint and case, such as F002-south-knee/wind")
        key, case = selection.split("/",1)
        data = data["responses"].get(key,{}).get(case,{})
        if data.get("status") != "calculated":
            raise AnalysisError("This joint and case have no calculated contact field")
    elif selection is not None:
        raise AnalysisError("The single end plate has no joint selector")

    sheet = _Sheet(report,"Rigid plate contact and bolt actions. Independent review required.",canvas)
    line, text = sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Rigid plate contact",8,bold=True)
    text(576,27,_display_text(selection or "Single plate",54),6,anchor="end")
    text(18,54,"Face pressure (MPa)",5.6,bold=True)
    text(288,54,"Local x right   /   y up",4,anchor="end",colour=DIM)
    text(305,54,"Coincident bolt actions",5.6,bold=True)
    text(576,54,"Forces in kN",4,anchor="end",colour=DIM)
    plate_width,plate_height = data["plate_size_m"]
    x0,y0,x1,y1 = data["footprint_xy_m"]
    hx,hy = (x1-x0)/2,(y1-y0)/2
    cx,cy = (x1+x0)/2,(y1+y0)/2
    scale = min(226/plate_width,232/plate_height)
    normal = data["normal"]

    def xy(x,y):
        return 153.5+x*scale,182-y*scale

    def rect(a,b,c,d):
        return [xy(a,b),xy(c,b),xy(c,d),xy(a,d)]

    line(rect(-plate_width/2,-plate_height/2,plate_width/2,plate_height/2),
         INK,LINE["cut"],fill=PAPER)
    pressure = normal["max_pressure_Pa"]
    if pressure:
        a = -normal["normal_motion_m"]
        rx,ry = normal["rotation_xy_rad"]
        peak = max(a+ry*x-rx*y for x in (x0,x1) for y in (y0,y1))
        for j in range(16):
            region,_ = _contact([a+ry*cx-rx*cy-j*peak/16,ry*hx,-rx*hy])
            if len(region) < 3:
                continue
            shade = _interpolate(FILL,INK,(j+.5)/16)
            line([xy(cx+hx*u,cy+hy*v) for u,v in region],shade,LINE["grid"],fill=shade,
                 **{"data-band-lower-Pa":str(j*pressure/16)})
    line(rect(x0,y0,x1,y1),DIM,LINE["edge"],dashed=True)
    bolts = sorted(data["bolts"].items(),key=lambda item:(-item[1]["tension_N"],item[0]))
    for index, (_, row) in enumerate(bolts,1):
        x,y = xy(*row["xy_m"])
        radius = scale*row["hole_diameter_m"]/2
        sheet.circle(x,y,radius,DIM,LINE["edge"],PAPER,**{"data-bolt-number":str(index)})
        if radius >= 3.5 and index <= 24:
            text(x,y+1.2,str(index),3.7,anchor="middle",bold=True)
    if pressure:
        sheet.ramp(28,309,251,5,True)
        text(28,323,"0")
        text(279,323,f"{pressure/1e6:.5g}",anchor="end")
    else:
        text(28,323,"No compression at this load.")
    text(18,336,"Dashed outline shows the support. White bores carry no pressure.")
    text(18,345,f"Contact   {normal['mode']}     /     {normal['contact_fraction']*100:.4g}%"
         f"     /     Compression   {normal['compression_N']/1000:.5g} kN")
    for x,value in ((305,"No."),(319,"Bolt ID"),(441,"Tension"),(481,"Shear"),(516,"Gap (mm)"),(557,"Ratio")):
        text(x,68,value,4.2,bold=True)
    for i,(name,row) in enumerate(bolts[:24],1):
        y = 70+10.2*i
        line([(305,y+3),(576,y+3)],FILL,LINE["grid"])
        text(305,y,str(i),4.1)
        text(319,y,_display_text(name,30),3.9)
        text(441,y,f"{row['tension_N']/1000:.5g}",4.1,bold=True)
        text(481,y,f"{row['shear_N']/1000:.5g}",4.1)
        text(516,y,f"{row['separation_m']*1000:.4g}",4.1)
        ratio = row.get("interaction_ratio")
        text(557,y,f"{ratio:.4g}" if ratio is not None else "-",4.1)
    if len(bolts)>24:
        text(305,326,f"Top 24 by tension shown. The JSON contains all {len(bolts)} shafts.")
    text(305,336,"Ratio uses the supplied tension and shear limits. A dash means no comparison.")
    text(305,345,"Positive gap means opening. Review plate flexibility and prying separately.")
    text(18,366,"Source    "+_display_text(report["source"],70))
    text(576,366,"Revision    "+_display_text(report["revision"],28),anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Ideal contact    /    No pretension or friction",3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Rigid plate    /    CON-01",4.5,anchor="end")
    return sheet.finish()


def motion_sheet(request, report, canvas=None,channel=None):
    """Plot four simultaneous quantities on a shared physical time axis."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale acceleration study")
    data = report["result"]
    if report["operation"]=="spatial_history":
        channel=channel or "base/force"
        signal=data["channels"].get(channel)
        if signal is None:
            raise AnalysisError("Select a reported spatial response channel")
        unit,scale={"force_N":("kN",.001),"moment_Nm":("kNm",.001),
                    "acceleration_m_s2":("m/s^2",1.),"movement_m":("mm",1000.)}[signal["quantity"]]
        title="Spatial response    /    "+_display_text(channel,37)
        legend="Ground acceleration in global axes"
        rows=[("ground/"+axis,"Ground acceleration "+axis,"m/s^2",1.) for axis in "XYZ"]
        rows.append((_display_text(channel,2048),_display_text(signal["description"],47),unit,scale))
        times=data["time_s"]
        traces=[*zip(*data["acceleration_m_s2"]),signal["values"]]
    else:
        history = data["history"]
        probe = data["probe"]
        title="Probe    " + probe["node"][:26] + "    /    " + probe["axis"]
        legend="Record axis    "+data["basis"]["direction"]
        rows = [
            ("ground_m_s2", "Ground acceleration", "m/s^2", 1.),
            ("relative_displacement_m", "Probe displacement relative to the ground", "mm", 1000.),
            ("absolute_acceleration_m_s2", "Absolute probe acceleration", "m/s^2", 1.),
            ("base_reaction_N", "Sum of support reactions along " + data["basis"]["direction"], "kN", .001),
        ]
        times=[r["time_s"] for r in history]
        traces=[[r[k] for r in history] for k,*_ in rows]
    sheet = _Sheet(report, "Ground acceleration and response. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Ground motion response", 8, bold=True)
    text(576, 27, title, 6, anchor="end")
    duration = times[-1]
    start, width = 66, 490
    for k in range(11):
        x = start + k*width/10
        line([(x, 59), (x, 320)], FILL, LINE["edge"])
        text(x, 333, f"{duration*k/10:.5g}", 4.4, anchor="middle")
    text(start+width/2, 345, "Time in seconds", 5, bold=True, anchor="middle")
    for n, (key, label, unit, scale) in enumerate(rows):
        centre = 80+72*n
        values = [v*scale for v in traces[n]]
        index, peak = max(enumerate(values), key=lambda v: abs(v[1]))
        amplitude = abs(peak) or 1.
        line([(start, centre), (start+width, centre)], DIM, LINE["edge"])
        text(18, centre-28, f"{label}   /   {unit}", 5.2, bold=True)
        text(576, centre-28, f"Largest magnitude    {abs(peak):.6g} {unit}    /    "
             + f"{times[index]:.6g} s", 4.5, anchor="end", colour=DIM)
        for i in (-1, 0, 1):
            text(start-6, centre-i*20+1.5, f"{i*amplitude:.5g}", 4.2, anchor="end")
        points = [(start+width*t/duration, centre-20*v/amplitude)
                  for t, v in zip(times, values)]
        line(points, INK, LINE["cut"], close=False, **{"data-history": key})
        x, y = points[index]
        line([(x, y-2.5), (x, y+2.5)], INK, LINE["cut"], **{"data-sample": str(index+1)})
    text(18, 365, f"{legend}    /    {len(times)} time samples",
         4.5, bold=True)
    flag = "Two time refinements within tolerance" if data["two_successive_changes_within_tolerance"] else (
        "Time refinement remains unverified")
    text(576, 365, flag, 4.5, anchor="end", bold=True)
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Record    " + data["record_sha256"][:20], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Sampled peaks    /    DYN-01", anchor="end")
    return sheet.finish()


def spectrum_sheet(request, report, canvas=None,axis=None):
    """Compare displacement-derived spectral values with the true response extrema."""
    from .drawings import INK, PAPER, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale spectrum study")
    data = report["result"]
    if report["operation"]=="spatial_record_spectrum":
        if axis is None:
            axis=min(data["directions"])
        if not isinstance(axis,str) or axis not in data["directions"]:
            raise AnalysisError("Select one spatial record direction")
        data=dict(data,basis={"direction":_display_text(axis,41)},
                  spectrum=data["spectra"][axis],results=data["results"][axis])
    sheet = _Sheet(report, "Elastic oscillator response. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(297, 39), (297, 352)], DIM, LINE["edge"])
    text(18, 28, "VOUCH   /   Elastic response spectrum", 8, bold=True)
    text(576, 27, f"Damping ratio    {data['spectrum']['damping_ratio']:.5g}", 6, anchor="end")
    text(18, 54, "Peak acceleration", 5.6, bold=True)
    text(288, 54, "Ground axis    " + data["basis"]["direction"], 4.4, anchor="end", colour=DIM)
    text(305, 54, "Peak velocity", 5.6, bold=True)
    text(576, 54, f"{len(data['results'])} periods", 4.4, anchor="end", colour=DIM)

    def series(key):
        return [(row["period_s"], row[key]) for row in data["results"]]

    _pair_plot(sheet, 10, "Period (s)", "Acceleration (m/s^2)", series("pseudo_acceleration_m_s2"),
               series("absolute_acceleration_m_s2"), ("Pseudo-acceleration", "Absolute acceleration"))
    _pair_plot(sheet, 297, "Period (s)", "Velocity (m/s)", series("pseudo_velocity_m_s"),
               series("relative_velocity_m_s"), ("Pseudo-velocity", "Relative velocity"))
    text(18, 339, "Period zero gives the peak ground acceleration.")
    text(305, 339, "Peaks include times between samples. No extension after the record.")
    text(18, 366, ("Review input bandwidth and record endpoints." if data["warnings"]
                    else "Ground record with linear interpolation."), bold=True)
    text(576, 366, f"{len(data['modal_periods_s'])} model frequencies requested", anchor="end")
    text(18, 377, "Input SHA-256    " + report["input_sha256"], 3.8, colour=DIM)
    text(576, 377, "Record    " + data["record_sha256"][:20], 3.8, anchor="end", colour=DIM)
    text(18, 400, "Review only. Independent engineering review required.", 5.4, bold=True)
    text(576, 400, "A2    /    Finite record    /    DYN-02", anchor="end")
    return sheet.finish()


def _sizing_pages(data):
    rows = sorted(data["candidates"].items())
    return [rows[i:i+25] for i in range(0,len(rows),25)]


def _sizing_ratios(sheet,rows):
    """Show the three independent limits on a shared scale for a short schedule."""
    from .drawings import INK,FILL,DIM,LINE

    if len(rows)>11:
        return
    values={}
    for uid,row in rows:
        if row["status"]=="calculated":
            moves=[max(p[k]["ratio"] for p in row["checks"].values()) for k in ("vertical","horizontal")]
            values[uid]=[*moves,max(p["ratio"] for p in row["normal"].values())]
    if not values:
        return
    scale=122./max(1.05,max(max(v) for v in values.values()))
    y0=98.+10.3*len(rows)
    step=min(22.,(329.-y0-17.)/len(rows))
    sheet.line([(10,y0-11),(584,y0-11)],DIM,LINE["edge"])
    sheet.text(18,y0,"Peak ratio by measure",5.4,bold=True)
    sheet.text(576,y0,"The vertical mark shows a ratio of one. Bold values exceed the supplied limit.",
               4.5,anchor="end")
    for col,label in enumerate(("Vertical movement","Horizontal movement","Normal stress")):
        x=62+174*col
        sheet.text(x,y0+12,label,4.5,bold=True)
        for j,(uid,row) in enumerate(rows,1):
            y=y0+15.+j*step
            if col==0:
                sheet.text(18,y,uid,4.2,bold=True)
            if uid not in values:
                sheet.text(x,y,"Unresolved",4.2)
                continue
            r=values[uid][col]
            sheet.line([(x,y-1.6),(x+122,y-1.6)],FILL,LINE["grid"])
            colour=INK if r>1. else DIM
            sheet.line([(x,y-3.6),(x+r*scale,y-3.6),(x+r*scale,y+.4),(x,y+.4)],
                       colour,LINE["grid"],fill=colour,**{"data-candidate":uid,"data-ratio":str(r)})
            sheet.line([(x+scale,y-5.5),(x+scale,y+2.3)],INK,LINE["cut"])
            sheet.text(x+158,y,f"{r:.5g}",4.3,anchor="end",bold=r>1.)


def sizing_sheet(request, report, page=None, canvas=None):
    """Compare the complete finite search in assignment order on A2."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale section sizing study")
    data = report["result"]
    spatial = report["operation"]=="warehouse_sizing"
    pages = _sizing_pages(data)
    rows, label = _chosen(pages, 1 if page is None else page, "page")
    sheet = _Sheet(report, "Section alternatives. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10,10),(584,10),(584,410),(10,410)], INK, LINE["edge"], fill=PAPER)
    for y in (39,70,352,385):
        line([(10,y),(584,y)], DIM, LINE["edge"])
    title="Warehouse" if spatial else "Portal"
    text(18,28,"VOUCH   /   "+title+" section alternatives",8,bold=True)
    text(576,27,label+" of "+str(len(pages)),6,anchor="end")
    cases="spatial cases" if spatial else "frames and cases"
    text(18,51,f"{len(data['candidates'])} alternatives    /    {data['basis']['frame_combinations']} {cases}",
         4.8,bold=True)
    text(576,51,f"Within limits    {data['eligible_count']}      Frontier    {len(data['pareto_candidates'])}"
         f"      Unresolved    {len(data['unresolved'])}",4.8,bold=True,anchor="end")
    headings = [(18,"Trial"),(49,"Assignment"),(193,"Mass (kg)"),(245,"Cost ("+_display_text(data["currency"],6)+")"),
                (295,"kg CO2e"),(344,"Ratio"),(378,"Control"),(452 if spatial else 489,
                  "Location" if spatial else "Frame"),(525,"Outcome")]
    for x,name in headings:
        text(x,65,name,4.4,bold=True)
    for index,(uid,row) in enumerate(rows):
        y = 79+10.3*index
        if index:
            line([(16,y-6.8),(578,y-6.8)], FILL, LINE["edge"])
        mapping = data["basis"]["candidate_models"][uid]["groups"]
        text(18,y,uid,4.2,bold=True)
        text(49,y,_display_text("  /  ".join(mapping.values()),47),4.2)
        if row["status"] == "unresolved":
            text(193,y,_display_text(row["reason"],90),4.2)
            text(525,y,"Unresolved",4.2,bold=True)
            continue
        gov = row["governing"]
        case,key,ratio = gov["case"],gov["metric"],gov["ratio"]
        for x,k in ((193,"mass_kg"),(245,"cost"),(295,"carbon_kgCO2e")):
            text(x,y,f"{row[k]:.6g}",4.2,bold=data["minimum_by_objective"][k]==uid)
        text(344,y,f"{ratio:.5g}",4.2)
        text(378,y,_display_text(case+" / "+key,24 if spatial else 34),4.2)
        if spatial:
            text(452,y,_display_text(gov.get("member",gov.get("node","")),23),4.2)
        else:
            text(489,y,row["checks"][case][key]["frame"],4.2)
        frontier = uid in data["pareto_candidates"]
        outcome = "Frontier" if frontier else ("Within" if row["within_declared_limits"] else "Outside")
        text(525,y,outcome,4.2,bold=frontier)
    if spatial:
        _sizing_ratios(sheet,rows)
    group_names = "  /  ".join(sorted(request["input"]["catalogue" if spatial else "groups"]))
    text(18,344,"Assignment order    " + _display_text(group_names,70),4.3,bold=True)
    text(576,344,"Bold table totals show the lowest qualifying trial for each measure.",4.3,anchor="end")
    text(18,366,"Frontier    /    No qualifying alternative improves one measure without worsening another.",4.5)
    text(576,366,"Gross members and links" if spatial else "Primary members only",4.5,anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Basis    "+data["basis"]["basis_sha256"][:20],3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Supplied criteria    /    ALT-01",4.5,anchor="end")
    return sheet.finish()


def panel_refinement_sheet(request, report, canvas=None):
    """Compare successive absolute changes with separately supplied tolerances."""
    from .drawings import INK, PAPER, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale refinement study")
    data, inputs = report["result"], request["input"]
    series = data["series"]
    sheet = _Sheet(report, "Nested panel grid checks. Independent review required.", canvas)
    line, text = sheet.line, sheet.text
    line([(10, 10), (584, 10), (584, 410), (10, 410)], INK, LINE["edge"], fill=PAPER)
    for y in (39, 352, 385):
        line([(10, y), (584, y)], DIM, LINE["edge"])
    line([(297, 39), (297, 352)], DIM, LINE["edge"])
    roof=report["operation"]=="warehouse_roof_refinement"
    title="Roof grid refinement" if roof else "Panel grid refinement"
    text(18, 28, "VOUCH   /   "+title, 8, bold=True)
    coords=", ".join(f"{v:.5g}" for v in series[0]["point_m"])
    text(576, 27, f"Probe    [{coords}] m", 6, anchor="end")
    text(18, 54, "Change in vertical movement" if roof else "Change in transverse movement", 5.6, bold=True)
    text(305, 54, "Change in strain energy", 5.6, bold=True)
    for offset,key,units,scale in ((10,"deflection_m","mm",1000.),(297,"strain_energy_J","J",1.)):
        points = [(r["nodes"],r["absolute_changes"][key]*scale) for r in series[1:]]
        comparison = [(n,inputs["absolute_tolerances"][key]*scale) for n,_ in points]
        _pair_plot(sheet, offset, "Active nodes", "Absolute change ("+units+")", points, comparison,
                   ("Measured change", "Trial tolerance"), integer_x=True)
    if roof:
        changes=series[-1]["absolute_changes"]
        limits=inputs["absolute_tolerances"]
        def values(key,unit,scale):
            return f"{changes[key]*scale:.4g} / {limits[key]*scale:.4g} {unit}"
        text(18,331,"Last tie change / limit    "+values("tie_force_N","N",1.),4)
        detail=f"{series[-1]['ties']} fixed tie locations"
        if "slip_m" in changes:
            detail+="    /    Slip change and limit    "+values("slip_m","mm",1000.)
        if "tie_moment_Nm" in changes:
            detail+="    /    Moment change and limit    "+values("tie_moment_Nm","Nm",1.)
        text(305,331,detail,4)
    text(18,339,f"Final movement    {series[-1]['deflection_m']*1000:.6g} mm")
    text(305,339,f"Final strain energy    {series[-1]['strain_energy_J']:.6g} J")
    status = ("Two successive changes within tolerance" if data["two_successive_changes_within_tolerance"]
              else "Two successive changes within tolerance remain unverified")
    text(18,366,status,4.8,bold=True)
    text(576,366,f"{len(series)} meshes    /    No stress convergence claim",4.5,anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Final input    "+series[-1]["input_sha256"][:20],3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Nested grids    /    MSH-01",4.5,anchor="end")
    return sheet.finish()


def footing_sheet(request, report, selection, canvas=None):
    """Map the actual pressure bands in plan. Rank pads by least contact."""
    from ._analysis_foundations import _contact
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale foundation study")
    data = report["result"]
    selected = data["combinations"].get(selection,{})
    if selected.get("status") != "calculated":
        raise AnalysisError("Select a calculated foundation combination, such as case/wind")
    pads = selected["footings"]
    peak = selected["peak_pressure_Pa"]
    if peak <= 0:
        raise AnalysisError("A pressure map needs at least one compressed pad")
    sheet = _Sheet(report,"Rigid foundations. Compression only. Independent review required.",canvas)
    line,text = sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(365,39),(365,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Pad contact",8,bold=True)
    text(576,27,_display_text(selection,54),6,anchor="end")
    text(18,54,"Contact pressure (kPa)",5.6,bold=True)
    text(356,54,"Plan    /    North up    /    East right",4,anchor="end",colour=DIM)
    text(373,54,"Least contact first",5.6,bold=True)
    text(576,54,f"{len(pads)} pads",4,anchor="end",colour=DIM)
    rectangles = {obj["id"]:obj for obj in data["detail_model"]["elements"]}
    centres = data["basis"]["supports"]
    def world(uid,point):
        cx,cy,_ = centres[uid]["centre_m"]
        ex,ey,_ = rectangles[pads[uid]["id"]]["axes"]
        x,y = point
        return cx+x*ex[0]+y*ey[0],cy+x*ex[1]+y*ey[1]

    x,y = zip(*(world(uid,p["xy_m"]) for uid,row in pads.items() for p in row["corners"]))
    scale = min(322/(max(x)-min(x)),218/(max(y)-min(y)))
    def page(a,b):
        return (187+scale*(a-(max(x)+min(x))/2),182-scale*(b-(max(y)+min(y))/2))

    for uid,column in data["nodes"].items():
        if uid.endswith("/left_base"):
            other = data["nodes"][uid.replace("/left_base","/right_base")]
            line([page(*p[:2]) for p in (column,other)],DIM,LINE["grid"],dashed=True)
    for uid,row in pads.items():
        hull = [page(*world(uid,p["xy_m"])) for p in row["corners"]]
        hx,hy = row["corners"][2]["xy_m"]
        coeff = row["pressure_coefficients"]
        for j in range(16):
            level = j*peak/16
            polygon,_ = _contact((coeff["constant_Pa"]-level,
                                  coeff["x_Pa_per_m"]*hx,coeff["y_Pa_per_m"]*hy))
            if len(polygon)<3 or level>=row["max_pressure_Pa"]:
                continue
            shade = _interpolate(FILL,INK,(j+.5)/16)
            line([page(*world(uid,(hx*u,hy*v))) for u,v in polygon],shade,LINE["grid"],fill=shade,
                 **{"data-footing":row["id"],"data-band-lower-Pa":str(level)})
        line(hull,INK,LINE["edge"],**{"data-support":uid})
        a,b = page(*data["nodes"][uid][:2])
        sheet.circle(a,b,1.2,INK,LINE["edge"],PAPER)
        offset = row["centre_of_pressure_global_offset_xy_m"]
        if offset:
            cx,cy,_ = centres[uid]["centre_m"]
            a,b = page(cx+offset[0],cy+offset[1])
            sheet.circle(a,b,.7,PAPER,LINE["edge"],INK)
    sheet.ramp(24,307,325,5,True)
    text(24,322,"0")
    text(349,322,f"{peak/1000:.5g}",anchor="end")
    text(24,340,"White dot    Column    /    Dark dot    Resultant    /    Blank    No contact",4.2)
    columns = (464,500,540,576)
    text(373,70,"Pad",4.2,bold=True)
    for u,title in zip(columns,("Area %","Max kPa","Down mm","Gap mm")):
        text(u,70,title,4.2,anchor="end",bold=True)
    line([(373,74),(576,74)],DIM,LINE["edge"])
    ordered = sorted(pads.values(),key=lambda p:(p["contact_fraction"],-p["max_pressure_Pa"],p["id"]))
    for i,row in enumerate(ordered[:20]):
        v = 85+i*11.5
        text(373,v,row["id"].removesuffix("-footing"),4.3)
        metrics = (100*row["contact_fraction"],row["max_pressure_Pa"]/1000,
                   1000*row["centre_settlement_m"],1000*row["max_gap_m"])
        for u,value in zip(columns,metrics):
            text(u,v,f"{value:.4g}",4.3,anchor="end")
        line([(373,v+3.5),(576,v+3.5)],DIM,LINE["grid"])
    if len(ordered)>20:
        text(373,320,"First 20 pads. See the calculation for all other rows.",4.2)
    text(373,340,"Down measures the pad centre. Gap gives the largest separation.",4.2)
    text(18,366,"Source    " + _display_text(report["source"],70))
    text(576,366,"Revision    " + _display_text(report["revision"],28),anchor="end")
    text(18,377,"Input SHA-256    " + report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Check all horizontal restraints and torsion.",3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    SOIL-01",anchor="end")
    return sheet.finish()


def weld_sheet(request,report,selection=None,canvas=None):
    """Projected I cut, nominal toes, hardware envelopes and peak component tractions."""
    from .drawings import INK, PAPER, FILL, DIM, LINE

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale weld study")
    data = report["result"]
    name,joint,result = _weld_selection(data,selection)
    detail = data["basis"]["templates"][joint["detail_sha256"]]
    width = detail["plate"]["width_m"]
    height = detail["plate"]["height_m"]
    scale = min(220/width,250/height)
    sheet = _Sheet(report,"I rafter cut and weld throat stresses. Independent review required.",canvas)
    text,line = sheet.text,sheet.line
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(260,39),(260,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Rafter welds",8,bold=True)
    text(576,27,_display_text(name,54),6,anchor="end")
    text(18,54,"Plate face",5.6,bold=True)
    text(251,54,"Local X right    /    Y up",4,anchor="end",colour=DIM)
    text(269,54,"Peak stress at weld ends",5.6,bold=True)
    text(576,54,"MPa    /    Length in mm",4,anchor="end",colour=DIM)
    def face(x,y):
        return 135+x*scale,188-y*scale
    def rect(x,y,w,h):
        return [face(x,y),face(x+w,y),face(x+w,y+h),face(x,y+h)]
    line(rect(-width/2,-height/2,width,height),INK,LINE["edge"],fill=PAPER)
    for key,row in joint["rafter_cut_xywh_m"].items():
        line(rect(*row),DIM,LINE["grid"],fill=FILL,**{"data-profile":key})
    for key,pos in joint["hole_centres_xy_m"].items():
        x,y = face(*pos)
        sheet.circle(x,y,scale*detail["bolt"]["clear_diameter_m"]/2,DIM,LINE["grid"],PAPER)
        sheet.circle(x,y,scale*detail["bolt"]["hole_m"]/2,INK,LINE["edge"],FILL,**{"data-hole":key})
    columns = (358,403,446,490,534,576)
    text(269,72,"Bead",4.2,bold=True)
    for x,label in zip(columns,("Length","Along","Across","Normal","Total","Ratio")):
        text(x,72,label,4.2,bold=True,anchor="end")
    line([(269,77),(576,77)],DIM,LINE["edge"])
    peak = result["peaks"]["resultant_Pa"]["value"]
    ranked = sorted(result["welds"].items(),key=lambda pair:-max(e["resultant_Pa"] for e in pair[1]["ends"]))
    for i,(key,row) in enumerate(ranked):
        bead = joint["beads"][key]
        a,b = bead["start_m"],bead["end_m"]
        da,db = bead["plate_toe"][:2]
        value = max(row["ends"],key=lambda r:r["resultant_Pa"])
        shade = _interpolate(FILL,INK,value["resultant_Pa"]/peak if peak else 0.)
        patch = [face(*p[:2]) for p in (a,b)]+[face(p[0]+da,p[1]+db) for p in (b,a)]
        line(patch,DIM,LINE["grid"],fill=shade,**{"data-bead":bead["id"]})
        y = 90+i*15
        text(269,y,key,4.4)
        numbers = (row["length_m"]*1000,*(v/1e6 for v in value["components_Pa"]),value["resultant_Pa"]/1e6)
        for x,v in zip(columns,numbers):
            text(x,y,f"{v:.5g}",4.3,anchor="end")
        ratio = max((end["interaction_ratio"] for end in row["ends"] if end["interaction_ratio"] is not None),
                    default=None)
        text(576,y,"n/a" if ratio is None else f"{ratio:.4g}",4.3,anchor="end",bold=ratio is not None and ratio>1.)
        line([(269,y+5),(576,y+5)],DIM,LINE["grid"])
    text(269,218,"Components use the end with the highest total. The ratio uses its own peak.",4.2)
    text(269,230,"The outer circles show hardware clearance. The inner circles show holes.",4.2)
    text(269,255,"Projected clearances",5.6,bold=True)
    text(269,270,f"Plate edge   {1000*joint['min_plate_edge_m']:.5g} mm")
    text(576,270,f"Hardware gap   {1000*joint['min_hardware_gap_m']:.5g} mm",anchor="end")
    text(269,282,"Closest pair    "+joint["bolt"]+"    /    "+joint["nearest_feature"])
    text(269,305,"Elastic group response",5.6,bold=True)
    values = [result["strain_energy_J"],result["external_work_J"]]
    text(269,320,f"Stored energy   {values[0]:.6g} J")
    text(576,320,f"Applied work   {values[1]:.6g} J",anchor="end")
    text(269,338,"The stress limits come from the supplied trial." if data["limits"] is not None
         else "No component stress limits supplied.",4.2)
    sheet.ramp(25,324,220,5,peak>0.)
    text(25,339,"0")
    text(245,339,f"{peak/1e6:.5g} MPa",anchor="end")
    text(18,366,"Source    "+_display_text(report["source"],70))
    text(576,366,"Revision    "+_display_text(report["revision"],28),anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Nominal geometry. No fabrication release.",3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    WELD-01",anchor="end")
    return sheet.finish()


def circular_sheet(request,report,uid,canvas=None):
    """Show the two normal stress envelopes and actual azimuth at the peak."""
    from .drawings import INK, PAPER, FILL, DIM, LINE
    from ._analysis_capacity import _segment
    from ._analysis_round import _coefficients, _surface

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale tube stress study")
    data = report["result"]
    basis = data["basis"]
    shape = basis["profiles"].get(uid,{}).get("annulus")
    if not shape:
        raise AnalysisError("Select an analysed circular hollow member")
    r = shape["outer_diameter_m"]/2
    inner = shape["inner_diameter_m"]/2
    segment = _segment(uid,data["members"][uid],data["nodes"])
    terms = _coefficients(segment,basis["members"][uid],r)
    envelope = data["normal_extrema"][uid]
    peak = envelope["absolute_peak"]
    def field(t):
        return tuple((a+t*(b+t*c))/1e6 for a,b,c in terms)
    cuts = set(i/24 for i in range(25))
    cuts.update(envelope[k]["x_m"]/segment.length for k in ("minimum","maximum"))
    plots = [[(t*segment.length,_surface(field(t),s)[0]) for t in sorted(cuts)] for s in (1,-1)]
    sheet = _Sheet(report,"Circular hollow member. Independent review required.",canvas)
    text,line = sheet.text,sheet.line
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Tube stresses",8,bold=True)
    text(576,27,_display_text(uid,54),6,anchor="end")
    text(18,54,"Circumference limits",5.6,bold=True)
    text(305,54,"Section at peak magnitude",5.6,bold=True)
    text(576,54,f"x = {peak['x_m']:.6g} m",anchor="end",colour=DIM)
    _pair_plot(sheet,10,"Distance along member (m)","Normal stress (MPa)",*plots,("Maximum","Minimum"))
    low = envelope["minimum"]["normal_Pa"]/1e6
    high = envelope["maximum"]["normal_Pa"]/1e6
    text(18,340,f"Minimum    {low:.6g} MPa")
    text(288,340,f"Maximum    {high:.6g} MPa",anchor="end")
    # Draw an angular discretisation for the diagram only. The calculation
    # uses the full sinusoidal field and the continuous span envelope.
    centre_x,centre_y,R = 441.,180.,89.
    def polar(t,radius=R):
        return centre_x+radius*math.cos(t),centre_y-radius*math.sin(t)
    axial,y,z = field(peak["x_m"]/segment.length)
    minimum,maximum = axial-math.hypot(y,z),axial+math.hypot(y,z)
    count = 160
    for i in range(count):
        a,b = i*math.tau/count,(i+1)*math.tau/count
        mid = (a+b)/2
        value = axial+y*math.cos(mid)+z*math.sin(mid)
        fraction = (value-minimum)/(maximum-minimum) if maximum>minimum else .5
        shade = _interpolate(FILL,INK,max(0.,min(fraction,1.)))
        ring = [polar(a),polar(b),polar(b,R*inner/r),polar(a,R*inner/r)]
        line(ring,shade,LINE["grid"],fill=shade,**{"data-surface-MPa":str(value)})
    for rad in (R,R*inner/r):
        line([polar(i*math.tau/count,rad) for i in range(count)],DIM,LINE["grid"])
    line([polar(0.,R+5),polar(math.pi,R+5)],DIM,LINE["grid"],dashed=True)
    line([polar(math.pi/2,R+5),polar(-math.pi/2,R+5)],DIM,LINE["grid"],dashed=True)
    text(540,182,"+Y",4.5,bold=True)
    text(441,80,"+Z",4.5,anchor="middle",bold=True)
    theta = math.radians(peak["angle_from_local_y_deg"])
    line([(centre_x,centre_y),polar(theta,R+9)],INK,LINE["edge"])
    sheet.circle(*polar(theta),2.,INK,LINE["edge"],PAPER,**{"data-fibre-angle-deg":str(peak["angle_from_local_y_deg"])})
    text(310,285,f"Peak    {peak['normal_Pa']/1e6:.6g} MPa",bold=True)
    text(576,285,f"Angle from +Y    {peak['angle_from_local_y_deg']:.6g} deg",anchor="end")
    sheet.ramp(312,296,260,5,maximum>minimum)
    text(312,311,f"{minimum:.6g} MPa")
    text(572,311,f"{maximum:.6g} MPa",anchor="end")
    text(310,327,f"Outside diameter    {2*r*1000:.5g} mm")
    text(576,327,f"Wall    {(r-inner)*1000:.5g} mm",anchor="end")
    text(310,340,f"Outer torsion shear    {envelope['outer_torsion_shear_Pa']/1e6:.6g} MPa")
    text(576,340,f"Twist    {envelope['twist_rad']*1000:.6g} mrad",anchor="end")
    text(18,366,"Source    "+_display_text(report["source"],70))
    text(576,366,"Revision    "+_display_text(report["revision"],28),anchor="end")
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Linear elasticity. No transverse shear stress.",3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    CHS-01",anchor="end")
    return sheet.finish()


def mode_refinement_sheet(request,report,axis=None,canvas=None):
    """Nested frequency changes and participation at complete cluster boundaries."""
    from .drawings import INK,PAPER,DIM,LINE

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale vibration mesh comparison")
    data=report["result"]
    final=data["series"][-1]
    if axis is None:
        axis=min(final["targets"])
    if not isinstance(axis,str) or axis not in final["targets"]:
        raise AnalysisError("Select a direction with a supplied mass target")
    target=final["targets"][axis]
    sheet=_Sheet(report,"Spatial mode comparison. Independent review required.",canvas)
    text,line=sheet.text,sheet.line
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Spatial vibration",8,bold=True)
    text(576,27,"Mass direction   "+axis,6,anchor="end")
    text(18,54,"Largest frequency change in the selected groups",5.6,bold=True)
    text(305,54,"Final mesh   /   Accessible mass",5.6,bold=True)
    values=[(row["nodes"],100*row["comparison"]["largest_relative_frequency_change"])
            for row in data["series"][1:]]
    ref=[(n,100*data["frequency_tolerance"]) for n,_ in values]
    _pair_plot(sheet,10,"Nodes in the finer mesh","Relative change (%)",values,ref,
               ("Largest change","Supplied limit"),integer_x=True)
    ordinates=[(r["rank"],r["fractions"][axis]) for r in data["final_cumulative"]]
    if target["actual"] is not None:
        _pair_plot(sheet,297,"Last mode in the group","Cumulative mass fraction",ordinates,
                   [(0,target["target"]),(final["mode_count"],target["target"])],
                   ("Cumulative fraction","Supplied target"),integer_x=True)
    else:
        text(440,191,"No accessible inertia in this direction",5.5,anchor="middle",bold=True)
    test=final["comparison"]
    text(18,339,f"Final minimum shape assurance   {test['lowest_assurance']:.7g}     /     Required   {data['minimum_assurance']:.7g}")
    hit=target["first_complete_rank"]
    text(305,339,"First complete group to reach the target ends at mode "+str(hit) if hit else
         "The final mesh does not reach the supplied mass target.")
    text(18,366,f"{len(data['series'])} meshes    /    {final['nodes']} final nodes    /    {final['mode_count']} retained modes")
    text(576,366,"Selected checks satisfied" if data["checks_satisfied"] else "Review unresolved checks",
         4.6,anchor="end",bold=True)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],28),3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    MOD-01",4.5,anchor="end")
    return sheet.finish()


def spatial_spectrum_sheet(request,report,axis=None,canvas=None):
    """Externally supplied spectral points and cumulative mass in one excitation direction."""
    from .drawings import INK,PAPER,DIM,LINE

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale spatial spectrum")
    data=report["result"]
    if axis is None:
        axis=min(data["directions"])
    if not isinstance(axis,str) or axis not in data["directions"]:
        raise AnalysisError("Select one spectrum direction")
    response=data["directions"][axis]
    table=request["input"]["spectra"][axis]["period_s_sa_m_s2"]
    sheet=_Sheet(report,"Spatial earthquake spectrum. Independent review required.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,352,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    line([(297,39),(297,352)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Spatial response spectrum",8,bold=True)
    text(576,27,"Direction   "+_display_text(axis,34),6,anchor="end")
    text(18,54,"Elastic spectrum",5.6,bold=True)
    text(305,54,"Participation in complete mode groups",5.6,bold=True)
    points=[(r["period_s"],r["pseudo_acceleration_m_s2"]) for r in reversed(response["modes"])]
    _pair_plot(sheet,10,"Period (s)","Pseudo-acceleration (m/s2)",list(map(tuple,table)),points,
               ("Supplied curve","Modal samples"))
    values=[(r["rank"],r["complete_fraction"]) for r in response["modes"] if r["complete_fraction"] is not None]
    limit=response["min_mass_fraction"]
    _pair_plot(sheet,297,"Last mode in the group","Fraction of total mass",values,
               [(0,limit),(values[-1][0],limit)],("Cumulative fraction","Supplied target"),integer_x=True)
    base=response["absolute_peaks"]["base_along_input_N"]/1000.
    text(18,339,f"Base action along the input   {base:.6g} kN    /    "+data["combination"])
    text(305,339,f"Selected modes   {response['mass_fraction']:.5%}    /    Target   {limit:.5%}")
    text(18,366,f"Damping ratio   {response['damping_ratio']:.5g}     /     {len(response['modes'])} modes")
    text(576,366,"Selected mass target reached" if response["target_reached"] else "Mass target missed",
         4.6,anchor="end",bold=True)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.8,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],28),3.8,anchor="end",colour=DIM)
    text(18,400,"Review only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    EQ-01",4.5,anchor="end")
    return sheet.finish()
