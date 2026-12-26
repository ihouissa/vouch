"""Draft metadata for an explicitly supplied, simple blank XLSX worksheet."""
from io import BytesIO
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile,ZipFile,ZipInfo,ZIP_DEFLATED

from ._stock_common import _text

_XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_CORE = ("file","number","title","revision","type","status")
_VALID = {*_CORE,"discipline","set","authored","received","project"}


def _parts(data):
    if not isinstance(data,bytes) or len(data)>12_000_000:
        raise ValueError("Select an XLSX template up to 12 MB")
    result = {}
    try:
        with ZipFile(BytesIO(data)) as source:
            listing = source.infolist()
            if (len(listing)>256 or sum(x.file_size for x in listing)>32_000_000 or
                    len({item.filename.casefold() for item in listing})!=len(listing)):
                raise ValueError("Supply a smaller workbook with unique part names")
            for record in listing:
                path = record.filename
                if record.is_dir() and not record.file_size:
                    continue
                if (not path.endswith((".xml",".rels")) or posixpath.normpath(path)!=path or
                        path.startswith(("/","../","xl/externalLinks/","xl/embeddings/")) or "\\" in path):
                    raise ValueError("Use a plain XLSX workbook without embedded or external resources")
                body = source.read(record)
                if b"<!" in body or b"\x00" in body:
                    raise ValueError("Use plain workbook XML")
                root = ET.fromstring(body)
                if (any(row.get("TargetMode","Internal")!="Internal" for row in root) or
                        any(node.tag==_XL+"f" for node in root.iter()) or b"macroEnabled" in body):
                    raise ValueError("Use a flat workbook without external links, macros or cell formulas")
                result[path] = body
    except (BadZipFile,RuntimeError,ET.ParseError,NotImplementedError) as error:
        raise ValueError("Invalid or unsupported XLSX workbook") from error
    return result


def _path(parts,title):
    book = ET.fromstring(parts["xl/workbook.xml"])
    sheets = [v for v in book.iter(_XL+"sheet") if v.get("name")==title]
    if len(sheets)!=1 or sheets[0].get("state","visible")!="visible":
        raise ValueError("Select one visible metadata worksheet by name")
    links = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    link, = [e for e in links if e.get("Id")==sheets[0].get(_REL+"id")]
    target = posixpath.normpath(posixpath.join("xl",link.attrib["Target"])).lstrip("/")
    if not target.startswith("xl/worksheets/") or target not in parts:
        raise ValueError("Invalid worksheet relationship")
    return target


def _column(n):
    label = ""
    while n:
        n,k = divmod(n-1,26)
        label = chr(65+k)+label
    return label


def _workbook(data,settings,*,blank):
    from openpyxl import load_workbook
    parts = _parts(data)
    sheet_name = _text(settings["sheet"])
    path = _path(parts,sheet_name)
    page = ET.fromstring(parts[path])
    if page.tag!=_XL+"worksheet" or any(page.find(_XL+k) is not None for k in (
            "sheetProtection","mergeCells","tableParts","drawing","autoFilter","legacyDrawing","extLst")):
        raise ValueError("Use a visible, flat, unprotected metadata table")
    rows = page.find(_XL+"sheetData")
    if rows is None or not len(rows) or len(rows)>1001 or (blank and len(rows)!=1):
        raise ValueError("Supply a blank template with only header row one or a returned sheet of up to 1,000 records")
    for i,row in enumerate(rows,1):
        if (row.get("r")!=str(i) or row.get("hidden","0")!="0" or len(row)>64 or
                any(not re.fullmatch(r"[A-Z]{1,2}"+str(i),cell.get("r","")) for cell in row)):
            raise ValueError("Worksheet rows must be visible, consecutive and at most 64 columns wide")
        refs = [item.get("r") for item in row]
        if len(refs)!=len(set(refs)):
            raise ValueError("Duplicate metadata column reference")
    # Inspect original workbook styles and validations read-only. The
    # writer below changes only the selected sheet in the OOXML package.
    doc = load_workbook(BytesIO(data),data_only=False,keep_links=False)
    sheet = doc[sheet_name]
    if not len(rows[0])<=sheet.max_column<=64 or sheet.max_row!=len(rows):
        raise ValueError("The sheet dimensions disagree with the recorded metadata rows")
    headers = [_text(cell.value) for cell in sheet[1]]
    if len(headers)!=len(set(headers)) or any(sheet.column_dimensions[_column(i)].hidden for i in range(1,len(headers)+1)):
        raise ValueError("Use unique, visible metadata columns")
    mapping,constants = settings["columns"],settings["constants"]
    if (not isinstance(mapping,dict) or not set(_CORE)<=mapping.keys()<=_VALID or
            not isinstance(constants,dict) or any(not isinstance(c,str) for c in mapping.values()) or
            len(set(mapping.values()))!=len(mapping) or set(mapping.values())&constants.keys()):
        raise ValueError("Map file, number, title, revision, type and status to distinct metadata headings")
    mapped = set(mapping.values())|constants.keys()
    if not mapped<=set(headers):
        raise ValueError("A selected metadata heading is absent from this project template")
    if blank:
        for cell in sheet[1]:
            if cell.font.bold and cell.value not in mapped:
                raise ValueError(f"{cell.value}: map each bold mandatory heading")
    for value in constants.values():
        _text(value)
    return parts,path,page,sheet,headers


