"""Unissued comparison of an explicit drawing register and a project metadata template."""
import csv
from datetime import datetime
from hashlib import sha256
from io import BytesIO,StringIO
import re
from zipfile import BadZipFile

from ._bcf import _stamp
from ._ifc_civil import _json
from ._laydown_reports import _files
from ._pdf_controls import document
from ._register_sheet import fill,read as read_sheet
from ._stock_common import _csv,_hash,_keys,_text

_SCOPE = ("Local document register trial. The CSV may be filtered. Missing entries do not establish deletion. "
          "Workbook and PDF drafts cannot authorise transmission, publication or use. No remote access or synchronisation.")
_FIELDS = ("discipline","number","title","revision","authored","received","set")
_PATTERNS = {"YMD":"%Y-%m-%d","DMY":"%d/%m/%Y","MDY":"%m/%d/%Y"}


def _filename(name):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,180}",_text(name)) or name.endswith(".") or ".." in name):
        raise ValueError("Select a plain local register filename")
    return name


def _code(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}",_text(value)) or ".." in value:
        raise ValueError("Use a simple revision or drawing number")
    return value


def _verify_file(inputs,spec,extension):
    name = _filename(spec["file"])
    if (not name.lower().endswith(extension) or name not in inputs or
            sha256(inputs[name]).hexdigest()!=spec["sha256"]):
        raise ValueError(f"{name}: verify the file type and SHA-256 digest")
    return inputs[name]


def _day(text,pattern="%Y-%m-%d"):
    value = datetime.strptime(_text(text),pattern).date()
    if value.strftime(pattern)!=text:
        raise ValueError("Supply dates in exactly the selected format")
    return value.isoformat()


def _register(inputs,log):
    _keys(log,"file","sha256","columns","date_order","source","scope")
    _text(log["source"])
    _text(log["scope"])
    pattern = _PATTERNS.get(log["date_order"])
    if not pattern:
        raise ValueError("Select YMD, DMY or MDY for the original CSV")
    columns = log["columns"]
    _keys(columns,*_FIELDS)
    if len({_text(v) for v in columns.values()})!=len(columns):
        raise ValueError("Map the seven register fields to separate labels")
    raw = _verify_file(inputs,log,".csv")
    if len(raw)>8_000_000:
        raise ValueError("Supply a register of at most 8 MB")
    stream = csv.reader(StringIO(raw.decode("utf-8-sig"),newline=""),strict=True)
    headings = next(stream,[])
    if (not 7<=len(headings)<=64 or len(set(headings))!=len(headings) or
            not set(columns.values())<=set(headings)):
        raise ValueError("Check register headings against the selected column map")
    positions = {k:headings.index(v) for k,v in columns.items()}
    result = {}
    for values in stream:
        if len(result)>=1000 or len(values)!=len(headings):
            raise ValueError("Use one to 1,000 complete CSV rows")
        row = {k:_text(values[index]) for k,index in positions.items()}
        key = _code(row["number"]).casefold()
        _code(row["revision"])
        row["authored"] = _day(row["authored"],pattern)
        row["received"] = _day(row["received"],pattern)
        if key in result or row["authored"]>row["received"]:
            raise ValueError("Use one current row per drawing and check the received dates")
        result[key] = dict(row,csv_end_line=stream.line_num)
    if not result:
        raise ValueError("Supply a nonempty drawing register")
    return result,[k for k in headings if k not in columns.values()]


def _tokens(value):
    return " ".join(value.casefold().split())


def _check_pdf(page,number,title,revision):
    raw = page.extract_text()
    lines = [_tokens(row) for row in raw.splitlines() if row.strip()]
    text = _tokens(raw)
    code,caption = _tokens(number),_tokens(title)
    rev = r"\brev(?:ision)?\s*[:#]?\s+([a-z0-9_.-]+)"
    revisions = re.findall(rev,text)
    # A detail callout can quote a different sheet number, e.g. A / GA-04.
    # Accept a complete single-line caption, or a standalone number beside REV.
    single = re.escape(code+" "+caption+" ")+rev
    paired = any(line==code and any(0<=j<len(lines) and re.fullmatch(rev,lines[j])
                                   for j in (i-1,i+1)) for i,line in enumerate(lines))
    named = any(line==caption or line.endswith(" / "+caption) for line in lines)
    if revisions!=[revision.casefold()] or not ((paired and named) or any(re.fullmatch(single,row) for row in lines)):
        raise ValueError(f"{number}: confirm the original PDF sheet number, title and unique revision")
    return sha256(text.encode()).hexdigest()


