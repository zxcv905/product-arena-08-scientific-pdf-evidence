#!/usr/bin/env python3
"""Mechanical audit of a final methods/experiments chapter and its result.

The auditor deliberately checks mappings, source bytes, and the case contract;
it does not judge scientific correctness or prose quality.  It uses the sibling
``methods_evidence.py`` validator for the existing candidate package and applies
the same source/evidence rules to direct mappings that the extractor may have
missed.

Only the Python standard library is used.  All paths are supplied explicitly;
no command in this module accesses the network or modifies an input file.
"""

import argparse
import bisect
from decimal import Decimal, InvalidOperation
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile


# Importing the sibling must not leave a new __pycache__ in a submitted skill.
sys.dont_write_bytecode = True

MAP_SCHEMA_VERSION = "1.0"
AUDIT_SCHEMA_VERSION = "2.0"
LEDGER_NAME = "evidence-ledger.json"
COVERAGE_NAME = "coverage-matrix.json"
LEDGER_REPORT_NAME = "validation-report.json"
DIMENSIONS = (
    "procedure",
    "setup",
    "parameters",
    "data",
    "controls/metrics",
    "reproducibility/limitations",
)
REQUIREMENT_STATUSES = {"covered", "gap", "not_applicable"}
GAP_KINDS = {"material_gap", "author_confirm", "source_conflict"}
ROLES = {"train", "validation", "test"}
EVIDENCE_FIELDS = {
    "source_path", "line_start", "line_end", "page_start", "page_end",
    "quote", "quote_sha256", "file_sha256",
}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
# This intentionally also sees numbers embedded in identifiers such as v0 or
# abc123.  A number in a mapped quote is harmless; an unmapped one is not.
NUMERIC_RE = re.compile(
    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
)
HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+")
ORDERED_RE = re.compile(r"^[ \t]{0,3}(?P<number>\d+)(?P<punct>[.)])(?=[ \t])")
GAP_MARKER_RE = re.compile(
    r"\[(?:AUTHOR CONFIRM|MATERIAL GAP|SOURCE CONFLICT):[^\]\r\n]*\]"
)
GAP_START_RE = re.compile(r"\[(?:AUTHOR CONFIRM|MATERIAL GAP|SOURCE CONFLICT):")
GAP_FULL_RE = re.compile(
    r"^\[(?P<label>AUTHOR CONFIRM|MATERIAL GAP|SOURCE CONFLICT):(?P<body>[^\]\r\n]*)\]$"
)
GAP_LABELS = {
    "author_confirm": "AUTHOR CONFIRM",
    "material_gap": "MATERIAL GAP",
    "source_conflict": "SOURCE CONFLICT",
}
PLACEHOLDER_RE = re.compile(
    r"(?:\bTODO\b|\bTBD\b|\bFIXME\b|\bPLACEHOLDER\b|\bXXX\b|"
    r"\bTO\s+BE\s+(?:DETERMINED|ADDED|FILLED)\b|"
    r"<\s*(?:INSERT|ADD|TODO|TBD)\b[^>]*>|"
    r"\[\s*(?:INSERT|ADD|TODO|TBD)\b[^\]]*\]|"
    r"lorem\s+ipsum|待补充|待定|占位)",
    re.IGNORECASE,
)
JSON_TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}
# Only unambiguous, editable text-chapter filenames are inferred to be paths in
# result.chapter. Inline chapter content retains the v2 behavior.
CHAPTER_PATH_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".tex"}


class RuntimeFailure(Exception):
    """An input, filesystem, or runtime failure (CLI exit status 2)."""


def add_error(errors, code, message, location=None, **extra):
    item = {"code": code, "message": message}
    if location:
        item["location"] = str(location)
    item.update(extra)
    errors.append(item)


def add_warning(warnings, code, message, location=None, **extra):
    item = {"code": code, "message": message}
    if location:
        item["location"] = str(location)
    item.update(extra)
    warnings.append(item)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def valid_int(value, minimum=1):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def canonical(path):
    """A case-insensitive, symlink-resolving comparison key where supported."""
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError) as error:
        raise RuntimeFailure("Cannot resolve path %s: %s" % (path, error))
    return os.path.normcase(os.path.normpath(str(resolved)))


def existing_file(path, label):
    try:
        resolved = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise RuntimeFailure("%s is not an accessible existing file: %s" % (label, error))
    if not resolved.is_file():
        raise RuntimeFailure("%s must name a regular file: %s" % (label, path))
    return resolved


def existing_directory(path, label):
    try:
        resolved = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise RuntimeFailure("%s is not an accessible existing directory: %s" % (label, error))
    if not resolved.is_dir():
        raise RuntimeFailure("%s must name a directory: %s" % (label, path))
    return resolved


def reject_json_constant(value):
    raise ValueError("non-standard JSON numeric constant: " + value)


def finite_json_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number: " + value)
    return number


