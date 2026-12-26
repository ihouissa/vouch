"""Local, reproducible geometry exchange. All inputs use metres and Z up.

IFC preserves semantics. Mesh files are review derivatives, not manufacturing
instructions. STL uses millimetres by convention and carries no standard unit.
"""
import base64
import json
import struct
from urllib.parse import quote

from ._exchange_geometry import normal, solids
from ._section_profiles import section_circle_data, section_parts
from ._assembly_exchange import assembly_files,move_assembly
from ._installation import installation_at
from ._installation_ifc import read_installation_ifc
from ._installation_reports import installation_files
from ._progress_ifc import compare_progress,read_progress_ifc
from ._progress_reports import progress_files
from ._laydown_reports import audit_laydown,laydown_at,laydown_files
from ._crane_reports import crane_at,crane_files
from ._formwork_reports import formwork_files
from ._temporary_reports import support_files
from ._access_routes import platform_files,platform_at
from ._pdf_review import audit_measurements,measurement_files,pdf_vectors
from ._document_register import audit_register,register_files
from ._dxf import mesh_dxf, read_dxf
from ._dxf_plan import read_plan_dxf
from ._dxf_extrude import extrude_dxf, plan_files
from ._plate_exchange import plate_files
from ._shop_exchange import shop_files,shop_check
from ._dstv import read_dstv,dstv_files,dstv_check
from ._linear_exchange import linear_files
from ._dwg import dwg_preview_files, inspect_dwg
from ._ifc import ifc_bytes, ifc4x3_bytes
from ._ifc_bridge import bridge_facility, bridge_files
from ._ifc_road import road_facility, road_files
from ._alignment import alignment_point
from ._ifc_route_files import alignment_files
from ._terrain_exchange import surfaces,terrain_survey
from ._ifc_terrain_files import terrain_model,terrain_files
from ._terrain_check import terrain_check
from ._ifc_grid import check_controls, federate_grid, georeference, map_point
from ._ifc_import import import_ifc, import_ifc2x3
from ._ifc_materials import layer_volumes
from ._ifc_types import edit_type, type_fields, type_guid
from ._ifc_structural import structural_ifc_bytes
from ._ifc_structural_import import import_structural_ifc
from ._ifc_spatial_read import read_spatial_ifc
from ._spatial_ifc_exchange import spatial_ifc_files,spatial_ifc_check
from ._ifc_work_cost import work_cost_ifc_bytes,work_cost_files
from ._ifc_work_read import read_work_cost_ifc
from ._coordination import clashes, compare_models, edit_imported, federate
from ._bcf import coordination_files, read_bcf, review_bcf
from ._bcf_audit import audit_bcf
from ._step_cad import import_step, step_bytes
from ._step_change import step_return_files
from ._engineering_exchange import engineering_files, read_engineering
from ._engineering_check import engineering_check
from ._spatial_exchange import spatial_files, spatial_check
from ._mesh_import import read_mesh, MAX_TRIANGLES as MAX_MESH_TRIANGLES

__all__ = ["exchange_files", "ifc_bytes", "ifc4x3_bytes", "import_ifc", "clashes", "compare_models", "edit_imported", "federate",
           "step_bytes", "import_step", "step_return_files", "read_dxf", "engineering_files", "read_engineering",
           "structural_ifc_bytes", "import_structural_ifc", "read_mesh", "map_point", "check_controls",
           "georeference", "federate_grid", "coordination_files", "read_bcf", "review_bcf", "inspect_dwg", "dwg_preview_files",
           "layer_volumes", "engineering_check", "type_guid", "type_fields", "edit_type", "audit_bcf", "import_ifc2x3",
           "section_parts", "section_circle_data", "read_plan_dxf", "extrude_dxf", "plan_files", "spatial_files", "spatial_check",
           "bridge_facility","bridge_files","road_facility","road_files","alignment_point","alignment_files",
           "terrain_model","terrain_files","terrain_survey","terrain_check","plate_files","shop_files","shop_check",
           "read_dstv","dstv_files","dstv_check","linear_files",
           "work_cost_ifc_bytes","work_cost_files","read_work_cost_ifc","assembly_files","move_assembly",
           "installation_at","installation_files","read_installation_ifc","laydown_files","laydown_at","audit_laydown",
           "spatial_ifc_files","read_spatial_ifc","spatial_ifc_check","crane_files","crane_at",
           "progress_files","read_progress_ifc","compare_progress","formwork_files","support_files",
           "platform_files","platform_at","audit_measurements","measurement_files","pdf_vectors",
           "audit_register","register_files"]

DEFAULT_FORMATS = ("ifc", "obj", "stl", "dxf", "glb", "gltf")
FORMATS = (*DEFAULT_FORMATS, "step")


def _decimal(value):
    return f"{value:.15g}"


def _obj(bodies):
    lines = ["# Vouch unissued review mesh, metres, +Z up, percent-encoded IDs"]
    start = 1
    for body in bodies:
        lines.append("o " + quote(body.id, safe=""))
        points = body.vertices()
        if body.shape=="terrain":
            body.check_plan([tuple(float(_decimal(x)) for x in p) for p in points],"OBJ")
        lines.extend("v " + " ".join(map(_decimal, p)) for p in points)
        lines.extend(f"f {a+start} {b+start} {c+start}" for a, b, c in body.faces())
        start += len(points)
    return ("\n".join(lines) + "\n").encode("ascii")


