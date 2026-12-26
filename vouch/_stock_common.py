"""Shared stock review labels, precise dimensions and CSV conversion."""
import csv
from hashlib import sha256
from io import StringIO
import json

from ._exchange_geometry import number
from ._ifc_civil import csv_label


def _hash(obj):
    data = json.dumps(obj,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    return sha256(data).hexdigest()


def _text(value):
    if (not isinstance(value,str) or not value.isprintable() or not value.strip()
            or value.strip()!=value or len(value)>512):
        raise ValueError("Give a printable ID, material or source with no edge spaces")
    return value


def _keys(obj,*keys):
    if not isinstance(obj,dict) or set(obj)!=set(keys):
        raise ValueError(f"Expected fields {', '.join(keys)}")


def _microns(mm,allow_zero=False):
    v = number(mm)
    if not (0 if allow_zero else .001)<=v<=100000:
        raise ValueError("Expected a dimension from 0.001 to 100000 mm")
    if abs(v*1000-round(v*1000))>1e-6:
        raise ValueError("Stock and part bounds require a whole number of micrometres")
    return round(v*1000)


def _csv(fields,rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([csv_label(v) if isinstance(v,str) else v for v in row])
    return stream.getvalue().encode()
