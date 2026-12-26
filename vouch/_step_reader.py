"""Bounded ISO 10303-21 reader for local IFC and CAD exchange.

This reads a single text DATA section. No external resources, archives,
binary values, executable content or general schema evaluation.
"""
from dataclasses import dataclass
from math import isfinite
import re

_MAX_BYTES = 32 * 1024 * 1024
_MAX_RECORDS = 250_000
_MAX_DEPTH = 32
_MAX_VALUES = 3_000_000
_SKIP = re.compile(r"(?:\s+|/\*.*?\*/)*",re.S)
_TOKEN = re.compile(
    r"(?:#[0-9]{1,12}|[A-Z_][A-Z_0-9]*|\.[A-Z_][A-Z_0-9]*\."
    r"|[+-]?\d+(?:\.\d*)?(?:E[+-]?\d+)?|[(),;=$*])",re.I)
_HEX = re.compile("[0-9a-fA-F]+")


@dataclass(frozen=True,slots=True)
class Ref:
    id: int


@dataclass(frozen=True,slots=True)
class Entity:
    name: str
    args: tuple

    def __getitem__(self, n):
        try:
            return self.args[n]
        except IndexError as err:
            raise ValueError(f"Missing field {n+1} in {self.name}") from err


@dataclass
class Step:
    schema: str
    records: dict[int,Entity]

    def entity(self, ref, *types):
        if not isinstance(ref, Ref) or ref.id not in self.records:
            raise ValueError("Expected a valid reference")
        e = self.records[ref.id]
        if types and e.name not in types:
            raise ValueError(f"#{ref.id}: expected {' or '.join(types)}, got {e.name}")
        return e

    def entities(self, *names):
        for n, e in self.records.items():
            if e.name in names:
                yield Ref(n), e


