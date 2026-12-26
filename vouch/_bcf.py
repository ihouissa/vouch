"""BCF 2.1 file exchange for local coordination review. No external references opened."""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from math import hypot
import re
import struct
from uuid import NAMESPACE_URL, UUID, uuid5
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED
import zlib

from ._coordination import clashes
from ._exchange_geometry import dot, number, solids, transform, vector
from ._exchange_png import validate_png
from ._ifc import ifc_bytes
from ._ifc_import import import_ifc

_TOPIC_LIMIT = 500
_ID = re.compile(r"[0-3][a-zA-Z0-9_$]{21}")
_PATH = re.compile(r"([0-9a-fA-F-]{36})/(markup\.bcf|viewpoint\.bcfv|snapshot\.png)")
_TOPIC_FIELDS = ("ReferenceLink","Title","Priority","Index","Labels","CreationDate","CreationAuthor",
                 "ModifiedDate","ModifiedAuthor","DueDate","AssignedTo","Stage","Description",
                 "BimSnippet","DocumentReference","RelatedTopic")
_METADATA = {"priority":"Priority","due_date":"DueDate","assigned_to":"AssignedTo","stage":"Stage"}
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
                   r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))")


def _stamp(value):
    if not isinstance(value,str) or not _DATE.fullmatch(value):
        raise ValueError("Supply an ISO 8601 timestamp with an explicit timezone")
    dt = datetime.fromisoformat(value)
    try:
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00","Z")
    except OverflowError as error:
        raise ValueError("BCF review date outside the supported UTC range") from error


def _element(parent,tag,text):
    if not isinstance(text,str) or not text or any(not c.isprintable() and c not in "\t\n\r" for c in text):
        raise ValueError(f"Invalid BCF {tag}")
    ET.SubElement(parent,tag).text = text


def _xml(root):
    return ET.tostring(root,"utf-8",xml_declaration=True)


def _topic(issue,project_guid,author,created,ifc_filename):
    doc = ET.Element("Markup")
    header = ET.SubElement(doc,"Header")
    source = ET.SubElement(header,"File",IfcProject=project_guid,isExternal="true")
    _element(source,"Filename",ifc_filename)
    topic = ET.SubElement(doc,"Topic",Guid=issue["bcf_topic"],TopicType="Clash",TopicStatus="Open")
    a,b = issue["elements"]
    _element(topic,"Title",f"{issue['kind'].capitalize()} between {a} and {b}")
    _element(topic,"Labels",issue["kind"])
    _element(topic,"CreationDate",created)
    _element(topic,"CreationAuthor",author)
    detail = f"Projected overlap {issue['depth_m']*1000:.6g} mm."
    if issue["gap_m"] is not None:
        detail = f"Measured gap {issue['gap_m']*1000:.6g} mm."
    if issue["mesh_uncertainty_m"]:
        detail += f" Mesh uncertainty {issue['mesh_uncertainty_m']*1000:.6g} mm."
    _element(topic,"Description",detail+" Review the geometry and intended connections before acceptance.")
    view = ET.SubElement(doc,"Viewpoints",Guid=issue["bcf_view"])
    _element(view,"Viewpoint","viewpoint.bcfv")
    _element(view,"Snapshot","snapshot.png")
    return _xml(doc)


