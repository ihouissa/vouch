"""Dated design-basis records and constrained project criterion checks.

This module ships no standard clauses, factors or implicit design limits.
Inputs are data. No external code, URLs, signatures or certificates execute.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal


JURISDICTIONS = frozenset(
    ["NZ", "AU-ACT", "AU-NSW", "AU-NT", "AU-QLD", "AU-SA", "AU-TAS", "AU-VIC", "AU-WA"]
)
BASIS_FIELDS = (
    "jurisdiction", "authority", "as_of", "code", "edition", "amendments",
    "source", "site", "design_path", "actions_reference", "review_reference",
)
DIMENSIONS = {
    "m": ("length", 1), "mm": ("length", .001),
    "kg": ("mass", 1), "t": ("mass", 1000),
    "Hz": ("frequency", 1),
    "m/s^2": ("acceleration", 1), "mm/s^2": ("acceleration", .001),
    "N": ("force", 1), "kN": ("force", 1000),
    "Nm": ("moment", 1), "kNm": ("moment", 1000),
    "Pa": ("pressure", 1), "kPa": ("pressure", 1000), "MPa": ("pressure", 1e6),
    "N/m": ("line", 1), "kN/m": ("line", 1000),
    "1/m": ("curvature", 1), "1/mm": ("curvature", 1000),
    "1": ("ratio", 1),
    "count": ("count", 1),
}
_NO_ISSUE = {
    "review_required": True, "regulatory_compliance": "not assessed", "issue_allowed": False,
}


class RuleError(ValueError):
    """An input, criterion or evaluation context is unsupported."""


def _hash(data):
    try:
        serial = json.dumps(data, allow_nan=False, separators=(",", ":"), sort_keys=True)
    except (ValueError, TypeError) as error:
        raise RuleError("Criteria must contain only finite JSON values") from error
    return hashlib.sha256(serial.encode()).hexdigest()


def _day(value):
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError) as error:
        raise RuleError("Date must use YYYY-MM-DD") from error
    if result.isoformat() != value:
        raise RuleError("Date must use YYYY-MM-DD")
    return result


def _text(val):
    return isinstance(val, str) and bool(val.strip()) and len(val) <= 2048


def assess_basis(params):
    """Check record completeness only. Do not infer governing law or permissions."""
    record = params.get("design_basis", {}) if isinstance(params, dict) else {}
    issues = []
    if not isinstance(record, dict):
        issues.append("design_basis requires an object")
        record = {}
    if record.keys() - set(BASIS_FIELDS):
        issues.append("The design basis includes unrecognised fields")
    declared = {k: record[k] for k in BASIS_FIELDS if _text(record.get(k))}
    missing = [k for k in BASIS_FIELDS if k not in declared]
    if "as_of" in declared:
        try:
            _day(declared["as_of"])
        except RuleError as error:
            issues.append(str(error))
    place = declared.get("jurisdiction")
    if place and place not in JURISDICTIONS:
        issues.append("Choose NZ or an AU state or territory code such as AU-NSW")
    if place in JURISDICTIONS and "code" in declared:
        required = "NZBC" if place == "NZ" else "NCC"
        if declared["code"] != required:
            issues.append(f"Review the code for this jurisdiction. Expected {required}")
    return {
        **_NO_ISSUE,
        "status": "blocked" if missing or issues else "documented",
        "missing": missing, "issues": issues, "declared": declared,
        "basis_sha256": _hash(declared),
        "dependencies": [
            "Confirm adoption date, local amendments and applicability with the authority",
            "Confirm rights to use the specified edition and any rule data",
            "Provide verified actions, combinations, capacities and independent professional review",
        ],
    }


def _schema(data, text_keys, value_keys=()):
    expected = set(text_keys) | set(value_keys)
    if not isinstance(data, dict) or set(data) != expected:
        raise RuleError(f"Expected exactly {sorted(expected)}")
    for field in text_keys:
        if not _text(data[field]):
            raise RuleError(f"Expected a non-empty string for {field}")


def _amount(value, unit):
    if unit not in DIMENSIONS:
        raise RuleError("Unsupported or missing unit")
    if type(value) not in (int, float) or not 0 <= value < 1e50:
        raise RuleError("Expected a finite, non-negative magnitude")
    dim, scale = DIMENSIONS[unit]
    if dim=="count":
        if type(value) is not int:
            raise RuleError("A count requires a non-negative integer")
        return dim,Decimal(value)
    return dim, Decimal(str(scale)) * Decimal(str(value))


def _compare(rule, value, unit):
    quantity, limit = _amount(rule["limit"], rule["unit"])
    kind, actual = _amount(value, unit)
    if kind != quantity:
        raise RuleError("Observed and criterion units have different dimensions")
    if rule["operator"] == "<=":
        return actual <= limit
    if rule["operator"] == ">=":
        return actual >= limit
    raise RuleError("Use <= or >= for the criterion")


class RuleBook:
    """Local immutable criterion revisions selected by exact content hash.

    A trusted operator supplies rule data and independent acceptance examples.
    Metadata records statements of provenance. It cannot authenticate a reviewer
    or a licence. Do not use this object as the permission boundary.
    """
    fields = (
        "id", "version", "jurisdiction", "code", "edition", "amendments",
        "effective_from", "effective_to", "clause", "metric", "operator", "unit",
        "source", "rights_reference", "reviewer", "review_reference",
    )

    def __init__(self):
        self._rules = {}
        self._revisions = {}

    def install(self, rule, examples):
        """Pin one effective window, including both dates, after validation."""
        _schema(rule, self.fields, ("limit",))
        if rule["jurisdiction"] not in JURISDICTIONS:
            raise RuleError("Unsupported jurisdiction")
        required = "NZBC" if rule["jurisdiction"] == "NZ" else "NCC"
        if rule["code"] != required:
            raise RuleError("The criterion code and jurisdiction differ")
        if _day(rule["effective_from"]) > _day(rule["effective_to"]):
            raise RuleError("Invalid effective date interval")
        # A maximum count of zero has no strictly smaller observation.
        # Its boundary is the only acceptable value. Ratios and all physical
        # dimensions keep their existing positive-limit requirement.
        zero_count=(rule["unit"]=="count" and type(rule["limit"]) is int
                    and rule["limit"]==0 and rule["operator"]=="<=")
        if not zero_count and (type(rule["limit"]) not in (int, float) or not 1e-50 <= rule["limit"] < 1e50):
            raise RuleError("Specify a strictly positive criterion limit within range")
        if not isinstance(examples, list) or not 3 <= len(examples) <= 100:
            raise RuleError("Provide boundary, acceptable and unacceptable examples")
        outcomes = set()
        for sample in examples:
            _schema(sample, ("unit", "source"), ("value", "expected"))
            outcome = _compare(rule, sample["value"], sample["unit"])
            if sample["expected"] is not outcome:
                raise RuleError("Acceptance example does not match the criterion")
            equal = _amount(rule["limit"], rule["unit"]) == _amount(sample["value"], sample["unit"])
            outcomes.add("boundary" if equal else str(outcome))
        if zero_count:
            if ({0,1}-{sample["value"] for sample in examples} or len({s["value"] for s in examples})<3):
                raise RuleError("For zero allowed items, test zero, one and a larger count")
        elif outcomes != {"boundary", "True", "False"}:
            raise RuleError("Examples must exercise both sides and equality")
        data = {"rule": rule, "examples": examples}
        pin = _hash(data)
        key = (rule["jurisdiction"], rule["id"], rule["version"])
        if self._revisions.setdefault(key, pin) != pin:
            raise RuleError("Cannot overwrite a criterion revision")
        self._rules[pin] = json.dumps(data, sort_keys=True)
        return pin

    def export(self):
        return {pin: json.loads(record) for pin, record in self._rules.items()}

    @classmethod
    def restore(cls, records):
        if not isinstance(records, dict):
            raise RuleError("Expected a criterion map")
        book = cls()
        for pin, entry in records.items():
            if not isinstance(entry, dict) or set(entry) != {"rule", "examples"}:
                raise RuleError("Expected rule and examples")
            if pin != book.install(entry["rule"], entry["examples"]):
                raise RuleError("Criterion fingerprint mismatch")
        return book

    def evaluate(self, pin, basis, observation):
        """Compare an identified non-negative demand with one declared limit."""
        if not _text(pin) or pin not in self._rules:
            raise RuleError("Requested criterion revision is unavailable")
        rule = json.loads(self._rules[pin])["rule"]
        record = assess_basis({"design_basis": basis})
        if record["status"] != "documented":
            raise RuleError("Complete the design basis before criterion checks")
        for key in ("jurisdiction", "edition", "code", "amendments"):
            if rule[key] != basis[key]:
                raise RuleError(f"Criterion and basis differ at {key}")
        if not _day(rule["effective_from"]) <= _day(basis["as_of"]) <= _day(rule["effective_to"]):
            raise RuleError("No applicable criterion at this date")
        _schema(observation, ("metric", "unit", "object_id", "revision", "case", "source"), ("value",))
        if observation["metric"] != rule["metric"]:
            raise RuleError("Observation refers to a different metric")
        acceptable = _compare(rule, observation["value"], observation["unit"])
        return {
            **_NO_ISSUE,
            "status": "within criterion" if acceptable else "outside criterion",
            "rule": rule, "rule_sha256": pin,
            "basis_sha256": record["basis_sha256"],
            "observation": dict(observation), "observation_sha256": _hash(observation),
        }
