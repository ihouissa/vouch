"""Check PNG chunk lengths, dimensions, structure and CRCs before file transfer."""
import struct
from zlib import crc32

_PNG = b"\x89PNG\r\n\x1a\n"


def validate_png(raw):
    if not raw.startswith(_PNG):
        raise ValueError("Invalid PNG signature")
    i = len(_PNG)
    size,payload = None,False
    while i+12<=len(raw):
        length,tag = struct.unpack_from(">I4s",raw,i)
        end = i+8+length
        if end+4>len(raw) or crc32(raw[i+4:end])!=struct.unpack_from(">I",raw,end)[0]:
            raise ValueError("Invalid PNG chunk length or CRC")
        if size is None and tag!=b"IHDR":
            raise ValueError("Missing PNG dimensions")
        if tag==b"IHDR":
            if size is not None or length!=13:
                raise ValueError("Invalid PNG header")
            size = struct.unpack_from(">II",raw,i+8)
            if not all(0<n<=8192 for n in size):
                raise ValueError("Excessive PNG dimensions")
        elif tag==b"IDAT":
            payload = True
        elif tag==b"IEND":
            if not payload or length or end+4!=len(raw):
                raise ValueError("Invalid PNG termination")
            return *size,raw
        i = end+4
    raise ValueError("Incomplete PNG")