def _viewpoint(issue,bodies):
    from PIL import Image
    from .playback import Camera

    shown = [bodies[key] for key in issue["elements"]]
    camera = Camera(shown,width=480,height=360)
    for body in shown:
        camera.render(body)
    image = Image.fromarray(camera.pixels[::-1].copy())
    snapshot = BytesIO()
    image.save(snapshot,format="PNG")
    axes = tuple(tuple(float(t) for t in col) for col in zip(*camera.rotation))
    right,up,eye = axes
    size = float(camera.height/camera.scale)
    x,y,z = map(float,camera.center)
    # Match the same projection and vertical offset used for the PNG.
    position = transform((0.,0.,0.),(right,up,eye),(x,y+7/camera.scale,z+4*size))

    view = ET.Element("VisualizationInfo",Guid=issue["bcf_view"])
    components = ET.SubElement(view,"Components")
    selected = ET.SubElement(components,"Selection")
    visible = ET.SubElement(components,"Visibility",DefaultVisibility="false")
    exceptions = ET.SubElement(visible,"Exceptions")
    for uid,guid in zip(issue["elements"],issue["ifc_guids"]):
        for section in (selected,exceptions):
            ref = ET.SubElement(section,"Component",IfcGuid=guid)
            _element(ref,"OriginatingSystem","Vouch")
            _element(ref,"AuthoringToolId",uid)
    ortho = ET.SubElement(view,"OrthogonalCamera")
    for name,vec in (("CameraViewPoint",position),("CameraDirection",[-v for v in eye]),("CameraUpVector",up)):
        node = ET.SubElement(ortho,name)
        for axis,value in zip("XYZ",vec):
            _element(node,axis,f"{value:.16g}")
    _element(ortho,"ViewToWorldScale",f"{size:.16g}")
    return _xml(view),snapshot.getvalue()


def _physical_ids(physical):
    return physical["ifc_project_guid"],{e["id"]:e["ifc_guid"] for e in physical["elements"]}


def _ids(data):
    # Resolve the actual IFC references, including retained foreign GlobalIds.
    return _physical_ids(import_ifc(data))


def coordination_files(model,*,author="Vouch",created_at=None,ifc_filename="model.ifc",**checks):
    """An IFC byte stream pins the original file. A model dictionary produces a new IFC."""
    source = model if isinstance(model,bytes) else None
    if source is not None:
        model = import_ifc(source)
    if (not isinstance(ifc_filename,str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,250}\.[Ii][Ff][Cc]",ifc_filename)
            or ".." in ifc_filename):
        raise ValueError("Expected a plain IFC filename in the BCF header")
    if not isinstance(author,str) or not author.strip() or len(author)>255:
        raise ValueError("Invalid BCF author")
    created = _stamp(created_at if created_at is not None else datetime.now(timezone.utc).isoformat())
    if any(type(checks.get(key,False))!=bool for key in ("include_spaces","cross_source_only")):
        raise ValueError("Expected Boolean BCF checks")
    report = clashes(model,**checks)
    if len(report["issues"])>_TOPIC_LIMIT:
        raise ValueError("Select a smaller coordination zone before creating snapshots")
    files = {"model.ifc":source if source is not None else ifc_bytes(model)}
    if source is not None:
        project,refs = _physical_ids(model)
    else:
        project,refs = _ids(files["model.ifc"])
    report.update(ifc_project=project,ifc_sha256=sha256(files["model.ifc"]).hexdigest(),
                  created_at=created,author=author,include_spaces=checks.get("include_spaces",False))
    if report["cross_source_only"]:
        report["source_models"] = {e["id"]:e["source_model"] for e in model["elements"]}
    if report["issues"]:
        bodies = {b.id:b for b in solids(model)}
        out = BytesIO()
        with ZipFile(out,"w") as archive:
            def write(path,data):
                archive.writestr(ZipInfo(path),data,compress_type=ZIP_DEFLATED)
            version = ET.Element("Version",VersionId="2.1")
            _element(version,"DetailedVersion","2.1")
            write("bcf.version",_xml(version))
            for issue in report["issues"]:
                guids = [refs[key] for key in issue["elements"]]
                key = json.dumps(["proven",project,*sorted(guids)])
                topic = uuid5(NAMESPACE_URL,key)
                view = uuid5(topic,"orthogonal")
                issue.update(ifc_guids=guids,bcf_topic=str(topic),bcf_view=str(view))
                xml,png = _viewpoint(issue,bodies)
                write(f"{topic}/markup.bcf",_topic(issue,project,author,created,ifc_filename))
                write(f"{topic}/viewpoint.bcfv",xml)
                write(f"{topic}/snapshot.png",png)
        files["issues.bcf"] = out.getvalue()
        report["bcf_sha256"] = sha256(files["issues.bcf"]).hexdigest()
    files["coordination.json"] = json.dumps(report,indent=2,sort_keys=True,allow_nan=False).encode()
    return files


