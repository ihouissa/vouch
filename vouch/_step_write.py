"""Shared ISO 10303-21 output primitives. Raw syntax is never user input."""
from ._exchange_geometry import number


def _text(value):
    """Encode one ISO 10303-21 string. Quotes double, directives never leak."""
    value = str(value)
    if value.isascii() and value.isprintable() and "\\" not in value:
        return "'" + value.replace("'", "''") + "'"
    return "'\\X2\\" + value.encode("utf-16-be").hex().upper() + "\\X0\\'"


def _real(value):
    s = repr(number(value)).upper()
    if "." not in s:
        s = s.replace("E", ".E") if "E" in s else s + "."
    return s


def _list(items):
    return "(" + ",".join(items) + ")"


class Records:
    def __init__(self):
        self.records = []
        self.cache = {}

    def complex(self, *parts):
        ref = f"#{len(self.records)+1}"
        self.records.append(f"{ref}=({' '.join(parts)});")
        return ref

    def add(self, name, *attributes):
        ref = f"#{len(self.records)+1}"
        self.records.append(f"{ref}={name}{_list(attributes)};")
        return ref

    def distinct(self, name, *args):
        # Only pure geometry can be shared. Rooted objects keep unique IDs.
        key = name, args
        if key not in self.cache:
            self.cache[key] = self.add(name, *args)
        return self.cache[key]