def _page(page):
    from pypdf import PdfReader,PdfWriter
    writer = PdfWriter()
    writer.add_page(page)
    out = BytesIO()
    writer.write(out)
    raw = out.getvalue()
    check = PdfReader(BytesIO(raw),strict=True)
    if len(check.pages)!=1 or check.pages[0].extract_text()!=page.extract_text():
        raise ValueError("The draft PDF differs from its source page")
    return raw


def _documents(inputs,spec):
    requests = spec["drawings"]
    if not isinstance(requests,list) or not 1<=len(requests)<=1000:
        raise ValueError("Select one to 1,000 drawings")
    documents,positions,cache = {},set(),{}
    for original in requests:
        _keys(original,"number","title","type","source","discipline","versions")
        key = _code(original["number"]).casefold()
        if key in documents:
            raise ValueError("Select unique document numbers")
        fixed = {k:_text(v) for k,v in original.items() if k!="versions"}
        versions = original["versions"]
        if not isinstance(versions,list) or not 1<=len(versions)<=64:
            raise ValueError("Supply an ordered list of one to 64 revisions per document")
        previous = None
        history = []
        seen = set()
        for i,record in enumerate(versions):
            _keys(record,"file","sha256","page","revision","authored","received","set","status","decision","reason")
            _text(record["set"])
            _text(record["status"])
            _text(record["reason"])
            revision = _code(record["revision"])
            authored,received = _day(record["authored"]),_day(record["received"])
            if (authored>received or (previous and previous["received"]>received) or
                    revision.casefold() in seen):
                raise ValueError("Use unique revisions in receipt order with valid authored dates")
            allowed = ("review","hold","withdrawn") if i==len(versions)-1 else ("superseded",)
            if record["decision"] not in allowed:
                raise ValueError("Mark past entries superseded and the latest as review, hold or withdrawn")
            seen.add(revision.casefold())
            source = _verify_file(inputs,record,".pdf")
            digest,n = record["sha256"],record["page"]
            if digest not in cache:
                if len(cache)>=100:
                    raise ValueError("Select at most 100 distinct PDF sources")
                cache[digest] = document(source)
            pdf = cache[digest]
            if (type(n) is not int or not 1<=n<=len(pdf.pages) or (digest,n) in positions or len(positions)>=2000):
                raise ValueError("List up to 2,000 unique source pages by their one-based page number")
            positions.add((digest,n))
            page = pdf.pages[n-1]
            fingerprint = _check_pdf(page,original["number"],original["title"],revision)
            previous = dict(record,supersedes=previous["revision"] if previous else None,text_sha256=fingerprint)
            history.append(previous)
        documents[key] = (fixed,history,page)
    return documents


def _compare(fixed,history,reference):
    current = history[-1]
    reasons = []
    if current["decision"]!="review":
        reasons.append(current["decision"])
    if reference is None:
        reasons.append("not_observed")
    elif reference["revision"]!=current["revision"]:
        stale = any(v["revision"]==reference["revision"] for v in history[:-1])
        reasons.append("earlier_revision" if stale else "unmapped_revision")
    else:
        compare = {**fixed,**current}
        reasons.extend("different_"+k for k in _FIELDS if reference[k]!=compare[k])
    return reasons


def _draft(inputs,spec):
    _keys(spec,"project","source","author","created_at","log","template","drawings")
    project = _text(spec["project"])
    stamp = _stamp(spec["created_at"])
    if (not isinstance(inputs,dict) or not all(isinstance(v,bytes) for v in inputs.values()) or
            sum(map(len,inputs.values()))>100_000_000):
        raise ValueError("Supply local register inputs up to 100 MB in total")
    log,extra = _register(inputs,spec["log"])
    template = spec["template"]
    _keys(template,"file","sha256","source","sheet","columns","constants")
    _text(template["source"])
    workbook = _verify_file(inputs,template,".xlsx")
    documents = _documents(inputs,spec)
    rows,files,entries,names = [],{},[],set()
    for key,(fixed,history,page) in sorted(documents.items()):
        observed = log.pop(key,None)
        reasons = _compare(fixed,history,observed)
        current = history[-1]
        entry = dict(fixed,history=history,reference=observed,withheld=reasons,draft=None)
        if not reasons:
            name = _filename(f"{fixed['number']}_{current['revision']}.pdf")
            if name.casefold() in names:
                raise ValueError("Two document revisions have the same output name")
            names.add(name.casefold())
            files[name] = _page(page)
            row = dict(fixed,**current)
            row.update(project=project,file=name)
            rows.append(row)
            entry.update(draft=name)
        entries.append(entry)
    sheet = fill(workbook,template,rows)
    if sheet is not None:
        files["draft.xlsx"] = sheet
    headers = ("number","title","discipline","revision","set","decision","reason","draft","observed_revision","withheld")
    files["comparison.csv"] = _csv(headers,([v["number"],v["title"],v["discipline"],
        *[v["history"][-1][k] for k in ("revision","set","decision","reason")],v["draft"],
        (v["reference"] or {}).get("revision"),", ".join(v["withheld"])] for v in entries))
    files["register-input.json"] = _json(spec)
    totals = dict(drawings=len(entries),local_versions=sum(len(e["history"]) for e in entries),
                  draft=len(rows),withheld=len(entries)-len(rows),external_only=len(log))
    report = dict(project=project,author=_text(spec["author"]),source=_text(spec["source"]),created_at=stamp,
        specification_sha256=_hash(spec),log_sha256=spec["log"]["sha256"],template_sha256=template["sha256"],
        observation_scope=spec["log"]["scope"],unused_csv_columns=extra,records=entries,external_only=list(log.values()),
        summary=totals,scope=_SCOPE,transmitted=False,review_required=True,issue_allowed=False)
    return _files(files,report,"register.json")