def _document(data,tag):
    text = data.decode("utf-8")
    if "<!" in text or "\0" in text:
        raise ValueError("BCF XML declarations, embedded data and entities are restricted")
    root = ET.fromstring(text)
    if root.tag!=tag or sum(1 for _ in root.iter())>4096:
        raise ValueError(f"Expected a bounded BCF {tag} document")
    pending = [(root,1)]
    while pending:
        node,depth = pending.pop()
        if depth>32:
            raise ValueError("Excessive BCF nesting")
        pending.extend((child,depth+1) for child in node)
    return root


def _required(root,tag):
    matches = root.findall(tag)
    if len(matches)!=1:
        raise ValueError(f"Expected one BCF {tag}")
    return matches[0]


def _value(root,tag):
    node = _required(root,tag)
    text = node.text
    if len(node) or not text or not text.strip():
        raise ValueError(f"Empty BCF {tag}")
    return text


def _optional(root,tag):
    return _value(root,tag) if root.find(tag) is not None else None


def _optional_time(root,tag):
    raw = _optional(root,tag)
    return _stamp(raw) if raw else None


def _uuid(value):
    if not isinstance(value,str) or str(UUID(value))!=value.lower():
        raise ValueError("Invalid BCF identifier")
    return value


def _text_field(value,limit=255):
    if (not isinstance(value,str) or not value.strip() or len(value)>limit
            or any(not c.isprintable() and (limit<=255 or c not in "\t\n\r") for c in value)):
        raise ValueError("Expected nonempty bounded BCF review text")
    return value.replace("\r\n","\n").replace("\r","\n")


def _comment(item,view):
    ref = _required(item,"Viewpoint").get("Guid") if item.find("Viewpoint") is not None else None
    if item.find("Viewpoint") is not None and ref!=view:
        raise ValueError("Comment references an unknown BCF viewpoint")
    return dict(guid=_uuid(item.get("Guid")),author=_value(item,"Author"),date=_stamp(_value(item,"Date")),
                text=_value(item,"Comment"),viewpoint=ref,modified_at=_optional_time(item,"ModifiedDate"),
                modified_by=_optional(item,"ModifiedAuthor"))


def _set_topic_value(topic,key,value):
    """Preserve markup.xsd sequence order, including all repeated labels."""
    current = topic.find(key)
    if current is not None:
        if value is not None:
            current.text = value
        else:
            topic.remove(current)
    elif value is not None:
        field = ET.Element(key)
        field.text = value
        rank = _TOPIC_FIELDS.index(key)
        index = next((i for i,e in enumerate(topic) if _TOPIC_FIELDS.index(e.tag)>rank),len(topic))
        topic.insert(index,field)


def _guid(value):
    if not isinstance(value,str) or not _ID.fullmatch(value):
        raise ValueError("Invalid IFC reference in BCF")
    return value


def _camera(info):
    node = _required(info,"OrthogonalCamera")
    def direction(tag):
        return vector([float(_value(node,tag+"/"+key)) for key in "XYZ"])
    eye,up = direction("CameraDirection"),direction("CameraUpVector")
    size = number(float(_value(node,"ViewToWorldScale")))
    if (size<=0 or abs(hypot(*eye)-1)>1e-6 or abs(hypot(*up)-1)>1e-6 or abs(dot(eye,up))>1e-6):
        raise ValueError("Invalid orthogonal camera axes or scale")
    return dict(position_m=direction("CameraViewPoint"),direction=eye,up=up,scale_m=size)