def _stl(bodies):
    header = b"Vouch review mesh | millimetres | Z up | unissued"
    data = bytearray(header.ljust(80, b" ") + bytes(4))
    for body in bodies:
        # Test for loss of distinct vertices after the float32 conversion.
        points = [struct.unpack("<3f", struct.pack("<3f", *(x*1000 for x in p)))
                  for p in body.vertices()]
        if len(set(points)) != len(points):
            raise ValueError(f"{body.id}: STL loses precision. Use a local origin.")
        if body.shape=="terrain":
            body.check_plan(points,"STL")
        for i, j, k in body.faces():
            a, b, c = points[i], points[j], points[k]
            data.extend(struct.pack("<12fH", *normal(a, b, c), *a, *b, *c, 0))
    struct.pack_into("<I", data, 80, (len(data)-84)//50)
    return bytes(data)


def _gltf(bodies,*,appearance=None):
    data = bytearray()
    nodes, meshes, accessors, views, materials = [], [], [], [], []
    mesh_names, material_names = {}, {}

    def vectors(items, position=False):
        offset = len(data)
        for v in items:
            data.extend(struct.pack("<3f", *v))
        view = dict(buffer=0, byteOffset=offset, byteLength=len(data)-offset, target=34962)
        acc = dict(bufferView=len(views), componentType=5126, count=len(items), type="VEC3")
        if position:
            # Bounds describe the encoded float32, not higher precision inputs.
            packed = struct.iter_unpack("<3f", data[offset:])
            coords = list(zip(*packed))
            acc.update(min=list(map(min, coords)), max=list(map(max, coords)))
        views.append(view)
        accessors.append(acc)
        return len(accessors)-1

    for body in bodies:
        style = appearance[body.id] if appearance is not None else None
        name = style["name"] if style else body.element.get("material") or ""
        key = ((body.shape,body.id) if body.shape in ("swept_disk","terrain") else
               (body.profile, body.size[2],body.extrusion_axis,tuple((o.rect,o.centre) for o in body.cuts), name))
        if key not in mesh_names:
            points = body.vertices(local=True)
            if body.shape=="terrain":
                points = [struct.unpack("<3f",struct.pack("<3f",*p)) for p in points]
                body.check_plan(points,"glTF")
            positions, normals = [], []
            for i, j, k in body.faces():
                tri = points[i], points[j], points[k]
                positions.extend(tri)
                normals.extend([normal(*tri)]*3)
            attributes = {"POSITION": vectors(positions, True), "NORMAL": vectors(normals)}
            primitive = dict(attributes=attributes)
            if name:
                if name not in material_names:
                    material_names[name] = len(materials)
                    surface = {"metallicFactor": 0}
                    if style:
                        surface["baseColorFactor"] = style["color"]
                    materials.append(dict(name=name, pbrMetallicRoughness=surface))
                primitive["material"] = material_names[name]
            mesh_names[key] = len(meshes)
            meshes.append(dict(primitives=[primitive]))
        # Column-major local transform, then Z-up to glTF right-handed Y-up.
        matrix = []
        for x, y, z in (*body.axes, body.origin):
            matrix.extend((x, z, -y, 0.))
        matrix[-1] = 1.
        extras = {"elementId": body.id, "type": body.element["type"]}
        if style:
            extras.update(style["extras"])
        nodes.append(dict(name=body.id, mesh=mesh_names[key], matrix=matrix, extras=extras))

    doc = dict(asset={"version": "2.0", "generator": "Vouch"}, scene=0,
               scenes=[dict(nodes=list(range(len(nodes))))], nodes=nodes, meshes=meshes,
               accessors=accessors, bufferViews=views, buffers=[dict(byteLength=len(data))])
    if materials:
        doc["materials"] = materials

    def encode():
        return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()

    meta = encode()
    meta += b" " * (-len(meta) % 4)
    binary = (struct.pack("<4sII", b"glTF", 2, 28 + len(meta) + len(data))
              + struct.pack("<I4s", len(meta), b"JSON") + meta
              + struct.pack("<I4s", len(data), b"BIN\0") + data)
    doc["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
    return binary, encode()


def exchange_files(model: dict, formats=None) -> dict[str, bytes]:
    """Build one consistent set or raise before handing any data to the caller."""
    if isinstance(formats, str):
        formats = [formats]
    selected = set(DEFAULT_FORMATS if formats is None else formats)
    if not selected or selected.difference(FORMATS):
        raise ValueError("Select one or more of " + ", ".join(FORMATS))
    bodies = solids(model,allow_reference=selected=={"ifc"} or isinstance(model,dict) and bool(model.get("terrains")))
    mesh = [*bodies,*surfaces(model).values()] if selected!={"ifc"} else []
    count = sum(b.face_count for b in mesh)
    if count > MAX_MESH_TRIANGLES and selected != {"ifc"}:
        raise ValueError("Mesh exceeds 250,000 triangles. Select IFC only or fewer elements.")
    writers = {"ifc": lambda items: ifc_bytes(model, items), "obj": _obj, "stl": _stl, "dxf": mesh_dxf,
               "step": lambda items: step_bytes(model, items)}
    files = {"model."+ext: writer(bodies if ext in ("ifc","step") else mesh)
             for ext, writer in writers.items() if ext in selected}
    if selected.intersection(("glb", "gltf")):
        glb, gltf = _gltf(mesh)
        if "glb" in selected:
            files["model.glb"] = glb
        if "gltf" in selected:
            files["model.gltf"] = gltf
    return files


if __name__ == "__main__":
    from ._exchange_cli import main
    raise SystemExit(main())