def _run(func,*args):
    try:
        from pypdf.errors import PyPdfError
        from openpyxl.utils.exceptions import InvalidFileException
        from lxml.etree import XMLSyntaxError
    except ModuleNotFoundError as error:
        raise ValueError("Select the local pypdf, openpyxl and lxml dependencies") from error
    try:
        return func(*args)
    except (PyPdfError,InvalidFileException,XMLSyntaxError,BadZipFile,csv.Error,KeyError,TypeError,AttributeError,
            IndexError,ZeroDivisionError,OverflowError,RecursionError) as error:
        raise ValueError(f"Invalid register or metadata file: {error}") from error


def register_files(inputs,specification):
    """Compare the retained current CSV with explicit local history. Return unissued drafts only."""
    return _run(_draft,inputs,specification)


def _audit(inputs,spec,returned):
    expected = _draft(inputs,spec)
    if "draft.xlsx" not in expected:
        raise ValueError("No matching draft rows are available for comparison")
    template = spec["template"]
    fields = template["columns"]
    key = fields["number"]
    def records(data):
        result = {}
        for row in read_sheet(data,template):
            number = _code(row[key])
            if number.casefold() in result:
                raise ValueError("Duplicate returned document number")
            result[number.casefold()] = row
        return result
    before = records(expected["draft.xlsx"])
    after = records(returned)
    differences = []
    for pid in sorted(before.keys()&after.keys()):
        left,right = before[pid],after[pid]
        changes = {k:[left.get(k),right.get(k)] for k in sorted(left.keys()|right.keys()) if left.get(k)!=right.get(k)}
        if changes:
            differences.append(dict(number=left[key],changes=changes))
    return dict(exported_sha256=sha256(expected["draft.xlsx"]).hexdigest(),returned_sha256=sha256(returned).hexdigest(),
        specification_sha256=_hash(spec),unchanged=len(before.keys()&after.keys())-len(differences),
        missing=[before[k][key] for k in sorted(before.keys()-after.keys())],
        added=[after[k] for k in sorted(after.keys()-before.keys())],changed=differences,
        scope="Compares plain metadata cells by document number. No server or transmission status is inferred.",
        review_required=True,issue_allowed=False,transmitted=False)


def audit_register(inputs,specification,returned):
    """Compare a returned metadata workbook with regenerated draft cells."""
    return _run(_audit,inputs,specification,returned)


def load_inputs(folder,specification):
    """Read only named files immediately inside the chosen local folder."""
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("Supply a local folder of register inputs")
    try:
        names = {_filename(specification[k]["file"]) for k in ("log","template")}
        for row in specification["drawings"]:
            names.update(_filename(v["file"]) for v in row["versions"])
    except (KeyError,TypeError) as error:
        raise ValueError("List source filenames for each register component and version") from error
    if len(names)>102:
        raise ValueError("Select up to 100 PDF files and one register and template")
    remaining = 100_000_000
    result = {}
    for key in sorted(names):
        path = folder/key
        if path.is_symlink() or not path.is_file() or path.stat().st_size>remaining:
            raise ValueError(f"Missing or oversized register input {key}")
        with path.open("rb") as stream:
            data = stream.read(remaining+1)
        remaining -= len(data)
        if remaining<0:
            raise ValueError("The register input exceeds 100 MB")
        result[key] = data
    return result