class _Parser:
    def __init__(self, source):
        if not isinstance(source,bytes) or len(source) > _MAX_BYTES:
            raise ValueError("Expected a STEP byte stream up to 32 MiB")
        try:
            self.s = source.decode("ascii")
        except UnicodeDecodeError as error:
            raise ValueError("Expected ASCII STEP text with encoded Unicode") from error
        self.i = 0
        self.values = 0
        self.refs = set()

    def skip(self):
        self.i = _SKIP.match(self.s,self.i).end()

    def take(self, text):
        self.skip()
        if not self.s.startswith(text,self.i):
            raise ValueError(f"Expected {text} at byte {self.i}")
        self.i += len(text)

    def token(self):
        self.skip()
        match = _TOKEN.match(self.s,self.i)
        if not match:
            raise ValueError(f"Bad STEP token at byte {self.i}")
        self.i = match.end()
        return match[0].upper()

    def string(self):
        self.i += 1
        page = 1
        output = []
        while self.i < len(self.s):
            i = self.i
            char = self.s[i]
            if char == "'":
                self.i += 1
                if not self.s.startswith("'",self.i):
                    return "".join(output)
                output.append("'")
                self.i += 1
            elif char == "\\":
                if self.s.startswith("\\\\",i):
                    output.append("\\")
                    self.i += 2
                elif self.s.startswith(("\\X2\\","\\X4\\"),i):
                    stop = self.s.find("\\X0\\",i+4)
                    raw = self.s[i+4:stop]
                    if stop < 0 or not _HEX.fullmatch(raw) or len(raw) % (2*int(self.s[i+2])):
                        raise ValueError(f"Invalid Unicode directive at byte {i}")
                    codec = "utf-16-be" if self.s[i+2] == "2" else "utf-32-be"
                    output.append(bytes.fromhex(raw).decode(codec))
                    self.i = stop + 4
                elif self.s.startswith("\\X\\",i) and _HEX.fullmatch(self.s[i+3:i+5]):
                    output.append(chr(int(self.s[i+3:i+5],16)))
                    self.i += 5
                elif self.s.startswith("\\P",i) and self.s[i+3:i+4] == "\\" and "A" <= self.s[i+2] <= "I":
                    page = 1 + ord(self.s[i+2]) - ord("A")
                    self.i += 4
                elif self.s.startswith("\\S\\",i) and i+3 < len(self.s):
                    output.append(bytes([ord(self.s[i+3])+128]).decode(f"iso8859-{page}"))
                    self.i += 4
                else:
                    raise ValueError(f"Unsupported STEP escape at byte {i}")
            else:
                end = i+1
                while end < len(self.s) and self.s[end] not in "'\\":
                    end += 1
                output.append(self.s[i:end])
                self.i = end
        raise ValueError("Unterminated STEP string")

    def value(self, depth):
        self.skip()
        self.values += 1
        if depth > _MAX_DEPTH or self.values > _MAX_VALUES:
            raise ValueError("STEP content too complex")
        if self.s.startswith("'",self.i):
            return self.string()
        if self.s.startswith("(",self.i):
            return self.sequence(depth+1)
        token = self.token()
        if token == "$":
            return None
        if token[0] == "#" and int(token[1:]) > 0:
            ref = Ref(int(token[1:]))
            self.refs.add(ref.id)
            return ref
        if token == "*" or token.startswith("."):
            return token
        if token[0] in "+-0123456789":
            if "." not in token and "E" not in token:
                return int(token)
            number = float(token)
            if not isfinite(number):
                raise ValueError("Nonfinite STEP value")
            return number
        if token[0].isalpha() or token.startswith("_"):
            return Entity(token,self.sequence(depth+1))
        raise ValueError(f"Unexpected STEP token {token}")

    def sequence(self, depth):
        self.take("(")
        self.skip()
        args = []
        if not self.s.startswith(")",self.i):
            while True:
                args.append(self.value(depth))
                self.skip()
                if not self.s.startswith(",",self.i):
                    break
                self.i += 1
        self.take(")")
        return tuple(args)

    def parse(self):
        self.take("ISO-10303-21;")
        self.take("HEADER;")
        headers = {}
        while True:
            name = self.token()
            if name == "ENDSEC":
                break
            if name in headers:
                raise ValueError("Repeated STEP header record")
            headers[name] = self.sequence(1)
            self.take(";")
        self.take(";")
        schemas = headers.get("FILE_SCHEMA")
        if (not schemas or len(schemas) != 1 or not isinstance(schemas[0],tuple)
                or len(schemas[0]) != 1 or not isinstance(schemas[0][0],str)):
            raise ValueError("Expected one STEP schema")
        self.take("DATA;")
        records = {}
        while True:
            ref = self.token()
            if ref == "ENDSEC":
                break
            if not ref.startswith("#") or not int(ref[1:]):
                raise ValueError("Expected a positive STEP record number")
            index = int(ref[1:])
            if index in records:
                raise ValueError(f"Repeated STEP record #{index}")
            if len(records) >= _MAX_RECORDS:
                raise ValueError("Too many STEP records")
            self.take("=")
            self.skip()
            if self.s.startswith("(",self.i):
                self.take("(")
                parts = []
                self.skip()
                while not self.s.startswith(")",self.i):
                    parts.append(Entity(self.token(),self.sequence(1)))
                    self.skip()
                self.take(")")
                entity = Entity("COMPLEX",tuple(parts))
            else:
                entity = Entity(self.token(),self.sequence(1))
            self.take(";")
            records[index] = entity
        self.take(";")
        self.take("END-ISO-10303-21;")
        self.skip()
        if self.i != len(self.s):
            raise ValueError("Unexpected data after STEP file")
        missing = self.refs.difference(records)
        if missing:
            raise ValueError(f"Missing STEP reference #{min(missing)}")
        return Step(schemas[0][0].upper(),records)


def parse_step(data: bytes) -> Step:
    return _Parser(data).parse()