def _validations(sheet):
    checks = []
    for rule in sheet.data_validations.dataValidation:
        src = rule.formula1
        if rule.type!="list" or not isinstance(src,str) or not re.fullmatch(r'"[^"]+"',src):
            raise ValueError("Only literal drop-down choices are supported in draft metadata templates")
        checks.append((rule,set(src[1:-1].split(","))))
    return checks


def _values(row,headers,settings):
    values = {target:row[key] for key,target in settings["columns"].items()}
    values.update(settings["constants"])
    return {k:values.get(k) for k in headers}


def fill(template,settings,records):
    from lxml import etree
    parts,path,_,sheet,headers = _workbook(template,settings,blank=True)
    # Retain the template's namespace prefixes. Some sheet readers expect
    # the worksheet elements in the default namespace without a prefix.
    xml = etree.fromstring(parts[path],parser=etree.XMLParser(resolve_entities=False,no_network=True))
    checks = _validations(sheet)
    data = xml.find(_XL+"sheetData")
    for index,entry in enumerate(records,2):
        row = etree.SubElement(data,_XL+"row",r=str(index))
        for i,(key,value) in enumerate(_values(entry,headers,settings).items(),1):
            ref = _column(i)+str(index)
            for rule,choices in checks:
                if ref in rule and value not in choices and not (rule.allowBlank and value is None):
                    raise ValueError(f"{key}: value is outside the supplied worksheet choices")
            if value is None:
                continue
            # All values, including revision strings and ISO dates, are
            # plain text. Titles cannot become formulas.
            cell = etree.SubElement(row,_XL+"c",r=ref,t="inlineStr")
            inline = etree.SubElement(cell,_XL+"is")
            etree.SubElement(inline,_XL+"t").text = _text(value)
    size = xml.find(_XL+"dimension")
    if size is not None:
        size.set("ref","A1:"+_column(len(headers))+str(len(records)+1))
    if not records:
        return None
    parts[path] = etree.tostring(xml,encoding="utf-8",xml_declaration=True)
    result = BytesIO()
    with ZipFile(result,"w") as package:
        for name,content in parts.items():
            package.writestr(ZipInfo(name),content,compress_type=ZIP_DEFLATED)
    output = result.getvalue()
    if read(output,settings)!=[_values(r,headers,settings) for r in records]:
        raise ValueError("The metadata workbook did not retain each recorded field")
    return output


def read(data,settings):
    _,_,_,sheet,headers = _workbook(data,settings,blank=False)
    records = []
    for row in sheet.iter_rows(min_row=2):
        item = {}
        for key,cell in zip(headers,row):
            if cell.value is not None and (cell.data_type!="s" or not isinstance(cell.value,str)):
                raise ValueError("Return the selected register columns as plain text")
            item[key] = cell.value
        records.append(item)
    return records