def _read_topic(archive,uid,project,lookup):
    directory = uid+"/"
    root = _document(archive.read(directory+"markup.bcf"),"Markup")
    topic = _required(root,"Topic")
    if topic.get("Guid")!=uid:
        raise ValueError("Topic identity conflicts with its folder")
    linked = _required(root,"Header/File")
    source = _guid(linked.get("IfcProject"))
    if project and project!=source:
        raise ValueError("BCF references a different IFC project")
    ref = _required(root,"Viewpoints")
    if _value(ref,"Viewpoint")!="viewpoint.bcfv" or _value(ref,"Snapshot")!="snapshot.png":
        raise ValueError("Expected one local viewpoint and snapshot")
    viewpoint = archive.read(directory+"viewpoint.bcfv")
    info = _document(viewpoint,"VisualizationInfo")
    if _uuid(ref.get("Guid"))!=info.get("Guid"):
        raise ValueError("Viewpoint identity mismatch")
    if info.find("Bitmap") is not None:
        raise ValueError("Unsupported BCF viewpoint bitmap")
    components = [_guid(node.get("IfcGuid")) for node in info.findall("Components/Selection/Component")]
    if len(components)!=2 or len(set(components))!=2:
        raise ValueError("Expected two distinct selected components")
    if lookup is not None and not set(components)<=lookup.keys():
        raise ValueError("BCF selected an unknown IFC product")
    png = archive.read(directory+"snapshot.png")
    width,height,_ = validate_png(png)
    comments = [_comment(c,ref.attrib["Guid"]) for c in root.findall("Comment")]
    metadata = {k:_optional(topic,v) for k,v in _METADATA.items()}
    if metadata["due_date"]:
        metadata["due_date"] = _stamp(metadata["due_date"])
    return dict(topic=uid,ifc_project=source,viewpoint=ref.attrib["Guid"],title=_value(topic,"Title"),
                ifc_filename=_optional(linked,"Filename"),topic_type=topic.get("TopicType"),
                labels=[l.text for l in topic.findall("Labels")],status=topic.get("TopicStatus"),
                author=_value(topic,"CreationAuthor"),modified_by=_optional(topic,"ModifiedAuthor"),
                modified_at=_optional_time(topic,"ModifiedDate"),created_at=_stamp(_value(topic,"CreationDate")),
                description=_optional(topic,"Description"),snapshot_size=[width,height],
                ifc_guids=components,elements=[lookup[g] for g in components] if lookup is not None else None,
                camera=_camera(info),snapshot_sha256=sha256(png).hexdigest(),comments=comments,
                viewpoint_sha256=sha256(viewpoint).hexdigest(),**metadata)


def read_bcf(data,model=None):
    """Inspect a BCF 2.1 pair review in memory. Never extract or open links."""
    if not isinstance(data,bytes) or not 0<len(data)<=64*1024*1024:
        raise ValueError("Expected a BCF up to 64 MiB")
    project,lookup = None,None
    if model is not None:
        project,ids = _ids(ifc_bytes(model))
        lookup = {v:k for k,v in ids.items()}
    try:
        with ZipFile(BytesIO(data)) as archive:
            files = archive.infolist()
            if (len(files)>1+_TOPIC_LIMIT*3 or sum(e.file_size for e in files)>128*1024*1024
                    or len({e.filename for e in files})!=len(files)):
                raise ValueError("Excessive BCF contents or repeated archive paths")
            ids = set()
            for e in files:
                if (e.orig_filename!=e.filename or e.file_size>512*1024 or e.flag_bits&1
                        or e.compress_type not in (ZIP_DEFLATED,ZIP_STORED)):
                    raise ValueError("Unsupported BCF archive entry")
                if e.filename!="bcf.version":
                    match = _PATH.fullmatch(e.filename)
                    if not match or str(UUID(match[1]))!=match[1].lower():
                        raise ValueError("Unsupported BCF path")
                    ids.add(match[1])
            version = _document(archive.read("bcf.version"),"Version")
            if version.get("VersionId")!="2.1" or not ids:
                raise ValueError("Expected BCF 2.1 with at least one topic")
            topics = [_read_topic(archive,uid,project,lookup) for uid in sorted(ids)]
            identities = set()
            for topic in topics:
                for item in [topic["topic"],topic["viewpoint"],*(c["guid"] for c in topic["comments"])]:
                    if item.lower() in identities:
                        raise ValueError("Duplicate BCF identifier")
                    identities.add(item.lower())
            return dict(version="2.1",topics=topics,source_sha256=sha256(data).hexdigest(),
                        review_required=True,issue_allowed=False)
    except (BadZipFile,KeyError,ET.ParseError,TypeError,struct.error,zlib.error,OverflowError) as error:
        raise ValueError(f"Invalid BCF content: {error}") from error


