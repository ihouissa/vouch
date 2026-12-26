"""Explicit local file operations for CAD, BIM and structural review."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .exchange import (
    FORMATS, clashes, compare_models, coordination_files, edit_imported, engineering_files, exchange_files,
    federate, federate_grid, georeference, import_ifc, import_step, read_bcf, review_bcf, read_dxf, read_engineering, read_mesh,
    dwg_preview_files, inspect_dwg, layer_volumes, engineering_check, type_fields, edit_type, audit_bcf, import_ifc2x3,
    bridge_files,ifc4x3_bytes,road_files,alignment_point,alignment_files,terrain_files,terrain_survey,terrain_check,
    read_plan_dxf, extrude_dxf, plan_files, plate_files, shop_files, shop_check, read_dstv, dstv_files, dstv_check, linear_files,
    spatial_files, spatial_check, read_work_cost_ifc, work_cost_files,assembly_files,move_assembly,
    installation_at,installation_files,read_installation_ifc,laydown_files,laydown_at,audit_laydown,crane_files,crane_at,
    compare_progress,progress_files,read_progress_ifc,formwork_files,support_files,platform_files,platform_at,
    audit_measurements,measurement_files,pdf_vectors,
    audit_register,register_files,
    spatial_ifc_files,spatial_ifc_check,read_spatial_ifc,step_return_files,
)
from ._engineering_check import TRANSFER_FORMATS
from ._spatial_exchange import SPATIAL_FILES
from ._exchange_geometry import solids

_LIMIT = 64*1024*1024


def read(path):
    if not path.is_file():
        raise ValueError(f"Expected a local file at {path}")
    with path.open("rb") as stream:
        data = stream.read(_LIMIT+1)
    if len(data)>_LIMIT:
        raise ValueError("Input exceeds 64 MiB")
    return data


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def loads(data):
    result = json.loads(data,object_pairs_hook=_unique)
    json.dumps(result,allow_nan=False)
    return result


def model(path, *, partial=False):
    data = read(path)
    if data.lstrip().startswith(b"ISO-10303-21;"):
        # Content determines the dialect. Filenames have no modelling role.
        if b"AUTOMOTIVE_DESIGN" in data[:65536].upper().split(b"ENDSEC;")[0]:
            return import_step(data)
        return import_ifc(data,strict=not partial)
    result = loads(data)
    solids(result,allow_reference=True)
    return result


def _write(path, data):
    """Link the completed private temporary file. Never replace a prior result."""
    with NamedTemporaryFile(dir=path.parent) as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
        os.link(file.name,path)
    return {"file":str(path),"bytes":len(data),"sha256":sha256(data).hexdigest()}


def _folder(path, files):
    if path.exists() or path.is_symlink():
        raise ValueError("Choose a new exchange folder")
    with TemporaryDirectory(dir=path.parent) as temporary:
        folder = Path(temporary,"files")
        folder.mkdir(mode=0o700)
        hashes = {}
        for name,data in files.items():
            if Path(name).name != name:
                raise ValueError("Unsafe output name")
            hashes[name] = _write(folder/name,data)["sha256"]
        if path.exists() or path.is_symlink():
            raise ValueError("Output folder already exists")
        folder.rename(path)
    return {"folder":str(path),"files":hashes,"review_required":True}


def command(argv):
    parser = argparse.ArgumentParser(description="Vouch local exchange and coordination")
    commands = parser.add_subparsers(dest="command",required=True)

    def output(sub):
        sub.add_argument("-o","--output",type=Path,help="Save JSON to a new file")

    def source(name):
        sub = commands.add_parser(name)
        sub.add_argument("model",type=Path)
        return sub

    inspect = source("inspect")
    inspect.add_argument("--partial",action="store_true",help="Review supported IFC products or plan entities and list failures")
    meshes = ("obj","stl","glb","gltf","dxf-mesh")
    inspect.add_argument("--type",choices=["model","ifc2x3","dxf","dxf-plan","dwg","dstv","bcf","std","std-3d","space-gass","space-gass-3d","e2k","e2k-3d","s2k","s2k-3d","s2k-frame","structural-ifc","work-cost","installation","spatial-ifc",*meshes],
                         default="model")
    inspect.add_argument("--link-model",type=Path,help="Resolve BCF selections against this physical model")
    inspect.add_argument("--unit-m",type=float,help="Confirmed metres per unit in OBJ, STL or DXF")
    inspect.add_argument("--up-axis",choices=["y","z"],help="Confirmed vertical axis in OBJ or STL")
    inspect.add_argument("--editable",action="store_true",help="Convert mesh geometry to verified right prisms")
    inspect.add_argument("--require-z",action="store_true",help="Reject missing DXF elevations")
    inspect.add_argument("--expected-sha256",help="Check the retained work-cost, installation or spatial study IFC digest")
    output(inspect)
    plan = source("extrude-dxf")
    plan.add_argument("selection",type=Path,help="Selected contours and confirmed dimensions in JSON")
    plan.add_argument("--unit-m",type=float,help="Confirmed metres per drawing unit")
    output(plan)
    paper = source("pdf-vectors")
    output(paper)
    markup = source("pdf-measure")
    markup.add_argument("specification",type=Path,help="Vector IDs, printed scales and calibration controls")
    markup.add_argument("folder",type=Path)
    measure = source("audit-measures")
    measure.add_argument("specification",type=Path,help="Original PDF measurement specification")
    measure.add_argument("returned",type=Path,help="Returned measurement PDF")
    output(measure)
    for name in ("drawing-register","audit-register"):
        spec = commands.add_parser(name)
        spec.add_argument("inputs",type=Path,help="Folder of original drawing PDFs, CSV and XLSX template")
        spec.add_argument("specification",type=Path,help="Drawing history, header mapping and file digests")
        if name=="audit-register":
            spec.add_argument("returned",type=Path,help="Returned draft XLSX metadata")
            output(spec)
        else:
            spec.add_argument("folder",type=Path)
    areas = source("plan-dxf")
    areas.add_argument("folder",type=Path)
    areas.add_argument("ids",nargs="+",help="IDs of positive local Z extrusions")
    areas.add_argument("--source",required=True,help="Source for the model dimensions")
    plates = source("plate-layout")
    plates.add_argument("specification",type=Path,help="Plate selections, orientation and stock in JSON")
    plates.add_argument("folder",type=Path)
    for name in ("plate-shop","check-plate-shop"):
        shop = source(name)
        shop.add_argument("specification",type=Path,help="Review plate selection and stock JSON")
        shop.add_argument("--revision",required=True)
        if name=="plate-shop":
            shop.add_argument("folder",type=Path)
        else:
            shop.add_argument("file",type=Path)
            shop.add_argument("--mark",required=True)
            shop.add_argument("--detail",action="store_true",help="Compare a separate end detail")
            output(shop)
    linear = source("linear-stock")
    linear.add_argument("specification",type=Path,help="Selected members, saw loss, trims and stock in JSON")
    linear.add_argument("folder",type=Path)
    manage = source("work-cost")
    manage.add_argument("study",type=Path,help="Dated programme and optional unit rates in JSON")
    manage.add_argument("folder",type=Path)
    for name in ("installation","installation-at"):
        steps = source(name)
        steps.add_argument("study",type=Path,help="Assembly targets, dependencies, crew rates and work calendars")
        if name=="installation":
            steps.add_argument("folder",type=Path)
            steps.add_argument("--animation",action="store_true",help="Include the local milestone GIF")
        else:
            steps.add_argument("day",help="YYYY-MM-DD, at end of day")
            output(steps)
    progress = source("progress")
    progress.add_argument("observations",type=Path,help="Observed dates for the installation targets")
    progress.add_argument("folder",type=Path)
    form = source("formwork")
    form.add_argument("specification",type=Path,help="Host faces, temporary formers, panel dimensions and stock")
    form.add_argument("folder",type=Path)
    supports = source("supports")
    supports.add_argument("forms",type=Path,help="The original formwork specification")
    supports.add_argument("specification",type=Path,help="Explicit centres, limits and component lots")
    supports.add_argument("folder",type=Path)
    for name in ("access-platform","platform-at"):
        platform = source(name)
        platform.add_argument("specification",type=Path,help="Platform dimensions, component lots and route boxes")
        if name=="platform-at":
            platform.add_argument("route")
            platform.add_argument("segment",type=int)
            platform.add_argument("fraction",type=float)
        platform.add_argument("folder",type=Path)
    returned = source("check-progress")
    returned.add_argument("received",type=Path,help="Progress IFC for this baseline installation IFC")
    returned.add_argument("--expected-sha256",help="Pin an exact progress file")
    output(returned)
    compare_reports = source("compare-progress")
    compare_reports.add_argument("previous",type=Path,help="Earlier progress IFC")
    compare_reports.add_argument("current",type=Path,help="Later progress IFC")
    output(compare_reports)
    for name in ("laydown","laydown-at"):
        site = source(name)
        site.add_argument("study",type=Path,help="Site reservations and assembly delivery positions in JSON")
        if name=="laydown-at":
            site.add_argument("day",help="YYYY-MM-DD, at end of day")
        site.add_argument("folder",type=Path)
    compare_site = source("audit-laydown")
    compare_site.add_argument("previous",type=Path,help="Original site study")
    compare_site.add_argument("current",type=Path,help="Revised site study for the same installation IFC")
    compare_site.add_argument("day",help="YYYY-MM-DD, at end of day")
    compare_site.add_argument("--reviewed",type=Path,help="Optional reviewed BCF archive")
    output(compare_site)
    for name in ("crane-study","crane-at"):
        crane = source(name)
        crane.add_argument("layout",type=Path,help="Dated site study for the original installation IFC")
        crane.add_argument("study",type=Path,help="Alternative station bounds and trial assembly positions")
        if name=="crane-at":
            crane.add_argument("station")
            crane.add_argument("assembly")
            crane.add_argument("phase",choices=("lift","transfer","lower"))
            crane.add_argument("fraction",type=float,help="Position in the chosen straight segment, 0 to 1")
            crane.add_argument("--occupancy",choices=("previous","release"),required=True)
        crane.add_argument("folder",type=Path)
    for name in ("dstv","check-dstv"):
        steel = source(name)
        steel.add_argument("specification",type=Path,help="Plate selections, orientation and stock in JSON")
        steel.add_argument("job",type=Path,help="Drawing references and material data in JSON")
        if name=="dstv":
            steel.add_argument("folder",type=Path)
        else:
            steel.add_argument("files",type=Path,nargs="+",help="Returned NC1 files")
            output(steel)
    review = commands.add_parser("review-bcf")
    review.add_argument("archive",type=Path)
    review.add_argument("updates",type=Path,help="Topic IDs mapped to review fields in JSON")
    review.add_argument("destination",type=Path)
    review.add_argument("--author",required=True)
    review.add_argument("--modified-at",help="ISO 8601 review time with a timezone")
    review.add_argument("--expected-sha256",help="Reject a different source revision")
    review.add_argument("--link-model",type=Path,help="Check IFC project and element IDs before review")
    audit = source("audit-bcf")
    audit.add_argument("archive",type=Path,help="Reviewed issue file")
    audit.add_argument("reference",type=Path,help="Original three-file coordination folder")
    audit.add_argument("--expected-report-sha256",help="Original coordination.json digest")
    audit.add_argument("--split-map",type=Path,help="Checked one-to-many product replacements in JSON")
    audit.add_argument("--keep-ifc",action="store_true",help="Check the received IFC bytes without rewriting the model")
    output(audit)
    output(source("layer-volumes"))
    output(source("type-fields"))
    assemblies = source("assemblies")
    assemblies.add_argument("folder",type=Path)
    assemblies.add_argument("--groups",type=Path,help="Explicit assembly list for an ungrouped model")
    move = source("move-assembly")
    move.add_argument("assembly")
    move.add_argument("changes",help="New world placement as JSON with origin and/or axes")
    move.add_argument("--source",required=True)
    output(move)
    returned = source("step-return")
    returned.add_argument("original",type=Path,help="Original STEP emitted from the source IFC")
    returned.add_argument("proposed",type=Path,help="STEP containing one revised assembly placement")
    returned.add_argument("assembly",help="Assembly ID selected for a rigid move")
    returned.add_argument("folder",type=Path)
    returned.add_argument("--expected-sha256",required=True,help="Recorded SHA256 of the original IFC")
    returned.add_argument("--source",required=True,help="Reason or reference for this proposal")
    returned.add_argument("--coordinate",action="store_true",help="Include the revised check and any BCF issues")
    returned.add_argument("--created-at",help="Explicit timestamp for the coordination report")
    typed = source("edit-type")
    typed.add_argument("guid",help="Shared type GlobalId")
    typed.add_argument("changes",help="JSON object of replacement fields")
    typed.add_argument("--source",required=True)
    output(typed)
    preview = source("dwg-preview")
    preview.add_argument("folder",type=Path)
    convert = source("convert")
    convert.add_argument("format",choices=(*FORMATS,"ifc4x3"))
    convert.add_argument("destination",type=Path)
    bridge = source("civil-bridge")
    bridge.add_argument("folder",type=Path,help="New local folder for a bridge IFC4.3 review")
    bridge.add_argument("--bridge-type",help="Confirmed IFC bridge type, such as CABLE_STAYED")
    bridge.add_argument("--coordinate",action="store_true",help="Check solid clashes and include BCF issues")
    bridge.add_argument("--created-at",help="Explicit timestamp for the coordination report")
    road = source("civil-road")
    road.add_argument("specification",type=Path,help="Selected road and pavement course depths")
    road.add_argument("folder",type=Path,help="New local folder for an IFC4.3 pavement review")
    road.add_argument("--coordinate",action="store_true",help="Check solid clashes and include BCF issues")
    road.add_argument("--created-at",help="Explicit timestamp for the coordination report")
    station = source("station")
    station.add_argument("route",help="Alignment ID")
    station.add_argument("station",type=float,help="Horizontal distance along the route in metres")
    station.add_argument("--side",choices=("ahead","back"),default="ahead")
    station.add_argument("--offset-m",type=float,default=0.,help="Left offset in metres")
    station.add_argument("--grid",action="store_true",help="Include projected coordinates from the IFC map")
    output(station)
    route = source("route-files")
    route.add_argument("route",help="One alignment ID to extract")
    route.add_argument("folder",type=Path,help="New local folder for route IFC and station CSV")
    route.add_argument("--interval-m",type=float,required=True,help="Station interval in project metres")
    ground = source("civil-terrain")
    ground.add_argument("folder",type=Path,help="New local folder for a ground survey in IFC4.3")
    ground.add_argument("--terrain-id",default="ground")
    terrain = source("terrain-survey")
    terrain.add_argument("terrain_id")
    terrain.add_argument("--grid",action="store_true",help="Apply the declared map conversion")
    output(terrain)
    ground_check = source("terrain-check")
    ground_check.add_argument("terrain_id")
    ground_check.add_argument("ids",nargs="+",help="Physical product IDs")
    ground_check.add_argument("--criterion",type=Path,help="JSON with kind, minimum_m and source")
    ground_check.add_argument("--trace",action="store_true",help="Include all clipped face coordinates")
    output(ground_check)
    compare = source("compare")
    compare.add_argument("after",type=Path)
    compare.add_argument("--tolerance-m",type=float,default=1e-6)
    output(compare)
    for name in ("clashes","coordinate"):
        clash = source(name)
        clash.add_argument("--clearance-m",type=float,default=0.)
        clash.add_argument("--tolerance-m",type=float,default=0.)
        clash.add_argument("--cross-source-only",action="store_true")
        clash.add_argument("--include-spaces",action="store_true",help="Also screen nonphysical room volumes")
        clash.add_argument("--focus",nargs="+",help="Check pairs that involve a named product or assembly component")
        clash.add_argument("--exclude",nargs=2,action="append",default=[])
        if name=="clashes":
            output(clash)
        else:
            clash.add_argument("folder",type=Path)
            clash.add_argument("--author",default="Vouch")
            clash.add_argument("--created-at",help="Optional BCF date and timezone")
            clash.add_argument("--keep-ifc",action="store_true",help="Retain the original IFC file and hash")
    edit = source("edit")
    edit.add_argument("element")
    edit.add_argument("changes",help="JSON object of replacement fields")
    edit.add_argument("--source",required=True,help="Source for the correction")
    output(edit)
    geo = source("georeference")
    geo.add_argument("survey",type=Path)
    output(geo)
    for name in ("federate","federate-grid"):
        merge = commands.add_parser(name)
        if name=="federate":
            merge.add_argument("alignment",type=Path)
        else:
            merge.add_argument("reference",help="Source alias that defines the local frame")
        merge.add_argument("models",nargs="+",help="Named sources as alias=path")
        merge.add_argument("--project",default="federation")
        merge.add_argument("--shared-storeys",type=Path,help="Reviewed storeys with exact source IFC digests")
        output(merge)
    structural = source("structural")
    structural.add_argument("folder",type=Path)
    structural.add_argument("--supplementary",type=Path)
    structural.add_argument("--ifc-frame",help="Include the analytical IFC for this physical frame ID")
    structural.add_argument("--include-3d",action="store_true",help="Add the 3D grid of registered portal axes")
    check = source("check-structural")
    check.add_argument("received",type=Path)
    check.add_argument("--type",choices=TRANSFER_FORMATS,required=True)
    check.add_argument("--ifc-frame",help="Original frame ID for a structural IFC comparison")
    check.add_argument("--supplementary",type=Path)
    check.add_argument("--tolerance-m",type=float,default=1e-7)
    output(check)
    spatial = commands.add_parser("spatial")
    returned = commands.add_parser("check-spatial")
    for sub in (spatial,returned):
        sub.add_argument("study",type=Path,help="A complete spatial study request in JSON")
        sub.add_argument("--combination",help="A named combination for warehouse_space")
        sub.add_argument("--supplementary",type=Path)
    spatial.add_argument("folder",type=Path)
    returned.add_argument("received",type=Path)
    returned.add_argument("--type",choices=tuple(SPATIAL_FILES),required=True)
    returned.add_argument("--tolerance-m",type=float,default=1e-7)
    output(returned)
    frame = commands.add_parser("spatial-ifc")
    frame_review = commands.add_parser("check-spatial-ifc")
    for sub in (frame,frame_review):
        sub.add_argument("study",type=Path,help="A solved physical profile or warehouse request in JSON")
        sub.add_argument("--combination",help="Select one warehouse combination")
    frame.add_argument("folder",type=Path)
    frame_review.add_argument("received",type=Path)
    frame_review.add_argument("--tolerance-m",type=float,default=1e-7)
    output(frame_review)
    args = parser.parse_args(argv)
    if args.command == "inspect":
        if args.type not in ("dxf","dxf-plan","dxf-mesh","obj","stl") and args.unit_m is not None:
            raise ValueError("Explicit units apply to DXF, STL and OBJ only")
        if args.type not in ("dxf","dxf-plan") and args.require_z:
            raise ValueError("Explicit elevations apply to DXF only")
        if args.type not in ("obj","stl") and args.up_axis is not None:
            raise ValueError("Explicit up axis applies to OBJ and STL only")
        if args.type not in meshes and args.editable:
            raise ValueError("Editable conversion applies to mesh files only")
        if args.type not in ("model","ifc2x3","dxf-plan") and args.partial:
            raise ValueError("Partial review applies to IFC physical and DXF plan imports only")
        if args.type != "bcf" and args.link_model is not None:
            raise ValueError("Model linking applies to BCF only")
        if args.type not in ("work-cost","installation","spatial-ifc") and args.expected_sha256 is not None:
            raise ValueError("Expected study hashes apply to work-cost, installation and spatial IFC inspection only")
        if args.type == "model":
            value = model(args.model,partial=args.partial)
        elif args.type == "ifc2x3":
            value = import_ifc2x3(read(args.model),strict=not args.partial)
        elif args.type == "dxf":
            value = read_dxf(read(args.model),unit_m=args.unit_m,require_z=args.require_z)
        elif args.type == "dxf-plan":
            value = read_plan_dxf(read(args.model),unit_m=args.unit_m,require_z=args.require_z,strict=not args.partial)
        elif args.type == "dwg":
            value = inspect_dwg(read(args.model))
        elif args.type == "dstv":
            value = read_dstv(read(args.model))
        elif args.type == "work-cost":
            value = read_work_cost_ifc(read(args.model),expected_sha256=args.expected_sha256)
        elif args.type == "installation":
            value = read_installation_ifc(read(args.model),expected_sha256=args.expected_sha256)
        elif args.type=="spatial-ifc":
            value = read_spatial_ifc(read(args.model),expected_sha256=args.expected_sha256)
        elif args.type == "bcf":
            value = read_bcf(read(args.model),model(args.link_model) if args.link_model is not None else None)
        elif args.type in meshes:
            fmt = "dxf" if args.type=="dxf-mesh" else args.type
            value = read_mesh(read(args.model),fmt,unit_m=args.unit_m,up_axis=args.up_axis,editable=args.editable)
        else:
            value = read_engineering(read(args.model),args.type)
    elif args.command == "extrude-dxf":
        value = extrude_dxf(read(args.model),loads(read(args.selection)),unit_m=args.unit_m)
    elif args.command == "plan-dxf":
        return _folder(args.folder,plan_files(model(args.model),args.ids,source=args.source))
    elif args.command == "plate-layout":
        files = plate_files(model(args.model),loads(read(args.specification)))
        report = loads(files["layout.json"])
        return dict(_folder(args.folder,files),complete_selection=report["complete_selection"],
                    unselected_plates=report["unselected_plates"],unplaced=report["unplaced"])
    elif args.command in ("plate-shop","check-plate-shop"):
        params = (model(args.model),loads(read(args.specification)))
        if args.command=="plate-shop":
            files = shop_files(*params,revision=args.revision)
            report = loads(files["shop-index.json"])
            return dict(_folder(args.folder,files),counts=report["counts"],issue_allowed=False)
        value = shop_check(*params,read(args.file),revision=args.revision,mark=args.mark,detail=args.detail)
    elif args.command in ("dstv","check-dstv"):
        params = (model(args.model),loads(read(args.specification)),loads(read(args.job)))
        if args.command=="dstv":
            return _folder(args.folder,dstv_files(*params))
        files = {}
        remaining = _LIMIT
        for path in args.files:
            if str(path) in files or len(files)>=1000:
                raise ValueError("Duplicate or excess DSTV file")
            data = read(path)
            remaining -= len(data)
            if len(data)>1024*1024 or remaining<0:
                raise ValueError("DSTV returns allow 1 MiB per piece and 64 MiB total")
            files[str(path)] = data
        value = dstv_check(files,*params)
    elif args.command == "linear-stock":
        files = linear_files(model(args.model),loads(read(args.specification)))
        report = loads(files["allocation.json"])
        return dict(_folder(args.folder,files),complete_selection=report["complete_selection"],
                    unselected_candidates=report["unselected_candidates"],unplaced=report["unplaced"],
                    search_complete=report["search_complete"])
    elif args.command in ("crane-study","crane-at"):
        params = read(args.model),loads(read(args.layout)),loads(read(args.study))
        if args.command=="crane-study":
            files = crane_files(*params)
            state = loads(files["crane-study.json"])
            fields = {"stations":state["summary"],"selected_moves":state["selected_moves"]}
        else:
            files = crane_at(*params,args.station,args.assembly,args.phase,args.fraction,occupancy=args.occupancy)
            state = loads(files["crane-pose.json"])
            fields = {"issues":state["issues"],"radius_m":state["radius_m"]}
        return dict(_folder(args.folder,files),**fields,issue_allowed=False,scope=state["scope"])
    elif args.command == "work-cost":
        data = work_cost_files(model(args.model),loads(read(args.study)))
        report = loads(data["work-cost-check.json"])
        return dict(_folder(args.folder,data),finish=report["finish"],currency=report["currency"],
                    total=report["total"],unpriced=report["unpriced"])
    elif args.command=="progress":
        files = progress_files(read(args.model),loads(read(args.observations)))
        info = loads(files["progress.json"])
        return dict(_folder(args.folder,files),status_time=info["status_time"],totals=info["totals"],
                    exceptions=len(info["exceptions"]),issue_allowed=False)
    elif args.command=="pdf-vectors":
        value = pdf_vectors(read(args.model))
    elif args.command=="pdf-measure":
        files = measurement_files(read(args.model),loads(read(args.specification)))
        info = loads(files["measurements.json"])
        return dict(_folder(args.folder,files),calibrations=len(info["calibrations"]),
                    marks=len(info["marks"]),scope=info["scope"],issue_allowed=False)
    elif args.command=="audit-measures":
        value = audit_measurements(read(args.model),loads(read(args.specification)),read(args.returned))
    elif args.command in ("drawing-register","audit-register"):
        from ._document_register import load_inputs
        spec = loads(read(args.specification))
        inputs = load_inputs(args.inputs,spec)
        if args.command=="audit-register":
            value = audit_register(inputs,spec,read(args.returned))
        else:
            files = register_files(inputs,spec)
            info = loads(files["register.json"])
            return dict(_folder(args.folder,files),**info["summary"],scope=info["scope"],
                        issue_allowed=False,transmitted=False)
    elif args.command=="formwork":
        files = formwork_files(read(args.model),loads(read(args.specification)))
        info = loads(files["formwork.json"])
        return dict(_folder(args.folder,files),**info["summary"],scope=info["scope"],issue_allowed=False)
    elif args.command=="supports":
        files = support_files(read(args.model),loads(read(args.forms)),loads(read(args.specification)))
        info = loads(files["supports.json"])
        return dict(_folder(args.folder,files),**info["summary"],scope=info["scope"],
                    form_summary=info["form_summary"],issue_allowed=False)
    elif args.command=="access-platform":
        files = platform_files(read(args.model),loads(read(args.specification)))
        info = loads(files["platform.json"])
        return dict(_folder(args.folder,files),**info["summary"],scope=info["scope"],issue_allowed=False,
                    route_intervals=len(info["route_bounds"]),open_ends=sum(
                        e["open"] for e in info["systems"][0]["edge_register"]))
    elif args.command=="platform-at":
        files = platform_at(read(args.model),loads(read(args.specification)),args.route,args.segment,args.fraction)
        info = loads(files["platform-pose.json"])
        return dict(_folder(args.folder,files),**{k:info[k] for k in
            ("route","segment","fraction","issues","candidates","issue_allowed","unallocated","scope")})
    elif args.command=="check-progress":
        value = read_progress_ifc(read(args.model),read(args.received),expected_sha256=args.expected_sha256)
    elif args.command=="compare-progress":
        value = compare_progress(read(args.model),read(args.previous),read(args.current))
    elif args.command=="installation":
        data = installation_files(model(args.model),loads(read(args.study)),animation=args.animation)
        report = loads(data["installation-check.json"])
        return dict(_folder(args.folder,data),**{k:report[k] for k in
                    ("start","finish","tasks","milestones","products","peak_pending_links","issue_allowed")})
    elif args.command=="installation-at":
        value = installation_at(model(args.model),loads(read(args.study)),args.day)
    elif args.command in ("laydown","laydown-at"):
        installation,study = read(args.model),loads(read(args.study))
        if args.command=="laydown":
            data = laydown_files(installation,study)
            report = loads(data["site-check.json"])
            fields = {k:report[k] for k in ("states","deliveries","reservations","conflict_intervals","days_with_conflicts")}
        else:
            data = laydown_at(installation,study,args.day)
            state = loads(data["site-state.json"])
            fields = dict(day=args.day,stored=state["stored_products"],installed=state["visible_products"],
                          conflicts=len(state["issues"]))
        return dict(_folder(args.folder,data),**fields,issue_allowed=False)
    elif args.command=="audit-laydown":
        value = audit_laydown(read(args.model),loads(read(args.previous)),loads(read(args.current)),args.day,
                              reviewed=read(args.reviewed) if args.reviewed else None)
    elif args.command == "review-bcf":
        revised = review_bcf(read(args.archive),loads(read(args.updates)),author=args.author,modified_at=args.modified_at,
                             expected_sha256=args.expected_sha256,model=model(args.link_model) if args.link_model else None)
        return _write(args.destination,revised)
    elif args.command == "audit-bcf":
        files = {name:read(args.reference/name) for name in ("model.ifc","coordination.json","issues.bcf")}
        splits = loads(read(args.split_map)) if args.split_map else None
        if args.split_map and not isinstance(splits,dict):
            raise ValueError("Expected a split review object")
        value = audit_bcf(read(args.archive),read(args.model) if args.keep_ifc else model(args.model),files,
                          expected_report_sha256=args.expected_report_sha256,split_map=splits)
    elif args.command=="assemblies":
        groups = loads(read(args.groups)) if args.groups else None
        if args.groups and not isinstance(groups,list):
            raise ValueError("Expected an assembly list")
        return _folder(args.folder,assembly_files(model(args.model),groups))
    elif args.command=="move-assembly":
        value = move_assembly(model(args.model),args.assembly,loads(args.changes),args.source)
    elif args.command=="step-return":
        files = step_return_files(read(args.model),read(args.original),read(args.proposed),args.assembly,
                                  source=args.source,expected_sha256=args.expected_sha256,
                                  coordinate=args.coordinate,created_at=args.created_at)
        report = loads(files["step-return.json"])
        return dict(_folder(args.folder,files),issue_allowed=False,moved_products=len(report["move"]["elements"]),
                    new_pairs=len(report["coordination"]["added_pairs"]),
                    external_connections=len(report["move"]["external_connections"]))
    elif args.command == "type-fields":
        value = type_fields(model(args.model))
    elif args.command == "edit-type":
        value = edit_type(model(args.model),args.guid,loads(args.changes),args.source)
    elif args.command == "layer-volumes":
        value = layer_volumes(model(args.model))
    elif args.command == "dwg-preview":
        return _folder(args.folder,dwg_preview_files(read(args.model)))
    elif args.command == "civil-bridge":
        return _folder(args.folder,bridge_files(loads(read(args.model)),predefined_type=args.bridge_type,
                                               coordinate=args.coordinate,created_at=args.created_at))
    elif args.command == "civil-road":
        return _folder(args.folder,road_files(loads(read(args.model)),loads(read(args.specification)),
                                             coordinate=args.coordinate,created_at=args.created_at))
    elif args.command == "station":
        value = alignment_point(model(args.model),args.route,args.station,offset_m=args.offset_m,side=args.side,grid=args.grid)
    elif args.command == "route-files":
        return _folder(args.folder,alignment_files(model(args.model),args.route,interval_m=args.interval_m))
    elif args.command == "civil-terrain":
        from ._ifc_terrain_files import survey_only
        from .civil_survey import load_surveys
        request,receipts = load_surveys(survey_only(loads(read(args.model))),args.model.parent)
        return _folder(args.folder,terrain_files(request,terrain_id=args.terrain_id,receipts=receipts))
    elif args.command == "terrain-survey":
        value = terrain_survey(model(args.model),args.terrain_id,grid=args.grid)
    elif args.command == "terrain-check":
        criterion = loads(read(args.criterion)) if args.criterion else None
        value = terrain_check(model(args.model),args.terrain_id,args.ids,criterion=criterion,trace=args.trace)
    elif args.command == "convert":
        if args.format=="ifc4x3":
            return _write(args.destination,ifc4x3_bytes(model(args.model)))
        files = exchange_files(model(args.model),args.format)
        return _write(args.destination,files["model."+args.format])
    elif args.command == "compare":
        value = compare_models(model(args.model),model(args.after),tolerance_m=args.tolerance_m)
    elif args.command in ("clashes","coordinate"):
        settings = dict(tolerance_m=args.tolerance_m,clearance_m=args.clearance_m,
                        cross_source_only=args.cross_source_only,exclude=args.exclude,include_spaces=args.include_spaces,
                        focus=args.focus)
        if args.command=="coordinate":
            data = read(args.model) if args.keep_ifc else model(args.model)
            files = coordination_files(data,author=args.author,created_at=args.created_at,**settings)
            return _folder(args.folder,files)
        value = clashes(model(args.model),**settings)
    elif args.command == "edit":
        value = edit_imported(model(args.model),args.element,loads(args.changes),args.source)
    elif args.command == "georeference":
        value = georeference(model(args.model),loads(read(args.survey)))
    elif args.command in ("federate","federate-grid"):
        models = {}
        shared = loads(read(args.shared_storeys)) if args.shared_storeys else None
        if args.shared_storeys and not isinstance(shared,list):
            raise ValueError("Expected a list of reviewed storeys")
        for entry in args.models:
            name,sep,path = entry.partition("=")
            if not sep or name in models:
                raise ValueError("Use distinct source names as alias=path")
            models[name] = import_ifc(read(Path(path))) if args.shared_storeys else model(Path(path))
        if args.command=="federate":
            value = federate(models,loads(read(args.alignment)),project_id=args.project,shared_storeys=shared)
        else:
            value = federate_grid(models,args.reference,project_id=args.project,shared_storeys=shared)
    elif args.command == "check-structural":
        settings = loads(read(args.supplementary)) if args.supplementary else None
        value = engineering_check(model(args.model),read(args.received),args.type,
                                  supplementary=settings,ifc_frame=args.ifc_frame,tolerance_m=args.tolerance_m)
    elif args.command=="spatial-ifc":
        files = spatial_ifc_files(loads(read(args.study)),combination=args.combination)
        return dict(_folder(args.folder,files),**loads(files["frame-check.json"])["counts"],issue_allowed=False)
    elif args.command=="check-spatial-ifc":
        value = spatial_ifc_check(loads(read(args.study)),read(args.received),combination=args.combination,
                                  tolerance_m=args.tolerance_m)
    elif args.command in ("spatial","check-spatial"):
        study = loads(read(args.study))
        settings = loads(read(args.supplementary)) if args.supplementary else None
        if args.command=="spatial":
            return _folder(args.folder,spatial_files(study,settings,combination=args.combination))
        value = spatial_check(study,read(args.received),args.type,combination=args.combination,
                              supplementary=settings,tolerance_m=args.tolerance_m)
    elif args.command == "structural":
        settings = loads(read(args.supplementary)) if args.supplementary else None
        return _folder(args.folder,engineering_files(model(args.model),settings,ifc_frame=args.ifc_frame,
                                                    include_3d=args.include_3d))
    if args.output:
        return _write(args.output,json.dumps(value,sort_keys=True,allow_nan=False).encode())
    return value


def main():
    try:
        print(json.dumps(command(sys.argv[1:]),indent=2,sort_keys=True,allow_nan=False))
    except ModuleNotFoundError as error:
        print(f"Missing {error.name}. Install the Python requirements",file=sys.stderr)
        return 2
    except (OSError,ValueError,TypeError,OverflowError,RecursionError) as error:
        print(str(error),file=sys.stderr)
        return 2
    return 0
