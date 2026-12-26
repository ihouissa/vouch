"""DWG format identification and bounded, uncompressed preview directory access.

No entity conversion. No macros, linked resources or vector metafiles opened.
"""
from hashlib import sha256
import json
import struct

from ._exchange_png import validate_png as _png

_RELEASES = {
    "AC1002":"Release 2.5","AC1003":"Release 2.6","AC1004":"Release 9","AC1006":"Release 10",
    "AC1009":"Release 11/12","AC1012":"Release 13","AC1014":"Release 14","AC1015":"2000",
    "AC1018":"2004","AC1021":"2007","AC1024":"2010","AC1027":"2013","AC1032":"2018",
}
_START = bytes.fromhex("1F256D07D43628289D57CA3F9D44102B")
_END = bytes(b^255 for b in _START)
_ENTRIES = {1:"metadata",2:"dib",3:"wmf",6:"png"}
_SECTIONS = {0:"variables",1:"classes",2:"object-map",3:"table",4:"template"}


def _bitmap(raw):
    if len(raw)<40:
        raise ValueError("Truncated DWG DIB header")
    size,w,h,planes,bpp,codec,total,_,_,colours,_ = struct.unpack_from("<IiiHHIIiiII",raw)
    if (size!=40 or planes!=1 or codec or bpp not in (1,4,8,24,32)
            or not 0<w<=8192 or not 0<abs(h)<=8192):
        raise ValueError("Unsupported DWG preview bitmap")
    palette = colours or (1<<bpp if bpp<=8 else 0)
    if (bpp<=8 and palette>1<<bpp) or palette>256:
        raise ValueError("Invalid DIB palette")
    start = 40+palette*4
    pixels = ((w*bpp+31)//32)*4*abs(h)
    if len(raw)!=start+pixels or total not in (0,pixels):
        raise ValueError("DIB data length disagrees with its dimensions")
    header = struct.pack("<2sIHHI",b"BM",len(raw)+14,0,0,start+14)
    return w,abs(h),header+raw


def _legacy_sections(data):
    if len(data)<25:
        raise ValueError("Truncated DWG locator table")
    count = struct.unpack_from("<I",data,21)[0]
    pos = 25
    if count>64 or pos+count*9>len(data):
        raise ValueError("Invalid DWG section count")
    result = {}
    for _ in range(count):
        kind,start,length = struct.unpack_from("<BII",data,pos)
        if kind in result or start+length>len(data):
            raise ValueError("Repeated or out-of-range DWG section locator")
        result[kind] = dict(code=kind,kind=_SECTIONS.get(kind,"other"),offset=start,bytes=length)
        pos += 9
    return list(result.values())


def _preview(data):
    if not isinstance(data,bytes) or not 21<=len(data)<=64*1024*1024:
        raise ValueError("Expected DWG data from 21 bytes to 64 MiB")
    code = data[:6].decode("ascii")
    if code not in _RELEASES:
        raise ValueError("Unrecognised DWG version code")
    result = dict(version_code=code,format_generation=_RELEASES[code],source_sha256=sha256(data).hexdigest(),
                  bytes=len(data),preview_records=[],geometry_imported=False,review_required=True,
                  warnings=["Header and preview only. No DWG entities or drawing scale were read.",
                            "An embedded preview may differ from the current drawing."])
    files = {}
    if code<"AC1012":
        return result,files
    base = struct.unpack_from("<I",data,13)[0]
    result["code_page_id"] = struct.unpack_from("<H",data,19)[0]
    if code<="AC1015":
        result["section_locators"] = _legacy_sections(data)
    if not base:
        return result,files
    if base<21 or base+37>len(data) or data[base:base+16]!=_START:
        raise ValueError("Invalid or unavailable DWG preview section")
    size,count = struct.unpack_from("<IB",data,base+16)
    end = base+20+size
    first = base+21+count*9
    if first>end or end+16>len(data) or data[end:end+16]!=_END:
        raise ValueError("Invalid DWG preview extent")
    spans = []
    for i in range(count):
        kind,pos,n = struct.unpack_from("<BII",data,base+21+9*i)
        if n and (pos<first or pos+n>end or any(lo<pos+n and pos<hi for lo,hi in spans)):
            raise ValueError("Bad offset or overlapping DWG preview records")
        entry = dict(code=kind,kind=_ENTRIES.get(kind,"other"),offset=pos,bytes=n)
        result["preview_records"].append(entry)
        if not n:
            continue
        spans.append((pos,pos+n))
        if kind not in (2,6):
            continue
        if n>16*1024*1024:
            raise ValueError("DWG preview exceeds 16 MiB")
        raw = data[pos:pos+n]
        width,height,blob = (_bitmap if kind==2 else _png)(raw)
        name = f"preview-{i+1}."+("bmp" if kind==2 else "png")
        entry.update(file=name,width_px=width,height_px=height,sha256=sha256(blob).hexdigest())
        files[name] = blob
    return result,files


def inspect_dwg(data):
    """Return file identity and preview metadata. This does not validate the drawing."""
    return _preview(data)[0]


def dwg_preview_files(data):
    """Preserve PNG bytes or attach a file header to an uncompressed bitmap."""
    report,files = _preview(data)
    if not files:
        raise ValueError("No supported embedded preview is available")
    files["dwg.json"] = json.dumps(report,indent=2,sort_keys=True,allow_nan=False).encode()
    return files