def _update_markup(data,original,updates,author,stamp):
    if (not isinstance(updates,dict) or not updates or
            set(updates).difference({"status","comment",*_METADATA})):
        raise ValueError("Expected a status, comment or supported topic fields")
    previous = [original["created_at"],original["modified_at"]]
    for c in original["comments"]:
        previous.extend((c["date"],c["modified_at"]))
    if datetime.fromisoformat(stamp)<max(datetime.fromisoformat(t) for t in previous if t):
        raise ValueError("The review time predates the existing topic or comment")
    root = _document(data,"Markup")
    expected = ["Header","Topic"]+["Comment"]*len(original["comments"])+["Viewpoints"]
    if [e.tag for e in root]!=expected:
        raise ValueError("Unexpected BCF child or comment sequence")
    topic = _required(root,"Topic")
    sequence = [_TOPIC_FIELDS.index(e.tag) for e in topic]
    if sequence!=sorted(sequence) or any(e.tag in ("BimSnippet","DocumentReference") for e in topic):
        raise ValueError("Unsupported BCF topic sequence or attachment")
    changed = False
    if "status" in updates:
        status = _text_field(updates["status"])
        changed = status!=original["status"]
        topic.set("TopicStatus",status)
    for key,tag in _METADATA.items():
        if key in updates:
            value = updates[key]
            if value is not None:
                value = _stamp(value) if key=="due_date" else _text_field(value)
            changed |= original[key]!=value
            _set_topic_value(topic,tag,value)
    if "comment" in updates:
        text = _text_field(updates["comment"],16384)
        uid = str(uuid5(UUID(original["topic"]),json.dumps(["comment",author,stamp,text])))
        if any(c["guid"].lower()==uid for c in original["comments"]):
            raise ValueError("Repeated BCF comment")
        entry = ET.Element("Comment",Guid=uid)
        _element(entry,"Date",stamp)
        _element(entry,"Author",author)
        _element(entry,"Comment",text)
        ET.SubElement(entry,"Viewpoint",Guid=original["viewpoint"])
        root.insert(len(root)-1,entry)
    elif not changed:
        raise ValueError("This BCF review does not change the topic")
    _set_topic_value(topic,"ModifiedDate",stamp)
    _set_topic_value(topic,"ModifiedAuthor",author)
    return _xml(root)


def review_bcf(data,updates,*,author,modified_at=None,model=None,expected_sha256=None):
    """Append immutable comments and issue metadata to a new local BCF archive."""
    author = _text_field(author)
    stamp = _stamp(modified_at if modified_at is not None else datetime.now(timezone.utc).isoformat())
    report = read_bcf(data,model)
    if expected_sha256 is not None and expected_sha256!=report["source_sha256"]:
        raise ValueError("Stale BCF file. The source digest differs from the review copy.")
    topics = {t["topic"]:t for t in report["topics"]}
    if not isinstance(updates,dict) or not updates or updates.keys()-topics.keys():
        raise ValueError("Select existing BCF topic IDs for review")
    out = BytesIO()
    with ZipFile(BytesIO(data)) as source,ZipFile(out,"w") as target:
        total = 0
        for name in source.namelist():
            payload = source.read(name)
            key,_,leaf = name.partition("/")
            if leaf=="markup.bcf" and key in updates:
                payload = _update_markup(payload,topics[key],updates[key],author,stamp)
            total += len(payload)
            if len(payload)>512*1024 or total>128*1024*1024:
                raise ValueError("Updated BCF exceeds the archive content limit")
            target.writestr(ZipInfo(name),payload,compress_type=ZIP_DEFLATED)
    result = out.getvalue()
    read_bcf(result)
    return result