def load_json(path, label, errors, missing_is_runtime=True):
    """Load strict UTF-8 JSON; syntax errors are validation errors.

    Missing primary inputs are usage/I/O failures.  A missing ledger or
    coverage file in an otherwise existing evidence directory is instead a
    validation failure, matching methods_evidence.py's validate command.
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if missing_is_runtime:
            raise RuntimeFailure("%s does not exist: %s" % (label, path))
        add_error(errors, label + "_load", "%s is missing: %s" % (label, path), label)
        return None
    except OSError as error:
        raise RuntimeFailure("Cannot read %s: %s" % (label, error))
    try:
        text = raw.decode("utf-8-sig", errors="strict")
        return json.loads(text, parse_constant=reject_json_constant, parse_float=finite_json_float)
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as error:
        add_error(errors, label + "_load", "Cannot parse %s as strict UTF-8 JSON: %s" % (label, error), label)
        return None


def load_sibling():
    path = Path(__file__).resolve().with_name("methods_evidence.py")
    try:
        spec = importlib.util.spec_from_file_location("q9_methods_evidence_for_chapter_audit", str(path))
        if spec is None or spec.loader is None:
            raise ImportError("no loader for " + str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except (OSError, ImportError, ValueError) as error:
        raise RuntimeFailure("Cannot import sibling methods_evidence.py: %s" % error)


def output_collision(output, primary, materials, evidence_dir):
    """Reject every obvious alias of an input before any report is written."""
    target = canonical(output)
    if output.exists() and output.is_dir():
        raise RuntimeFailure("--output must name a file, not a directory: %s" % output)
    candidates = list(primary)
    candidates.extend([
        evidence_dir / LEDGER_NAME,
        evidence_dir / COVERAGE_NAME,
        evidence_dir / LEDGER_REPORT_NAME,
        Path(__file__).resolve(),
        Path(__file__).resolve().with_name("methods_evidence.py"),
    ])
    # An output placed in the materials tree must not replace a source file.
    try:
        for directory, dirnames, filenames in os.walk(str(materials), topdown=True, followlinks=False):
            dirnames[:] = sorted(dirnames)
            for filename in sorted(filenames):
                candidates.append(Path(directory) / filename)
    except OSError as error:
        raise RuntimeFailure("Cannot inspect materials for output collision: %s" % error)
    seen = set()
    for path in candidates:
        key = canonical(path)
        if key in seen:
            continue
        seen.add(key)
        if key == target:
            raise RuntimeFailure("--output must be distinct from every input; collision with %s" % path)
        if output.exists():
            try:
                if path.exists() and os.path.samefile(str(output), str(path)):
                    raise RuntimeFailure("--output must not overwrite an input through a hard-link alias: %s" % path)
            except OSError as error:
                raise RuntimeFailure("Cannot compare output with input %s: %s" % (path, error))


def atomic_write_json(path, value):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        fd, temporary_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(data)
            os.replace(str(temporary), str(path))
        finally:
            if temporary.exists():
                temporary.unlink()
    except (OSError, ValueError, TypeError) as error:
        raise RuntimeFailure("Cannot write audit report %s: %s" % (path, error))


def numeric_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, ArithmeticError):
        return None


def typed_numerically_equal(left, right):
    """Match ledger value semantics: bool/string types do not coerce."""
    left_number = numeric_value(left)
    right_number = numeric_value(right)
    if left_number is not None or right_number is not None:
        return left_number is not None and right_number is not None and left_number == right_number
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, str) or isinstance(right, str):
        return isinstance(left, str) and isinstance(right, str) and left == right
    return type(left) is type(right) and left == right


def value_surfaces(value, quote):
    if not isinstance(quote, str):
        return False
    if isinstance(value, bool):
        literal = "true" if value else "false"
        return re.search(r"(?<![A-Za-z])" + literal + r"(?![A-Za-z])", quote, re.IGNORECASE) is not None
    number = numeric_value(value)
    if number is not None:
        for match in NUMERIC_RE.finditer(quote):
            token = match.group(0)
            try:
                candidate = Decimal(token)
            except (InvalidOperation, ValueError):
                continue
            if candidate.is_finite() and candidate == number:
                return True
        return False
    if isinstance(value, str):
        return bool(value) and value in quote
    return False


def type_matches(value, declaration):
    if declaration is None:
        return True
    declarations = declaration if isinstance(declaration, list) else [declaration]
    for kind in declarations:
        if kind == "string" and isinstance(value, str):
            return True
        if kind == "boolean" and isinstance(value, bool):
            return True
        if kind == "null" and value is None:
            return True
        if kind == "array" and isinstance(value, list):
            return True
        if kind == "object" and isinstance(value, dict):
            return True
        if kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            if not isinstance(value, float) or math.isfinite(value):
                return True
    return False


def _contract_name(name, location, errors):
    if not nonempty(name):
        add_error(errors, "contract_field_name", "Output contract field names must be non-empty strings.", location)
        return None
    return name


def _contract_type(spec, location, errors):
    """Return a JSON-Schema type declaration, validating its shape if present."""
    if not isinstance(spec, dict) or "type" not in spec:
        return None
    declaration = spec["type"]
    values = declaration if isinstance(declaration, list) else [declaration]
    if not values or any(not isinstance(item, str) or item not in JSON_TYPES for item in values):
        add_error(errors, "contract_type", "Declared JSON-Schema type must be a supported string or non-empty array.", location + ".type")
        return None
    return declaration


def derive_contract(contract):
    """Derive top-level field names/specs from the documented common forms.

    Returns (fields, is_json_schema, top_level_type, errors).  ``fields`` maps
    names to their property/field specification (or None for a bare name).
    """
    errors = []
    fields = {}
    schema = False
    top_type = None

    def put(name, spec, location):
        name = _contract_name(name, location, errors)
        if name is None:
            return
        if name in fields:
            add_error(errors, "contract_duplicate_field", "Duplicate output contract field: " + name, location)
            return
        if spec is not None and not isinstance(spec, (dict, str, bool)):
            add_error(errors, "contract_field_spec", "Field specification must be an object, string, boolean, or null.", location)
            return
        fields[name] = spec
        _contract_type(spec, location, errors)

    def add_names(value, location):
        if not isinstance(value, list):
            add_error(errors, "contract_fields", "Contract field names must be an array.", location)
            return
        for index, name in enumerate(value):
            put(name, None, location + "[" + str(index) + "]")

    if isinstance(contract, list):
        add_names(contract, "output_contract")
    elif not isinstance(contract, dict):
        add_error(errors, "contract_schema", "output_contract must be an object or a list of field names.", "output_contract")
    elif "properties" in contract or "$schema" in contract or (
        contract.get("type") == "object" and "fields" not in contract and "required_fields" not in contract
    ):
        schema = True
        if "type" in contract:
            top_type = contract["type"]
            values = top_type if isinstance(top_type, list) else [top_type]
            if not values or any(not isinstance(item, str) or item not in JSON_TYPES for item in values):
                add_error(errors, "contract_type", "Top-level JSON-Schema type is invalid.", "output_contract.type")
                top_type = None
        properties = contract.get("properties", {})
        if not isinstance(properties, dict):
            add_error(errors, "contract_schema", "JSON-Schema properties must be an object.", "output_contract.properties")
            properties = {}
        for name in sorted(properties):
            put(name, properties[name], "output_contract.properties." + str(name))
        if "required" in contract:
            required = contract["required"]
            if not isinstance(required, list):
                add_error(errors, "contract_schema", "JSON-Schema required must be an array.", "output_contract.required")
            else:
                for index, name in enumerate(required):
                    if not nonempty(name):
                        put(name, None, "output_contract.required[" + str(index) + "]")
                    elif name not in fields:
                        put(name, None, "output_contract.required[" + str(index) + "]")
        if "fields" in contract or "required_fields" in contract or "optional_fields" in contract:
            add_error(errors, "contract_schema", "Do not mix JSON-Schema properties with alternate field forms.", "output_contract")
    elif "fields" in contract:
        raw_fields = contract["fields"]
        if isinstance(raw_fields, dict):
            for name in sorted(raw_fields):
                put(name, raw_fields[name], "output_contract.fields." + str(name))
        elif isinstance(raw_fields, list):
            for index, item in enumerate(raw_fields):
                location = "output_contract.fields[" + str(index) + "]"
                if isinstance(item, str):
                    put(item, None, location)
                elif isinstance(item, dict) and "name" in item:
                    put(item["name"], item, location)
                else:
                    add_error(errors, "contract_fields", "A fields list item must be a name or an object with name.", location)
        else:
            add_error(errors, "contract_fields", "fields must be a mapping or a list.", "output_contract.fields")
        for key in ("required_fields", "optional_fields"):
            if key in contract:
                add_names(contract[key], "output_contract." + key)
    elif "required_fields" in contract or "optional_fields" in contract:
        for key in ("required_fields", "optional_fields"):
            if key in contract:
                add_names(contract[key], "output_contract." + key)
    else:
        # A plain mapping is intentionally last: a malformed known schema must
        # not silently turn into a field named "properties" or "fields".
        reserved = {"$schema", "type", "required", "title", "description"}
        if contract and set(contract).issubset(reserved):
            add_error(errors, "contract_schema", "Unsupported or incomplete output_contract schema.", "output_contract")
        else:
            for name in sorted(contract):
                put(name, contract[name], "output_contract." + str(name))
    return fields, schema, top_type, errors


class AuditContext:
    def __init__(self, chapter, candidates, source_root, texts, hashes, sibling):
        self.chapter = chapter
        self.candidates = candidates
        self.source_root = source_root
        self.texts = texts
        self.hashes = hashes
        self.sibling = sibling
        self.errors = []
        self.warnings = []
        self.quote_cache = {}
        self.quote_spans = set()
        self.gap_marker_spans = []
        self.direct_count = 0
        self.numeric_count = 0
        self.unmapped_numeric = 0

    def chapter_quote(self, quote, location):
        if not nonempty(quote):
            add_error(self.errors, "chapter_quote_required", "chapter_quote must be a non-empty exact string.", location + ".chapter_quote")
            return None
        if quote not in self.quote_cache:
            occurrences = []
            start = self.chapter.find(quote)
            while start >= 0:
                occurrences.append((start, start + len(quote)))
                start = self.chapter.find(quote, start + 1)
            self.quote_cache[quote] = occurrences
        occurrences = self.quote_cache[quote]
        if not occurrences:
            add_error(self.errors, "chapter_quote_not_found", "chapter_quote does not occur verbatim in the chapter.", location + ".chapter_quote")
            return None
        if len(occurrences) != 1:
            add_error(self.errors, "chapter_quote_not_unique", "chapter_quote must occur exactly once in the chapter.", location + ".chapter_quote")
            return None
        span = occurrences[0]
        self.quote_spans.add(span)
        return span

    def candidate(self, cid, location):
        if not isinstance(cid, str) or not cid:
            add_error(self.errors, "candidate_id", "candidate_ids entries must be non-empty strings.", location)
            return None
        candidate = self.candidates.get(cid)
        if candidate is None:
            add_error(self.errors, "unknown_candidate", "Evidence references an unknown candidate id: " + cid, location)
            return None
        status = candidate.get("status")
        if status == "rejected":
            add_error(self.errors, "candidate_rejected", "A rejected candidate cannot support a chapter record: " + cid, location)
        elif status != "reviewed":
            add_error(self.errors, "candidate_unreviewed", "Supporting candidate must have reviewed status: " + cid, location)
        return candidate

    def direct_evidence(self, evidence, location):
        if not isinstance(evidence, dict):
            add_error(self.errors, "direct_evidence_type", "Direct evidence must be an object.", location)
            return
        missing = sorted(EVIDENCE_FIELDS - set(evidence))
        if missing:
            add_error(self.errors, "direct_evidence_fields", "Direct evidence is missing fields: " + ", ".join(missing), location)
            return
        self.direct_count += 1
        source_value = evidence.get("source_path")
        parts = self.sibling.source_path_parts(source_value)
        if parts is None:
            add_error(self.errors, "direct_source_path", "Direct source_path must be a normalized relative POSIX path inside materials.", location + ".source_path")
        start = evidence.get("line_start")
        end = evidence.get("line_end")
        if not valid_int(start) or not valid_int(end) or end < start:
            add_error(self.errors, "direct_line_range", "Direct evidence line bounds must be positive and ordered.", location)
        for key in ("page_start", "page_end"):
            page = evidence.get(key)
            if page is not None and not valid_int(page):
                add_error(self.errors, "direct_page_type", key + " must be null or a positive integer.", location + "." + key)
        quote = evidence.get("quote")
        if not isinstance(quote, str) or not quote:
            add_error(self.errors, "direct_quote_type", "Direct evidence quote must be a non-empty verbatim string.", location + ".quote")
        for key in ("quote_sha256", "file_sha256"):
            if not isinstance(evidence.get(key), str) or not HEX64.fullmatch(evidence[key]):
                add_error(self.errors, "direct_sha256_format", key + " must be 64 lowercase hexadecimal characters.", location + "." + key)
        if parts is None:
            return
        relative = source_value
        source = self.source_root.joinpath(*parts)
        try:
            resolved = source.resolve(strict=True)
            resolved.relative_to(self.source_root)
        except (OSError, ValueError):
            add_error(self.errors, "direct_source_missing", "Direct evidence source is missing or escapes materials: " + relative, location + ".source_path")
            return
        if source.is_symlink() or not source.is_file() or relative not in self.texts:
            add_error(self.errors, "direct_source_not_inventoried", "Direct source is not an inventoried UTF-8 text-like material: " + relative, location + ".source_path")
            return
        text = self.texts[relative]
        if evidence.get("file_sha256") != self.hashes[relative]:
            add_error(self.errors, "direct_file_hash_mismatch", "file_sha256 does not match current source bytes.", location + ".file_sha256")
        if isinstance(quote, str) and quote and isinstance(evidence.get("quote_sha256"), str):
            actual_quote_hash = hashlib.sha256(quote.encode("utf-8")).hexdigest()
            if evidence.get("quote_sha256") != actual_quote_hash:
                add_error(self.errors, "direct_quote_hash_mismatch", "quote_sha256 does not match quote encoded as UTF-8.", location + ".quote_sha256")
        if not valid_int(start) or not valid_int(end):
            return
        lines = text.split("\n")
        if end > len(lines) or end < start:
            add_error(self.errors, "direct_line_out_of_range", "Direct evidence line range is outside the source.", location)
            return
        segment = "\n".join(lines[start - 1:end])
        if not isinstance(quote, str) or not quote or quote not in text or quote not in segment:
            add_error(self.errors, "direct_quote_not_found", "Direct quote must occur verbatim in the cited source and line range.", location + ".quote")
            return
        offsets = [0]
        for match in re.finditer("\n", text):
            offsets.append(match.end())
        absolute = offsets[start - 1] + segment.find(quote)
        breaks = [match.start() for match in re.finditer("\f", text)]
        if breaks:
            page_start = bisect.bisect_right(breaks, absolute) + 1
            page_end = bisect.bisect_right(breaks, absolute + len(quote) - 1) + 1
            if evidence.get("page_start") != page_start or evidence.get("page_end") != page_end:
                add_error(self.errors, "direct_page_mismatch", "Direct form-feed page positions do not match the quote.", location)
        elif evidence.get("page_start") is not None or evidence.get("page_end") is not None:
            add_error(self.errors, "direct_unexpected_page", "Pages must be null when the source has no form feed.", location)

    def evidence(self, value, location):
        if not isinstance(value, dict):
            add_error(self.errors, "evidence_type", "Evidence must be an object with candidate_ids and direct arrays.", location)
            return []
        candidate_ids = value.get("candidate_ids")
        direct = value.get("direct")
        if not isinstance(candidate_ids, list):
            add_error(self.errors, "candidate_ids_type", "candidate_ids must be an array.", location + ".candidate_ids")
            candidate_ids = []
        if not isinstance(direct, list):
            add_error(self.errors, "direct_type", "direct must be an array.", location + ".direct")
            direct = []
        if not candidate_ids and not direct:
            add_error(self.errors, "empty_evidence", "At least one candidate id or direct evidence record is required.", location)
        seen = set()
        valid_ids = []
        for index, cid in enumerate(candidate_ids):
            item_location = location + ".candidate_ids[" + str(index) + "]"
            if isinstance(cid, str) and cid in seen:
                add_error(self.errors, "duplicate_candidate_reference", "A candidate id may be listed only once per evidence object.", item_location)
                continue
            if isinstance(cid, str):
                seen.add(cid)
                valid_ids.append(cid)
            self.candidate(cid, item_location)
        for index, item in enumerate(direct):
            self.direct_evidence(item, location + ".direct[" + str(index) + "]")
        return valid_ids

    def scan_numeric(self):
        excluded = []
        offset = 0
        for line in self.chapter.splitlines(True):
            content = line.rstrip("\r\n")
            heading = HEADING_RE.match(content)
            if heading:
                # Only a structural heading number is excluded; other numbers
                # in a heading remain auditable claims.
                match = re.match(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", content[heading.end():])
                if match:
                    start = heading.end() + match.start()
                    end = heading.end() + match.end()
                    excluded.append((offset + start, offset + end))
            else:
                ordered = ORDERED_RE.match(content)
                if ordered:
                    start, end = ordered.span("number")
                    if ordered.group("punct") == ".":
                        end += 1
                    excluded.append((offset + start, offset + end))
            offset += len(line)
        for match in NUMERIC_RE.finditer(self.chapter):
            start, end = match.span()
            if any(start < stop and end > begin for begin, stop in excluded):
                continue
            if any(start >= begin and end <= stop for begin, stop in self.gap_marker_spans):
                continue
            self.numeric_count += 1
            if any(start >= begin and end <= stop for begin, stop in self.quote_spans):
                continue
            self.unmapped_numeric += 1
            line_number = self.chapter.count("\n", 0, start) + 1
            previous_newline = self.chapter.rfind("\n", 0, start)
            column = start - previous_newline
            add_error(
                self.errors, "unmapped_numeric_claim",
                "Numeric occurrence %r is outside every mapped chapter_quote span." % match.group(0),
                "chapter:" + str(line_number) + ":" + str(column),
                token=match.group(0), start=start, end=end,
            )


def unique_id(record, seen, location, errors, kind):
    value = record.get("id")
    if not nonempty(value):
        add_error(errors, kind + "_id", kind + " id must be a non-empty string.", location + ".id")
        return None
    if value in seen:
        add_error(errors, "duplicate_" + kind + "_id", "Duplicate " + kind + " id: " + value, location + ".id")
        return value
    seen.add(value)
    return value


def check_rationale(record, location, errors, kind="record"):
    if not nonempty(record.get("rationale")):
        add_error(errors, kind + "_rationale", "rationale must be a non-empty string.", location + ".rationale")


def substantive_rationale(value):
    if not nonempty(value):
        return False
    text = value.strip()
    generic = {
        "n/a", "na", "none", "not applicable", "not-applicable", "irrelevant",
        "不适用", "无", "没有",
    }
    if text.casefold().rstrip(".。!！") in generic:
        return False
    # A short bare label is not an explanation.  This threshold is deliberately
    # modest so Chinese rationales and concise English explanations both work.
    return len(text) >= 12 and bool(re.search(r"[A-Za-z0-9\u3400-\u9fff]", text))


def validate_gaps(raw, chapter, ctx):
    gaps = raw if isinstance(raw, list) else []
    if not isinstance(raw, list):
        add_error(ctx.errors, "gaps_type", "gaps must be an array.", "gaps")
    seen = set()
    registered = {}
    for index, gap in enumerate(gaps):
        location = "gaps[" + str(index) + "]"
        if not isinstance(gap, dict):
            add_error(ctx.errors, "gap_type", "Each gap must be an object.", location)
            continue
        gap_id = unique_id(gap, seen, location, ctx.errors, "gap")
        kind = gap.get("kind")
        if not isinstance(kind, str) or kind not in GAP_KINDS:
            add_error(ctx.errors, "gap_kind", "Gap kind must be material_gap, author_confirm, or source_conflict.", location + ".kind")
        if not nonempty(gap.get("question")):
            add_error(ctx.errors, "gap_question", "Gap question must be non-empty.", location + ".question")
        marker = gap.get("chapter_marker")
        if not isinstance(marker, str) or not marker:
            add_error(ctx.errors, "gap_marker", "chapter_marker must be a non-empty exact marker string.", location + ".chapter_marker")
            continue
        full = GAP_FULL_RE.fullmatch(marker)
        if full is None:
            add_error(ctx.errors, "gap_marker_format", "chapter_marker must be a complete explicit gap marker.", location + ".chapter_marker")
        elif not full.group("body").strip():
            add_error(ctx.errors, "gap_marker_format", "chapter_marker must contain a non-empty question or gap description.", location + ".chapter_marker")
        elif isinstance(kind, str) and kind in GAP_LABELS and full.group("label") != GAP_LABELS[kind]:
            add_error(ctx.errors, "gap_marker_kind", "Gap kind and chapter_marker label disagree.", location + ".chapter_marker")
        if marker in registered:
            add_error(ctx.errors, "duplicate_gap_marker_registration", "The same chapter marker is registered more than once.", location + ".chapter_marker")
        else:
            registered[marker] = (gap_id, kind, location)
        occurrences = []
        start = chapter.find(marker)
        while start >= 0:
            occurrences.append(start)
            start = chapter.find(marker, start + 1)
        if not occurrences:
            add_error(ctx.errors, "missing_gap_marker", "Registered chapter_marker does not occur in the chapter.", location + ".chapter_marker")
        elif len(occurrences) > 1:
            add_error(ctx.errors, "duplicate_gap_marker", "Registered chapter_marker must occur exactly once.", location + ".chapter_marker")
        else:
            # A disclosed gap is not an asserted result. Exclude its marker from
            # numeric-claim and generic-placeholder scans; the registry and
            # ledger review remain responsible for the underlying conflict.
            ctx.gap_marker_spans.append((occurrences[0], occurrences[0] + len(marker)))
        if gap_id is not None:
            add_warning(ctx.warnings, "disclosed_gap", "Disclosed material/author/conflict gap remains.", location, gap_id=gap_id, kind=kind)
    for match in GAP_MARKER_RE.finditer(chapter):
        marker = match.group(0)
        if marker not in registered:
            add_error(ctx.errors, "unregistered_gap_marker", "Every explicit chapter gap marker must be registered exactly.", "chapter:" + str(match.start()), marker=marker)
    # Catch an unterminated or otherwise malformed explicit marker rather than
    # silently treating it as ordinary prose.
    for start in GAP_START_RE.finditer(chapter):
        if not any(match.start() == start.start() for match in GAP_MARKER_RE.finditer(chapter)):
            add_error(ctx.errors, "malformed_gap_marker", "Explicit gap marker is not closed with ] on the same line.", "chapter:" + str(start.start()))
    return seen, registered


def validate_requirements(raw, gap_ids, ctx):
    requirements = raw if isinstance(raw, list) else []
    if not isinstance(raw, list):
        add_error(ctx.errors, "requirements_type", "requirements must be an array.", "requirements")
    seen = set()
    dimensions_seen = set()
    for index, requirement in enumerate(requirements):
        location = "requirements[" + str(index) + "]"
        if not isinstance(requirement, dict):
            add_error(ctx.errors, "requirement_type", "Each requirement must be an object.", location)
            continue
        unique_id(requirement, seen, location, ctx.errors, "requirement")
        dimension = requirement.get("dimension")
        if not isinstance(dimension, str) or dimension not in set(DIMENSIONS) | {"case_specific"}:
            add_error(ctx.errors, "requirement_dimension", "Unknown requirement dimension.", location + ".dimension")
        else:
            dimensions_seen.add(dimension)
        status = requirement.get("status")
        if not isinstance(status, str) or status not in REQUIREMENT_STATUSES:
            add_error(ctx.errors, "requirement_status", "Requirement status must be covered, gap, or not_applicable.", location + ".status")
        check_rationale(requirement, location, ctx.errors, "requirement")
        if status == "covered":
            ctx.chapter_quote(requirement.get("chapter_quote"), location)
            ctx.evidence(requirement.get("evidence"), location + ".evidence")
        elif status == "gap":
            gap_id = requirement.get("gap_id")
            if not nonempty(gap_id):
                add_error(ctx.errors, "requirement_gap_id", "A gap requirement must name an existing gap_id.", location + ".gap_id")
            elif gap_id not in gap_ids:
                add_error(ctx.errors, "unknown_gap_id", "Requirement references an unknown gap_id: " + gap_id, location + ".gap_id")
            add_warning(ctx.warnings, "requirement_gap", "Requirement remains an explicitly disclosed gap.", location, requirement_id=requirement.get("id"), gap_id=gap_id)
        elif status == "not_applicable":
            if not substantive_rationale(requirement.get("rationale")):
                add_error(ctx.errors, "not_applicable_rationale", "not_applicable requires a substantive explanatory rationale.", location + ".rationale")
            if requirement.get("chapter_quote") not in (None, "") or requirement.get("evidence") not in (None, {}, []):
                add_error(ctx.errors, "not_applicable_content", "not_applicable must not introduce chapter content or evidence.", location)
    for dimension in DIMENSIONS:
        if dimension not in dimensions_seen:
            add_error(ctx.errors, "missing_requirement_dimension", "Requirements must consider dimension at least once: " + dimension, "requirements")


def validate_parameters(raw, ctx):
    parameters = raw if isinstance(raw, list) else []
    if not isinstance(raw, list):
        add_error(ctx.errors, "parameters_type", "parameters must be an array.", "parameters")
    seen = set()
    for index, parameter in enumerate(parameters):
        location = "parameters[" + str(index) + "]"
        if not isinstance(parameter, dict):
            add_error(ctx.errors, "parameter_type", "Each parameter must be an object.", location)
            continue
        unique_id(parameter, seen, location, ctx.errors, "parameter")
        name = parameter.get("name")
        if not nonempty(name):
            add_error(ctx.errors, "parameter_name", "Parameter name must be non-empty.", location + ".name")
        value = parameter.get("value")
        value_ok = True
        try:
            # The sibling's scalar rule accepts finite numbers, strings, bools.
            value_ok = ctx.sibling.is_scalar(value)
        except (AttributeError, TypeError):
            value_ok = False
        if not value_ok:
            add_error(ctx.errors, "parameter_value_type", "Parameter value must be a finite scalar.", location + ".value")
        unit = parameter.get("unit")
        if "unit" not in parameter:
            add_error(ctx.errors, "parameter_unit", "Parameter records must include unit, using null when no unit is stated.", location + ".unit")
        if unit is not None and not nonempty(unit):
            add_error(ctx.errors, "parameter_unit", "unit must be null or a non-empty string.", location + ".unit")
        if not nonempty(parameter.get("scope")):
            add_error(ctx.errors, "parameter_scope", "Parameter scope must be non-empty.", location + ".scope")
        check_rationale(parameter, location, ctx.errors, "parameter")
        quote = parameter.get("chapter_quote")
        ctx.chapter_quote(quote, location)
        if value_ok and isinstance(quote, str) and not value_surfaces(value, quote):
            add_error(ctx.errors, "parameter_value_surface", "Parameter value must surface verbatim or as a numerically equal token in chapter_quote.", location + ".value")
        if isinstance(unit, str) and unit and isinstance(quote, str) and unit not in quote:
            add_error(ctx.errors, "parameter_unit_surface", "A non-null parameter unit must surface in chapter_quote.", location + ".unit")
        ids = ctx.evidence(parameter.get("evidence"), location + ".evidence")
        for cid in ids:
            candidate = ctx.candidates.get(cid)
            if not isinstance(candidate, dict):
                continue
            if candidate.get("kind") != "parameter":
                add_error(ctx.errors, "parameter_candidate_kind", "A parameter mapping candidate must have parameter kind: " + cid, location + ".evidence")
            if candidate.get("name") != name:
                add_error(ctx.errors, "parameter_candidate_name", "Parameter candidate name does not match the mapped name: " + cid, location + ".evidence")
            if value_ok and not typed_numerically_equal(candidate.get("value"), value):
                add_error(ctx.errors, "parameter_value_mismatch", "Candidate value is not typed/numerically equal to the mapped parameter value: " + cid, location + ".value")


def validate_steps(raw, ctx):
    steps = raw if isinstance(raw, list) else []
    if not isinstance(raw, list):
        add_error(ctx.errors, "steps_type", "steps must be an array.", "steps")
    seen = set()
    orders = []
    for index, step in enumerate(steps):
        location = "steps[" + str(index) + "]"
        if not isinstance(step, dict):
            add_error(ctx.errors, "step_type", "Each step must be an object.", location)
            continue
        unique_id(step, seen, location, ctx.errors, "step")
        order = step.get("order")
        orders.append(order)
        if not valid_int(order):
            add_error(ctx.errors, "step_order", "Step order must be a positive integer.", location + ".order")
        for field in ("input", "operation", "output", "decision"):
            value = step.get(field)
            if not nonempty(value):
                add_error(ctx.errors, "missing_step_" + field, "Step " + field + " must be non-empty.", location + "." + field)
            elif field == "decision" and re.fullmatch(r"(?i)(?:n/?a|not applicable|none)[.!。]?", value.strip()):
                add_error(ctx.errors, "step_decision_not_applicable", "A not-applicable decision must explicitly explain why it is not applicable.", location + ".decision")
        check_rationale(step, location, ctx.errors, "step")
        ctx.chapter_quote(step.get("chapter_quote"), location)
        ctx.evidence(step.get("evidence"), location + ".evidence")
    if orders != list(range(1, len(steps) + 1)):
        add_error(ctx.errors, "step_order_sequence", "Step orders must be consecutive and listed as 1..N without gaps or reordering.", "steps")


def normalized_text(value):
    return " ".join(value.strip().split()).casefold() if isinstance(value, str) else ""


def validate_data_roles(raw, ctx):
    roles = raw if isinstance(raw, list) else []
    if not isinstance(raw, list):
        add_error(ctx.errors, "data_roles_type", "data_roles must be an array.", "data_roles")
    seen = set()
    equivalents = {}
    for index, role_record in enumerate(roles):
        location = "data_roles[" + str(index) + "]"
        if not isinstance(role_record, dict):
            add_error(ctx.errors, "data_role_type", "Each data role must be an object.", location)
            continue
        unique_id(role_record, seen, location, ctx.errors, "data_role")
        role = role_record.get("role")
        if not isinstance(role, str) or role not in ROLES:
            add_error(ctx.errors, "invalid_data_role", "Data role must be train, validation, or test.", location + ".role")
        for field in ("purpose", "conditions"):
            if not nonempty(role_record.get(field)):
                add_error(ctx.errors, "data_role_" + field, "Data role " + field + " must be non-empty.", location + "." + field)
        check_rationale(role_record, location, ctx.errors, "data_role")
        ctx.chapter_quote(role_record.get("chapter_quote"), location)
        ctx.evidence(role_record.get("evidence"), location + ".evidence")
        equivalent = (
            role,
            normalized_text(role_record.get("purpose")),
            normalized_text(role_record.get("conditions")),
        )
        if all(isinstance(item, str) for item in equivalent):
            if equivalent in equivalents:
                add_error(ctx.errors, "duplicate_data_role", "Equivalent data role records are duplicated.", location, duplicate_of=equivalents[equivalent])
            else:
                equivalents[equivalent] = location


def validate_result(case, result, map_value, gaps, errors, warnings):
    case_id = None
    if not isinstance(case, dict):
        add_error(errors, "case_type", "case.json must contain an object.", "case")
    else:
        case_id = case.get("case_id")
        if not nonempty(case_id):
            add_error(errors, "case_id_missing", "case.json must contain a non-empty case_id.", "case.case_id")
        if isinstance(map_value, dict) and map_value.get("case_id") != case_id:
            add_error(errors, "map_case_id_mismatch", "Map case_id must equal the actual case_id.", "map.case_id")
        if "output_contract" not in case:
            add_error(errors, "output_contract_missing", "case.json must contain the original output_contract.", "case.output_contract")
        else:
            fields, schema, top_type, contract_errors = derive_contract(case["output_contract"])
            errors.extend(contract_errors)
            if not isinstance(result, dict):
                add_error(errors, "result_type", "result.json must contain a top-level object.", "result")
            else:
                if top_type is not None and not type_matches(result, top_type):
                    add_error(errors, "result_type_mismatch", "result.json does not satisfy the declared top-level JSON-Schema type.", "result")
                for name in sorted(fields):
                    if name not in result:
                        add_error(errors, "missing_contract_field", "result.json is missing original output_contract field: " + name, "result." + name)
                        continue
                    declaration = None
                    spec = fields[name]
                    if isinstance(spec, dict) and "type" in spec:
                        declaration = spec.get("type") if isinstance(spec.get("type"), (str, list)) else None
                    elif isinstance(spec, str) and spec in JSON_TYPES:
                        declaration = spec
                    if declaration is not None and not type_matches(result[name], declaration):
                        add_error(errors, "result_field_type", "result field %s does not satisfy its declared top-level type." % name, "result." + name)
    if not isinstance(result, dict):
        return case_id
    if "case_id" not in result:
        add_error(errors, "missing_case_id", "result.json must contain actual case_id.", "result.case_id")
    elif case_id is not None and result.get("case_id") != case_id:
        add_error(errors, "case_id_mismatch", "result.json case_id does not match case.json.", "result.case_id")
    if result.get("status") == "success" and gaps:
        add_warning(warnings, "success_with_disclosed_gaps", "Success is reported while disclosed gaps remain; this is a warning, not automatic failure.", "result.status")
    return case_id


def validate_result_chapter_path(result, result_path, chapter_path, errors):
    """Link an unambiguous path-valued result.chapter to the audited chapter.

    The boolean return value records whether the path check applied. Other
    contract field names and inline chapter content retain their prior handling.
    """
    if not isinstance(result, dict):
        return False
    value = result.get("chapter")
    if not isinstance(value, str) or not value or "\n" in value or "\r" in value:
        return False
    try:
        if Path(value).suffix.casefold() not in CHAPTER_PATH_SUFFIXES:
            return False
        declared = Path(value).expanduser()
        if not declared.is_absolute():
            declared = result_path.parent / declared
        resolved = declared.resolve(strict=True)
        if not resolved.is_file():
            raise OSError("not a regular file")
    except (OSError, RuntimeError, ValueError):
        add_error(
            errors, "result_chapter_artifact_missing",
            "A path-valued result.chapter must resolve to an existing regular chapter file.",
            "result.chapter",
        )
        return True

    same = os.path.normcase(str(resolved)) == os.path.normcase(str(chapter_path))
    if not same:
        try:
            same = os.path.samefile(str(resolved), str(chapter_path))
        except OSError:
            same = False
    if not same:
        add_error(
            errors, "result_chapter_artifact_mismatch",
            "result.chapter must identify the same file supplied as --chapter.",
            "result.chapter",
        )
    return True


def sorted_items(items):
    return sorted(items, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def run(args):
    chapter_path = existing_file(Path(args.chapter), "--chapter")
    map_path = existing_file(Path(args.map), "--map")
    case_path = existing_file(Path(args.case), "--case")
    result_path = existing_file(Path(args.result), "--result")
    materials = existing_directory(Path(args.materials), "--materials")
    evidence_dir = existing_directory(Path(args.evidence_dir), "--evidence-dir")
    if canonical(materials) == canonical(evidence_dir):
        raise RuntimeFailure("--evidence-dir must differ from --materials")
    output = Path(args.output).expanduser()
    output_collision(output, [chapter_path, map_path, case_path, result_path], materials, evidence_dir)

    try:
        chapter_bytes = chapter_path.read_bytes()
        chapter = chapter_bytes.decode("utf-8-sig", errors="strict")
    except (OSError, UnicodeError) as error:
        raise RuntimeFailure("Cannot read --chapter as UTF-8: %s" % error)
    chapter_sha256 = hashlib.sha256(chapter_bytes).hexdigest()
    errors = []
    warnings = []
    map_value = load_json(map_path, "map", errors)
    case = load_json(case_path, "case", errors)
    result = load_json(result_path, "result", errors)
    ledger = load_json(evidence_dir / LEDGER_NAME, "ledger", errors, missing_is_runtime=False)
    coverage = load_json(evidence_dir / COVERAGE_NAME, "coverage", errors, missing_is_runtime=False)

    sibling = load_sibling()
    try:
        source_root, _, _, texts, hashes = sibling.collect_materials(materials, evidence_dir)
    except (OSError, ValueError) as error:
        raise RuntimeFailure("Cannot inventory --materials: %s" % error)

    try:
        ledger_report = sibling.validate_ledger(materials, evidence_dir, ledger, coverage)
    except (OSError, ValueError) as error:
        raise RuntimeFailure("Ledger validation failed at runtime: %s" % error)
    errors.extend(ledger_report.get("errors", []))
    warnings.extend(ledger_report.get("warnings", []))

    candidates = {}
    if isinstance(ledger, dict) and isinstance(ledger.get("candidates"), list):
        for candidate in ledger["candidates"]:
            if isinstance(candidate, dict) and isinstance(candidate.get("id"), str) and candidate["id"] not in candidates:
                candidates[candidate["id"]] = candidate
    ctx = AuditContext(chapter, candidates, source_root, texts, hashes, sibling)
    gaps = []
    gap_ids = set()
    if isinstance(map_value, dict):
        missing_map_fields = sorted({"schema_version", "case_id", "requirements", "parameters", "steps", "data_roles", "gaps"} - set(map_value))
        if missing_map_fields:
            add_error(ctx.errors, "map_fields", "Map is missing required top-level fields: " + ", ".join(missing_map_fields), "map")
        if map_value.get("schema_version") != MAP_SCHEMA_VERSION:
            add_error(ctx.errors, "map_schema_version", "Map schema_version must be 1.0.", "map.schema_version")
        if not nonempty(map_value.get("case_id")):
            add_error(ctx.errors, "map_case_id", "Map case_id must be a non-empty string.", "map.case_id")
        raw_gaps = map_value.get("gaps", [])
        gaps = raw_gaps if isinstance(raw_gaps, list) else []
        gap_ids, _ = validate_gaps(raw_gaps, chapter, ctx)
        validate_requirements(map_value.get("requirements", []), gap_ids, ctx)
        validate_parameters(map_value.get("parameters", []), ctx)
        validate_steps(map_value.get("steps", []), ctx)
        validate_data_roles(map_value.get("data_roles", []), ctx)
        ctx.scan_numeric()
    else:
        add_error(ctx.errors, "map_type", "chapter map must be a JSON object.", "map")
    for match in PLACEHOLDER_RE.finditer(chapter):
        if any(match.start() >= begin and match.end() <= stop for begin, stop in ctx.gap_marker_spans):
            continue
        add_error(ctx.errors, "placeholder_text", "Common TODO/TBD/placeholder text outside a registered gap marker is not allowed in a final chapter.", "chapter:" + str(match.start()), text=match.group(0))

    errors.extend(ctx.errors)
    warnings.extend(ctx.warnings)
    case_id = validate_result(case, result, map_value, gaps, errors, warnings)
    chapter_artifact_path_checked = validate_result_chapter_path(
        result, result_path, chapter_path, errors,
    )

    errors = sorted_items(errors)
    warnings = sorted_items(warnings)
    counts = {
        "requirements": len(map_value.get("requirements", [])) if isinstance(map_value, dict) and isinstance(map_value.get("requirements", []), list) else 0,
        "parameters": len(map_value.get("parameters", [])) if isinstance(map_value, dict) and isinstance(map_value.get("parameters", []), list) else 0,
        "steps": len(map_value.get("steps", [])) if isinstance(map_value, dict) and isinstance(map_value.get("steps", []), list) else 0,
        "data_roles": len(map_value.get("data_roles", [])) if isinstance(map_value, dict) and isinstance(map_value.get("data_roles", []), list) else 0,
        "gaps": len(gaps),
        "candidates": len(candidates),
        "direct_evidence": ctx.direct_count,
        "numeric_tokens": ctx.numeric_count,
        "unmapped_numeric_claims": ctx.unmapped_numeric,
        "errors": len(errors),
        "warnings": len(warnings),
    }
    report = {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "tool": "chapter-audit-v2",
        "valid": not errors,
        "notice": "Mechanical mapping, evidence, and contract audit only; not scientific correctness or prose quality proof.",
        "chapter_sha256": chapter_sha256,
        "chapter_artifact_path_checked": chapter_artifact_path_checked,
        "case_id": case_id,
        "counts": counts,
        "checked": dict(counts),
        "errors": errors,
        "warnings": warnings,
    }
    atomic_write_json(output, report)
    summary = {
        "valid": report["valid"],
        "errors": len(errors),
        "warnings": len(warnings),
        "chapter_sha256": chapter_sha256,
        "output": str(output.resolve(strict=False)),
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if report["valid"] else 1


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--chapter", required=True, help="Final methods/experiments Markdown chapter.")
    result.add_argument("--map", required=True, help="Chapter map JSON, schema version 1.0.")
    result.add_argument("--materials", required=True, help="Existing materials directory used to build the ledger.")
    result.add_argument("--evidence-dir", required=True, help="Existing build output containing evidence-ledger.json and coverage-matrix.json.")
    result.add_argument("--case", required=True, help="Original case.json containing case_id and output_contract.")
    result.add_argument("--result", required=True, help="Actual result.json to audit.")
    result.add_argument("--output", required=True, help="Distinct output path for chapter-audit.json.")
    return result


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        return run(args)
    except RuntimeFailure as error:
        print(json.dumps({"error": "runtime_or_input", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, ImportError) as error:
        print(json.dumps({"error": "runtime_or_input", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
