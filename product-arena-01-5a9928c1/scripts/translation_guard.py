#!/usr/bin/env python3
"""Deterministic segmentation, validation, and bilingual export for Agent translation.

This program deliberately contains no translation engine and no network code. An Agent
must supply every translation and relation review in the JSON translation package.
"""

from __future__ import annotations

import argparse
import bisect
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = "1.0"
REVIEW_FIELDS = (
    "negation",
    "scope",
    "conditions",
    "modality",
    "anaphora",
    "causal_concessive",
)
STATUSES = {"translated", "partial", "untranslated", "uncertain"}
CANONICAL_RESULT_FIELDS = {
    "case_id",
    "status",
    "target_language",
    "scope",
    "segments",
    "sources",
    "evidence",
    "uncertainty",
    "unresolved_items",
    "change_records",
    "glossary",
    "qa",
    "output_contract",
}
REVIEW_STATUSES = {"pending", "checked", "not_applicable", "uncertain"}
LINE_ENDING_RE = re.compile(r"\r\n|\r|\n")
KNOWN_HEADING_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*)[.)]?\s+)?"
    r"(?:abstract|introduction|background|methods?|methodology|results?|"
    r"discussion|conclusions?|acknowledg(?:e)?ments?|references|"
    r"supplementary(?:\s+(?:material|information))?)\s*:?$",
    re.IGNORECASE,
)
NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+\S.{0,119}$")
NUMBER_CORE = (
    r"[-+]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
    r"(?:[eE][+-]?\d+)?%?"
)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])" + NUMBER_CORE)
UNIT_SYMBOL = (
    r"(?:mg/kg|g/kg|mol/L|mmol/L|mg/mL|g/mL|m/s|cm/s|km/h|"
    r"°C|°F|µm|μm|nm|mm|cm|km|kg|mg|µg|μg|ug|ng|pg|"
    r"mL|µL|μL|uL|nL|pL|kDa|Da|kJ|MJ|kPa|MPa|GPa|"
    r"keV|MeV|GeV|eV|kHz|MHz|GHz|Hz|mmol|µmol|μmol|umol|nmol|mol|"
    r"mM|µM|μM|uM|nM|pM|min|sec|ms|us|µs|μs|ns|"
    r"bar|atm|Pa|mV|kV|mA|kA|mW|kW|W|V|A|J|K|"
    r"bp|kb|nt|m|g|L|M|s|h)(?:\^[-+]?\d+|[²³])?"
)
NUMBER_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])" + NUMBER_CORE + r"\s*(?P<unit>"
    + UNIT_SYMBOL
    + r")(?![A-Za-z])"
)
CITATION_RE = re.compile(r"\[\d+(?:\s*(?:,|;|-|–)\s*\d+)*\]")
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)
AUTHOR_YEAR_RE = re.compile(
    r"\b[A-Z][A-Za-z'’`-]+(?:\s+et\s+al\.)?"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’`-]+)?"
    r"(?:,?\s+\(\d{4}[a-z]?\)|,\s*\d{4}[a-z]?)"
)
MATH_RE = re.compile(
    r"\$\$.*?\$\$|(?<!\$)\$(?!\$).*?(?<!\$)\$(?!\$)|"
    r"\\\(.*?\\\)|\\\[.*?\\\]",
    re.DOTALL,
)
IDENTIFIER_RE = re.compile(
    r"(?P<label>Supplementary\s+Figure|Extended\s+Data\s+Figure|"
    r"Figure|Fig\.?|Table|Equation|Eq\.?|图版|图|表|公式|方程|式)"
    r"\s*\(?(?P<id>[A-Za-z]?\d+(?:[.-]\d+)*[A-Za-z]?)\s*\)?",
    re.IGNORECASE,
)


class InputError(Exception):
    """A usage, input, or output-path error (exit code 2)."""


def resolve_path(value: str | Path) -> Path:
    return Path(value).expanduser().resolve(strict=False)


def read_utf8(path: Path, *, json_file: bool = False) -> str:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError(f"Cannot read {path}: {exc}") from exc
    try:
        return data.decode("utf-8-sig" if json_file else "utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{path} is not valid UTF-8: {exc}") from exc


def load_json(path: Path) -> Any:
    text = read_utf8(path, json_file=True)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"Invalid JSON in {path}: {exc}") from exc


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def atomic_write(path: Path, data: bytes | str) -> None:
    """Write without depending on the process CWD or exposing a partial file."""
    path = resolve_path(path)
    temporary_name: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = data.encode("utf-8") if isinstance(data, str) else data
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as tmp:
            temporary_name = tmp.name
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temporary_name, path)
    except OSError as exc:
        try:
            if temporary_name is not None and Path(temporary_name).exists():
                Path(temporary_name).unlink()
        except OSError:
            pass
        raise InputError(f"Cannot write {path}: {exc}") from exc


def same_path(left: str | Path, right: str | Path) -> bool:
    return os.path.normcase(str(resolve_path(left))) == os.path.normcase(str(resolve_path(right)))


def ensure_distinct(paths: Iterable[tuple[str, Path]]) -> None:
    items = list(paths)
    for index, (left_name, left_path) in enumerate(items):
        for right_name, right_path in items[index + 1 :]:
            if same_path(left_path, right_path):
                raise InputError(f"{left_name} and {right_name} must be different paths: {left_path}")


def lines_with_spans(text: str) -> Iterable[tuple[int, int, str]]:
    start = 0
    for match in LINE_ENDING_RE.finditer(text):
        end = match.end()
        yield start, end, text[start:end]
        start = end
    if start < len(text):
        yield start, len(text), text[start:]


def is_blank_boundary_line(line: str) -> bool:
    # U+000C is intentionally not stripped: a page break alone is not a paragraph join/split rule.
    return line.strip(" \t\r\n") == ""


def heading_title(block: str) -> str | None:
    content_lines = [
        line
        for line in LINE_ENDING_RE.split(block.replace("\f", ""))
        if line.strip(" \t")
    ]
    if len(content_lines) != 1:
        return None
    compact = " ".join(content_lines[0].split())
    if not compact or len(compact) > 160:
        return None
    if compact.startswith("#"):
        return compact if re.match(r"^#{1,6}\s+\S", compact) else None
    if KNOWN_HEADING_RE.fullmatch(compact):
        return compact
    if NUMBERED_HEADING_RE.fullmatch(compact) and not compact.endswith((".", "?", "!")):
        return compact
    return None


def segment_source(text: str) -> list[dict[str, Any]]:
    """Split only at blank lines; retain exact, non-empty source spans."""
    if not text:
        raise InputError("The extracted source text is empty; OCR/text extraction is required first.")
    blocks: list[tuple[int, int]] = []
    block_start: int | None = None
    block_end: int | None = None
    for start, end, line in lines_with_spans(text):
        if is_blank_boundary_line(line):
            if block_start is not None and block_end is not None:
                blocks.append((block_start, block_end))
            block_start = None
            block_end = None
        else:
            if block_start is None:
                block_start = start
            block_end = end
    if block_start is not None and block_end is not None:
        blocks.append((block_start, block_end))
    # Page-break-only blocks carry no paragraph content and must not consume source IDs.
    blocks = [
        (start, end)
        for start, end in blocks
        if any(not char.isspace() for char in text[start:end])
    ]
    if not blocks:
        raise InputError("No non-empty source segments were found.")

    page_breaks = [match.start() for match in re.finditer("\f", text)]
    records: list[dict[str, Any]] = []
    current_section: str | None = None
    current_heading_id: str | None = None
    for index, (start, end) in enumerate(blocks, 1):
        source_text = text[start:end]
        content_offsets = [offset for offset, char in enumerate(source_text) if not char.isspace()]
        first = start + content_offsets[0]
        last = start + content_offsets[-1]
        page_start = 1 + bisect.bisect_right(page_breaks, first)
        page_end = 1 + bisect.bisect_right(page_breaks, last)
        segment_id = f"seg-{index:06d}"
        detected_heading = heading_title(source_text)
        if detected_heading is not None:
            current_section = detected_heading
            current_heading_id = segment_id
        records.append(
            {
                "segment_id": segment_id,
                "source_order": index,
                "source_text": source_text,
                "source_span": {
                    "start": start,
                    "end": end,
                    "unit": "unicode_code_points",
                    "end_exclusive": True,
                },
                "source_sha256": sha256_text(source_text),
                "locator": {
                    "section": current_section,
                    "section_heading_segment_id": current_heading_id,
                    "physical_page_start": page_start,
                    "physical_page_end": page_end,
                    "form_feed_count": source_text.count("\f"),
                    "page_basis": "1-based U+000C-delimited text pages, not printed PDF page labels",
                },
            }
        )
    return records


def parse_scope(scope: str, maximum: int) -> list[int]:
    if scope == "all":
        return list(range(1, maximum + 1))
    if not scope:
        raise InputError("Scope must be 'all' or comma-separated 1-based orders/ranges, for example 2-5,8.")
    selected: list[int] = []
    seen: set[int] = set()
    for part in scope.split(","):
        part = part.strip()
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not match:
            raise InputError(f"Invalid scope component {part!r}; use all or 1-based orders/ranges such as 2-5,8.")
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else start
        if start < 1 or end < start or end > maximum:
            raise InputError(f"Scope component {part!r} is outside 1-{maximum} or reversed.")
        for order in range(start, end + 1):
            if order in seen:
                raise InputError(f"Scope requests source segment {order} more than once.")
            seen.add(order)
            selected.append(order)
    if not selected:
        raise InputError("Scope selects no source segments.")
    return selected


def schema_placeholder(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return None
    if "default" in schema:
        return copy.deepcopy(schema["default"])
    schema_type = schema.get("type")
    if schema_type == "object" or isinstance(schema.get("properties"), dict):
        return {
            key: schema_placeholder(value)
            for key, value in schema.get("properties", {}).items()
        }
    if schema_type == "array":
        return []
    if schema_type == "string":
        return ""
    # Null is honest for unknown numeric/boolean values; zero/false would invent data.
    return None


def contract_template(contract: Any) -> dict[str, Any]:
    """Create editable result fields while retaining the verbatim contract separately."""
    if isinstance(contract, list):
        return {name: None for name in contract if isinstance(name, str) and name}
    if not isinstance(contract, dict):
        return {}
    if isinstance(contract.get("properties"), dict) or contract.get("type") == "object":
        value = schema_placeholder(contract)
        return value if isinstance(value, dict) else {}
    if isinstance(contract.get("fields"), dict):
        return {key: schema_placeholder(value) for key, value in contract["fields"].items()}
    if isinstance(contract.get("fields"), list):
        return {name: None for name in contract["fields"] if isinstance(name, str) and name}
    if isinstance(contract.get("required_fields"), list):
        result = {
            name: None
            for name in contract["required_fields"]
            if isinstance(name, str) and name
        }
        for name in contract.get("optional_fields", []):
            if isinstance(name, str) and name:
                result.setdefault(name, None)
        return result
    # A plain mapping is interpreted as field names and initial values/examples.
    return copy.deepcopy(contract)


def nested_output_contract_fields(contract: Any, result_fields: dict[str, Any]) -> list[str]:
    """Return missing paths for recursively initialized schema object properties.

    Only JSON-Schema-like roots and ``fields`` mappings declare nested fields. Plain
    mappings remain editable initial values, and top-level canonical result fields are
    supplied by the exporter rather than by the Agent's result_fields skeleton.
    """

    def missing_from_schema(schema: Any, value: Any, prefix: str) -> list[str]:
        if not isinstance(schema, dict) or "default" in schema:
            return []
        properties = schema.get("properties")
        if schema.get("type") != "object" and not isinstance(properties, dict):
            return []
        if not isinstance(properties, dict):
            return []
        missing: list[str] = []
        for name, child_schema in properties.items():
            path = f"{prefix}.{name}"
            if not isinstance(value, dict) or name not in value:
                missing.append(path)
            else:
                missing.extend(missing_from_schema(child_schema, value[name], path))
        return missing

    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("properties"), dict) or contract.get("type") == "object":
        schemas = contract.get("properties", {})
    elif isinstance(contract.get("fields"), dict):
        schemas = contract["fields"]
    else:
        return []
    if not isinstance(schemas, dict):
        return []
    missing_paths: list[str] = []
    for field, schema in schemas.items():
        if field in CANONICAL_RESULT_FIELDS or field not in result_fields:
            continue
        missing_paths.extend(missing_from_schema(schema, result_fields[field], field))
    return sorted(set(missing_paths))


def load_glossary(path: Path) -> dict[str, Any]:
    glossary = load_json(path)
    if not isinstance(glossary, dict) or not isinstance(glossary.get("entries"), list):
        raise InputError("Glossary must be a JSON object with an entries array.")
    seen: set[str] = set()
    for index, entry in enumerate(glossary["entries"]):
        if not isinstance(entry, dict):
            raise InputError(f"Glossary entry {index + 1} must be an object.")
        source = entry.get("source_term")
        preferred = entry.get("preferred_target")
        accepted = entry.get("accepted_targets")
        if not isinstance(source, str) or not source.strip():
            raise InputError(f"Glossary entry {index + 1} needs a non-empty source_term.")
        if not isinstance(preferred, str) or not preferred.strip():
            raise InputError(f"Glossary entry {source!r} needs a non-empty preferred_target.")
        if not isinstance(accepted, list) or any(not isinstance(item, str) or not item for item in accepted):
            raise InputError(f"Glossary entry {source!r} needs accepted_targets as an array of non-empty strings.")
        folded = source.casefold()
        if folded in seen:
            raise InputError(f"Duplicate glossary source_term: {source!r}.")
        seen.add(folded)
    return glossary


def initial_review() -> dict[str, dict[str, str]]:
    return {field: {"status": "pending", "note": ""} for field in REVIEW_FIELDS}


def create_package(
    source_path: Path,
    glossary_path: Path,
    case_path: Path,
    task_path: Path,
    target_language: str,
    scope_text: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    source_text = read_utf8(source_path)
    glossary = load_glossary(glossary_path)
    case = load_json(case_path)
    if not isinstance(case, dict):
        raise InputError("case.json must be an object.")
    case_id = case.get("case_id", case.get("id"))
    if not isinstance(case_id, str) or not case_id:
        raise InputError("case.json needs a non-empty case_id (or id).")
    if "output_contract" not in case:
        raise InputError("case.json has no output_contract; refusing to invent the original result fields.")
    task_text = read_utf8(task_path)
    if not task_text.strip():
        raise InputError("task.md is empty.")
    all_segments = segment_source(source_text)
    orders = parse_scope(scope_text, len(all_segments))
    selected = [copy.deepcopy(all_segments[order - 1]) for order in orders]
    for position, segment in enumerate(selected):
        segment.update(
            {
                "target_text": "",
                "translation_rationale": "Not yet translated by the Agent; no rationale is available.",
                "status": "untranslated",
                "unresolved_items": ["Awaiting Agent translation and relation review."],
                "review": initial_review(),
                "reviewer": "",
                "change_records": [],
                "context": {
                    "previous_requested_segment_id": selected[position - 1]["segment_id"] if position else None,
                    "next_requested_segment_id": selected[position + 1]["segment_id"]
                    if position + 1 < len(selected)
                    else None,
                },
            }
        )
    contract = copy.deepcopy(case["output_contract"])
    package = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "case_path": str(case_path),
        "task": {"path": str(task_path), "sha256": sha256_text(task_text)},
        "target_language": target_language,
        "scope": {"requested": scope_text, "selected_source_orders": orders},
        "source": {
            "path": str(source_path),
            "encoding": "utf-8",
            "sha256": sha256_text(source_text),
            "paragraph_boundary": "one-or-more blank lines (spaces/tabs/CR/LF only)",
            "total_source_segments": len(all_segments),
            "requested_segment_count": len(selected),
            "normalization": "none; no dehyphenation, column repair, reading-order inference, or paragraph merging",
        },
        "glossary": {"path": str(glossary_path), "sha256": sha256_text(read_utf8(glossary_path, json_file=True))},
        "output_contract": contract,
        "result_fields": contract_template(contract),
        "carried_context": {
            "running_summary": "",
            "term_decisions": [],
            "anaphora_decisions": [],
            "last_translated_segment_id": None,
        },
        "unresolved_items": [],
        "change_records": [
            {
                "action": "segment",
                "details": "Initialized exact source spans and honest untranslated placeholders; no translation was generated.",
            }
        ],
        "segments": selected,
    }
    return package, glossary


def add_finding(
    findings: list[dict[str, Any]],
    code: str,
    message: str,
    *,
    segment_id: str | None = None,
    severity: str = "error",
    **details: Any,
) -> None:
    finding: dict[str, Any] = {"severity": severity, "code": code, "message": message}
    if segment_id is not None:
        finding["segment_id"] = segment_id
    finding.update(details)
    findings.append(finding)


def contains_term(text: str, term: str) -> bool:
    left = r"(?<![A-Za-z0-9_])" if term and re.match(r"[A-Za-z0-9_]", term[0]) else ""
    right = r"(?![A-Za-z0-9_])" if term and re.match(r"[A-Za-z0-9_]", term[-1]) else ""
    return re.search(left + re.escape(term) + right, text, re.IGNORECASE) is not None


def token_difference(
    findings: list[dict[str, Any]],
    segment_id: str,
    category: str,
    source_tokens: Iterable[str],
    target_tokens: Iterable[str],
) -> None:
    source = Counter(source_tokens)
    target = Counter(target_tokens)
    missing = source - target
    extra = target - source
    if missing or extra:
        add_finding(
            findings,
            f"{category}_mismatch",
            f"Conservative {category} surface-token check found missing or added tokens; inspect manually.",
            segment_id=segment_id,
            missing=dict(sorted(missing.items())),
            added=dict(sorted(extra.items())),
        )


def doi_tokens(text: str) -> list[str]:
    return [match.group(0).rstrip(".,;") for match in DOI_RE.finditer(text)]


def identifier_kind(label: str) -> str:
    folded = re.sub(r"[.\s]", "", label).casefold()
    if folded in {"图", "图版"} or "figure" in folded or folded == "fig" or "extendeddatafigure" in folded:
        return "figure"
    if folded in {"表", "table"}:
        return "table"
    return "equation"


def identifier_tokens(text: str) -> Counter[tuple[str, str]]:
    return Counter(
        (identifier_kind(match.group("label")), match.group("id"))
        for match in IDENTIFIER_RE.finditer(text)
    )


def generic_translated_label_count(target: str, identifier: str) -> int:
    # Unknown target-language labels are not declared equivalent: callers emit a warning.
    label = r"(?P<label>[^\W\d_](?:[^\W\d_]|[ .-]){0,23}?)"
    pattern = re.compile(
        label + r"\s*\(?" + re.escape(identifier) + r"\s*\)?(?![A-Za-z0-9])",
        re.UNICODE,
    )
    return sum(1 for _ in pattern.finditer(target))


def check_identifiers(findings: list[dict[str, Any]], segment_id: str, source: str, target: str) -> None:
    expected = identifier_tokens(source)
    actual = identifier_tokens(target)
    for (kind, identifier), count in sorted(expected.items()):
        if actual[(kind, identifier)] >= count:
            continue
        conflicting = {
            f"{other_kind} {other_id}": other_count
            for (other_kind, other_id), other_count in actual.items()
            if other_id == identifier and other_count
        }
        if conflicting:
            add_finding(
                findings,
                "identifier_mismatch",
                "Figure/table/equation identifier kind or number changed.",
                segment_id=segment_id,
                expected=f"{kind} {identifier}",
                found=conflicting,
            )
        elif generic_translated_label_count(target, identifier) >= count:
            add_finding(
                findings,
                "identifier_label_unverified",
                "A non-English/non-Chinese label may be a legitimate translation; its label meaning needs human review.",
                segment_id=segment_id,
                source_identifier=f"{kind} {identifier}",
                severity="warning",
            )
        else:
            add_finding(
                findings,
                "identifier_mismatch",
                "A figure/table/equation identifier is missing; a translated label is allowed, but its ID must remain attached to a label.",
                segment_id=segment_id,
                expected=f"{kind} {identifier}",
                expected_count=count,
            )
    for (kind, identifier), count in sorted(actual.items()):
        source_same_id = sum(value for (source_kind, source_id), value in expected.items() if source_id == identifier)
        if not source_same_id or (kind, identifier) not in expected and count > source_same_id:
            add_finding(
                findings,
                "identifier_mismatch",
                "The target adds or reclassifies a figure/table/equation identifier.",
                segment_id=segment_id,
                added=f"{kind} {identifier}",
                added_count=count,
            )


def surface_checks(source: str, target: str, segment_id: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    token_difference(findings, segment_id, "number", NUMBER_RE.findall(source), NUMBER_RE.findall(target))
    token_difference(
        findings,
        segment_id,
        "unit",
        NUMBER_UNIT_RE.findall(source),
        NUMBER_UNIT_RE.findall(target),
    )
    token_difference(findings, segment_id, "citation", CITATION_RE.findall(source), CITATION_RE.findall(target))
    token_difference(findings, segment_id, "doi", doi_tokens(source), doi_tokens(target))
    token_difference(
        findings,
        segment_id,
        "author_year_citation",
        AUTHOR_YEAR_RE.findall(source),
        AUTHOR_YEAR_RE.findall(target),
    )
    token_difference(findings, segment_id, "math", MATH_RE.findall(source), MATH_RE.findall(target))
    check_identifiers(findings, segment_id, source, target)
    return findings


def glossary_checks(glossary: dict[str, Any], source: str, target: str, segment_id: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for entry in glossary["entries"]:
        source_term = entry["source_term"]
        if not contains_term(source, source_term):
            continue
        preferred = entry["preferred_target"]
        accepted = entry["accepted_targets"]
        if contains_term(target, preferred):
            continue
        present_accepted = [candidate for candidate in accepted if contains_term(target, candidate)]
        if present_accepted:
            add_finding(
                findings,
                "glossary_drift",
                "An accepted target is present but the preferred target is absent; confirm intentional drift.",
                segment_id=segment_id,
                source_term=source_term,
                preferred_target=preferred,
                accepted_targets_found=sorted(present_accepted),
                severity="warning",
            )
        else:
            add_finding(
                findings,
                "glossary_conflict",
                "The source term occurs but neither its preferred nor an accepted glossary target occurs.",
                segment_id=segment_id,
                source_term=source_term,
                preferred_target=preferred,
                accepted_targets=accepted,
            )
    return findings


def validate_data(
    package: dict[str, Any],
    source_path: Path,
    glossary_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    source_text = read_utf8(source_path)
    glossary = load_glossary(glossary_path)
    if not isinstance(package, dict):
        raise InputError("Translation package must be a JSON object.")
    if not isinstance(package.get("segments"), list):
        raise InputError("Translation package needs a segments array.")

    stored_source = package.get("source", {})
    if not isinstance(stored_source, dict) or not same_path(stored_source.get("path", ""), source_path):
        add_finding(findings, "source_path_mismatch", "Explicit --source differs from the path stored in the package.")
    if not same_path(package.get("glossary", {}).get("path", ""), glossary_path):
        add_finding(findings, "glossary_path_mismatch", "Explicit --glossary differs from the path stored in the package.")
    if stored_source.get("sha256") != sha256_text(source_text):
        add_finding(findings, "source_hash_mismatch", "Source text changed after segmentation; re-segment deliberately into a new package.")
    glossary_language = glossary.get("target_language")
    if glossary_language is not None and glossary_language != package.get("target_language"):
        add_finding(findings, "glossary_language_mismatch", "Glossary target_language differs from the package target_language.")

    all_expected = segment_source(source_text)
    try:
        requested = package.get("scope", {}).get("requested", "")
        orders = parse_scope(requested, len(all_expected))
        expected = [all_expected[order - 1] for order in orders]
    except (InputError, AttributeError) as exc:
        add_finding(findings, "invalid_scope", str(exc))
        expected = []
    expected_by_id = {segment["segment_id"]: segment for segment in expected}
    expected_ids = [segment["segment_id"] for segment in expected]
    actual = package["segments"]
    actual_ids = [segment.get("segment_id") if isinstance(segment, dict) else None for segment in actual]
    expected_counter = Counter(expected_ids)
    actual_counter = Counter(actual_ids)

    for segment_id, count in sorted(actual_counter.items(), key=lambda item: str(item[0])):
        if segment_id is None or count > 1:
            add_finding(
                findings,
                "duplicate_segment" if segment_id is not None else "invalid_segment",
                f"Segment ID {segment_id!r} occurs {count} times; each requested segment must occur exactly once.",
                segment_id=segment_id,
            )
    for segment_id in expected_ids:
        if actual_counter[segment_id] == 0:
            add_finding(findings, "missing_segment", "A requested source segment is absent.", segment_id=segment_id)
    for segment_id in sorted(set(actual_ids) - set(expected_ids), key=lambda item: str(item)):
        if segment_id is not None:
            add_finding(findings, "unexpected_segment", "Package contains a segment outside the requested source scope.", segment_id=segment_id)
    if actual_counter == expected_counter and actual_ids != expected_ids:
        add_finding(findings, "reordered_segment", "Segment IDs are complete but not in stable source order.")
    coverage_clean = actual_counter == expected_counter and actual_ids == expected_ids

    all_translated = bool(expected) and coverage_clean
    for position, segment in enumerate(actual):
        if not isinstance(segment, dict):
            add_finding(findings, "invalid_segment", f"Package segment at array index {position} is not an object.")
            all_translated = False
            continue
        segment_id = segment.get("segment_id")
        if not isinstance(segment_id, str):
            continue
        source_record = expected_by_id.get(segment_id)
        if source_record is not None and actual_counter[segment_id] == 1:
            for field in ("source_order", "source_text", "source_span", "source_sha256", "locator"):
                if segment.get(field) != source_record[field]:
                    add_finding(
                        findings,
                        "source_alignment_mismatch",
                        f"Protected source field {field} differs from fresh source segmentation.",
                        segment_id=segment_id,
                        field=field,
                    )
        target = segment.get("target_text")
        status = segment.get("status")
        rationale = segment.get("translation_rationale")
        unresolved = segment.get("unresolved_items")
        if not isinstance(target, str):
            add_finding(findings, "invalid_target_text", "target_text must be a string.", segment_id=segment_id)
            target = ""
        if status not in STATUSES:
            add_finding(findings, "invalid_status", f"status must be one of {sorted(STATUSES)}.", segment_id=segment_id)
            all_translated = False
        elif status != "translated":
            all_translated = False
        if not isinstance(rationale, str) or (status == "translated" or target) and not rationale.strip():
            add_finding(findings, "missing_translation_rationale", "A translated or drafted target needs a non-empty translation_rationale.", segment_id=segment_id)
        if not isinstance(unresolved, list) or any(not isinstance(item, str) or not item.strip() for item in unresolved):
            add_finding(findings, "invalid_unresolved_items", "unresolved_items must be an array of non-empty strings.", segment_id=segment_id)
            unresolved = []
        if status == "untranslated":
            if target:
                add_finding(findings, "untranslated_with_target", "An untranslated segment must have empty target_text; use partial/uncertain for a draft.", segment_id=segment_id)
            if not unresolved:
                add_finding(findings, "missing_unresolved_item", "Untranslated status requires an explicit unresolved item.", segment_id=segment_id)
        elif status in {"partial", "uncertain"}:
            if not target.strip():
                add_finding(findings, "missing_target_text", f"{status} status requires the available draft in target_text.", segment_id=segment_id)
            if not unresolved:
                add_finding(findings, "missing_unresolved_item", f"{status} status requires an explicit unresolved item.", segment_id=segment_id)
        elif status == "translated":
            if not target.strip():
                add_finding(findings, "missing_target_text", "Translated status requires non-empty target_text.", segment_id=segment_id)
            if unresolved:
                add_finding(findings, "status_unresolved_mismatch", "Translated status cannot hide unresolved items; use partial or uncertain.", segment_id=segment_id)

        review = segment.get("review")
        if not isinstance(review, dict):
            add_finding(findings, "missing_relation_review", "review must contain every required relation field.", segment_id=segment_id)
            review = {}
        for field in REVIEW_FIELDS:
            item = review.get(field)
            if not isinstance(item, dict):
                add_finding(findings, "missing_review_field", f"Missing relation review object: {field}.", segment_id=segment_id, field=field)
                continue
            review_status = item.get("status")
            if review_status not in REVIEW_STATUSES:
                add_finding(findings, "invalid_review_status", f"Invalid {field} review status.", segment_id=segment_id, field=field)
            if not isinstance(item.get("note"), str):
                add_finding(findings, "invalid_review_note", f"{field}.note must be a string.", segment_id=segment_id, field=field)
            if review_status == "pending" and (status == "translated" or target):
                add_finding(findings, "missing_relation_review", f"{field} is still pending for a translated/drafted segment.", segment_id=segment_id, field=field)
            if review_status == "uncertain" and status == "translated":
                add_finding(findings, "unresolved_relation_review", f"{field} is uncertain; status cannot be translated without an unresolved item.", segment_id=segment_id, field=field)
        if target and status in {"translated", "partial", "uncertain"} and source_record is not None:
            findings.extend(surface_checks(source_record["source_text"], target, segment_id))
            findings.extend(glossary_checks(glossary, source_record["source_text"], target, segment_id))

    global_unresolved = package.get("unresolved_items")
    if not isinstance(global_unresolved, list) or any(not isinstance(item, str) or not item.strip() for item in global_unresolved):
        add_finding(findings, "invalid_global_unresolved_items", "Top-level unresolved_items must be an array of non-empty strings.")
        global_unresolved = []
    result_fields = package.get("result_fields")
    if not isinstance(result_fields, dict):
        add_finding(findings, "missing_result_fields", "result_fields must be an editable object retaining the output_contract fields.")
    else:
        contract = package.get("output_contract")
        required_result_fields = set(contract_template(contract))
        missing_result_fields = required_result_fields - set(result_fields) - CANONICAL_RESULT_FIELDS
        missing_result_fields.update(nested_output_contract_fields(contract, result_fields))
        for field in sorted(missing_result_fields):
            add_finding(
                findings,
                "missing_output_contract_field",
                "A declared output_contract field was removed from result_fields.",
                field=field,
            )
    complete = all_translated and not global_unresolved
    errors = sum(finding["severity"] == "error" for finding in findings)
    warnings = sum(finding["severity"] == "warning" for finding in findings)
    report = {
        "schema_version": SCHEMA_VERSION,
        "case_id": package.get("case_id"),
        "status": "valid" if not errors else "invalid",
        "translation_completion": "complete" if complete else "partial",
        "requested_segment_count": len(expected),
        "package_segment_count": len(actual),
        "source_sha256": sha256_text(source_text),
        "glossary_sha256": sha256_text(read_utf8(glossary_path, json_file=True)),
        "error_count": errors,
        "warning_count": warnings,
        "findings": findings,
        "checks": [
            "exact-once ordered requested-segment coverage",
            "exact source spans, SHA-256, sections, and U+000C physical page locators",
            "status, rationale, unresolved items, and six relation reviews",
            "numbers, numeric units, citations, DOIs, TeX math, and figure/table/equation IDs",
            "literal glossary preferred/accepted targets, conflicts, and accepted-target drift",
            "top-level and recursively declared output-contract field retention",
        ],
    }
    return report, glossary


def aggregate_unresolved(package: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {"segment_id": None, "item": item} for item in package.get("unresolved_items", [])
    ]
    for segment in package["segments"]:
        for item in segment.get("unresolved_items", []):
            items.append({"segment_id": segment["segment_id"], "item": item})
        for field, review in segment.get("review", {}).items():
            if review.get("status") == "uncertain":
                items.append(
                    {
                        "segment_id": segment["segment_id"],
                        "item": f"{field} review uncertain: {review.get('note') or 'no note supplied'}",
                    }
                )
    return items


def deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def build_result(
    package: dict[str, Any],
    glossary: dict[str, Any],
    report: dict[str, Any],
    output_path: Path,
) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    if output_path.exists():
        loaded = load_json(output_path)
        if not isinstance(loaded, dict):
            raise InputError(f"Existing output {output_path} is not a JSON object; refusing to discard it.")
        existing = loaded
    result = deep_merge(existing, package["result_fields"])
    unresolved = aggregate_unresolved(package)
    sources = [
        {
            "kind": "extracted_source_text",
            "path": package["source"]["path"],
            "sha256": package["source"]["sha256"],
            "paragraph_boundary": package["source"]["paragraph_boundary"],
        },
        {"kind": "task", **package["task"]},
        {
            "kind": "glossary",
            "path": package["glossary"]["path"],
            "sha256": report["glossary_sha256"],
        },
        {"kind": "case_metadata", "path": package["case_path"]},
    ]
    evidence = [
        {
            "segment_id": segment["segment_id"],
            "source_order": segment["source_order"],
            "source_span": segment["source_span"],
            "source_sha256": segment["source_sha256"],
            "locator": segment["locator"],
        }
        for segment in package["segments"]
    ]
    canonical = {
        "case_id": package["case_id"],
        "status": "success" if report["translation_completion"] == "complete" else "partial",
        "target_language": package["target_language"],
        "scope": package["scope"],
        "segments": package["segments"],
        "sources": sources,
        "evidence": evidence,
        "uncertainty": unresolved,
        "unresolved_items": unresolved,
        "change_records": package.get("change_records", []),
        "glossary": {
            "path": package["glossary"]["path"],
            "sha256": report["glossary_sha256"],
            "entries": glossary["entries"],
        },
        "qa": report,
        "output_contract": package["output_contract"],
    }
    return deep_merge(result, canonical)


def markdown_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def fenced(text: str, language: str) -> str:
    fence = "~~~"
    while fence in text:
        fence += "~"
    line_ending = "" if text.endswith(("\n", "\r")) else "\n"
    return f"{fence}{language}\n{text}{line_ending}{fence}\n"


def build_markdown(package: dict[str, Any], result: dict[str, Any]) -> str:
    chunks = [
        "# Bilingual scientific translation\n\n",
        f"- **Case ID:** `{package['case_id']}`\n",
        f"- **Target language:** `{package['target_language']}`\n",
        f"- **Requested scope:** `{package['scope']['requested']}`\n",
        f"- **Run status:** `{result['status']}`\n",
        f"- **Source SHA-256:** `{package['source']['sha256']}`\n",
        "- Page locators are 1-based physical text pages delimited by real U+000C form feeds, not printed PDF page labels.\n",
        "- This file is an editable alignment view; exact source spans and protected hashes are authoritative in result.json and the package.\n\n",
        "## Glossary\n\n",
        "| Source term | Preferred target | Accepted targets |\n|---|---|---|\n",
    ]
    for entry in result["glossary"]["entries"]:
        chunks.append(
            f"| {markdown_escape(entry['source_term'])} | {markdown_escape(entry['preferred_target'])} "
            f"| {markdown_escape(', '.join(entry['accepted_targets']))} |\n"
        )
    for segment in package["segments"]:
        locator = segment["locator"]
        chunks.extend(
            [
                f"\n## {segment['segment_id']} (source order {segment['source_order']})\n\n",
                f"**Section:** {markdown_escape(locator['section'] or 'unidentified')}  \n",
                f"**Physical text pages:** {locator['physical_page_start']}–{locator['physical_page_end']}  \n",
                f"**Source span:** [{segment['source_span']['start']}, {segment['source_span']['end']}) Unicode code points  \n",
                f"**Source SHA-256:** `{segment['source_sha256']}`\n\n",
                "### Source\n\n",
                fenced(segment["source_text"], "text"),
                f"\n### Target — `{segment['status']}`\n\n",
            ]
        )
        if segment["target_text"]:
            chunks.append(fenced(segment["target_text"], "markdown"))
        else:
            chunks.append("_[Untranslated — no target text has been supplied.]_\n")
        chunks.extend(
            [
                f"\n**Translation rationale:** {segment['translation_rationale']}\n\n",
                "**Unresolved items:**\n",
            ]
        )
        if segment["unresolved_items"]:
            chunks.extend(f"- {item}\n" for item in segment["unresolved_items"])
        else:
            chunks.append("- None declared.\n")
        chunks.append("\n**Relation review:**\n\n| Relation | Status | Note |\n|---|---|---|\n")
        for field in REVIEW_FIELDS:
            review = segment["review"][field]
            chunks.append(
                f"| {field} | {markdown_escape(review['status'])} | {markdown_escape(review['note'])} |\n"
            )
    chunks.extend(
        [
            "\n## Validation summary\n\n",
            f"- Errors: {result['qa']['error_count']}\n",
            f"- Warnings: {result['qa']['warning_count']}\n",
            f"- Completion: {result['qa']['translation_completion']}\n",
        ]
    )
    for finding in result["qa"]["findings"]:
        chunks.append(
            f"- `{finding['severity']}` `{finding['code']}` {finding.get('segment_id', 'package')}: {finding['message']}\n"
        )
    return "".join(chunks)


def perform_export(source_path: Path, package_path: Path, glossary_path: Path, output_path: Path, markdown_path: Path) -> dict[str, Any]:
    package = load_json(package_path)
    report, glossary = validate_data(package, source_path, glossary_path)
    if report["error_count"]:
        raise ValidationFailure(report)
    result = build_result(package, glossary, report, output_path)
    markdown = build_markdown(package, result)
    atomic_write(output_path, json_bytes(result))
    atomic_write(markdown_path, markdown)
    return result


class ValidationFailure(Exception):
    def __init__(self, report: dict[str, Any]):
        super().__init__("Validation failed")
        self.report = report


def command_segment(args: argparse.Namespace) -> int:
    source = resolve_path(args.source)
    package_path = resolve_path(args.package)
    glossary = resolve_path(args.glossary)
    output = resolve_path(args.output)
    markdown = resolve_path(args.markdown)
    case = resolve_path(args.case)
    task = resolve_path(args.task)
    ensure_distinct(
        [
            ("source", source),
            ("package", package_path),
            ("glossary", glossary),
            ("output", output),
            ("markdown", markdown),
            ("case", case),
            ("task", task),
        ]
    )
    for path in (package_path, output, markdown):
        if path.exists():
            raise InputError(f"Refusing to overwrite {path} during segment; keep the package and use export, or choose new paths.")
    if not args.target_language.strip():
        raise InputError("--target-language cannot be blank.")
    package, _ = create_package(source, glossary, case, task, args.target_language, args.scope)
    atomic_write(package_path, json_bytes(package))
    result = perform_export(source, package_path, glossary, output, markdown)
    print(
        json.dumps(
            {
                "status": result["status"],
                "package": str(package_path),
                "output": str(output),
                "markdown": str(markdown),
                "requested_segments": len(package["segments"]),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def command_validate(args: argparse.Namespace) -> int:
    source = resolve_path(args.source)
    package_path = resolve_path(args.package)
    glossary = resolve_path(args.glossary)
    report_path = resolve_path(args.output)
    ensure_distinct(
        [("source", source), ("package", package_path), ("glossary", glossary), ("validation report", report_path)]
    )
    package = load_json(package_path)
    report, _ = validate_data(package, source, glossary)
    atomic_write(report_path, json_bytes(report))
    print(json.dumps({"status": report["status"], "errors": report["error_count"], "warnings": report["warning_count"], "report": str(report_path)}, sort_keys=True))
    return 1 if report["error_count"] else 0


def command_export(args: argparse.Namespace) -> int:
    source = resolve_path(args.source)
    package_path = resolve_path(args.package)
    glossary = resolve_path(args.glossary)
    output = resolve_path(args.output)
    markdown = resolve_path(args.markdown)
    ensure_distinct(
        [("source", source), ("package", package_path), ("glossary", glossary), ("output", output), ("markdown", markdown)]
    )
    result = perform_export(source, package_path, glossary, output, markdown)
    print(json.dumps({"status": result["status"], "output": str(output), "markdown": str(markdown), "warnings": result["qa"]["warning_count"]}, ensure_ascii=False, sort_keys=True))
    return 0


def add_common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--source", required=True, help="Real extracted UTF-8 text, with U+000C page breaks preserved.")
    parser.add_argument("--package", required=True, help="Agent-editable translation package JSON.")
    parser.add_argument("--glossary", required=True, help="Glossary JSON with preferred/accepted targets.")
    parser.add_argument("--output", required=True, help="Result JSON for segment/export; validation report JSON for validate.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    segment = subparsers.add_parser("segment", help="Segment once and write an honest untranslated package plus early outputs.")
    add_common_paths(segment)
    segment.add_argument("--markdown", required=True, help="Editable bilingual Markdown output.")
    segment.add_argument("--case", required=True, help="Actual case.json containing case_id and output_contract.")
    segment.add_argument("--task", required=True, help="Actual task.md.")
    segment.add_argument("--target-language", required=True, help="Requested target language/locale, for example zh-CN.")
    segment.add_argument("--scope", required=True, help="all or comma-separated 1-based source orders/ranges, for example 1-20,24.")
    segment.set_defaults(func=command_segment)

    validate = subparsers.add_parser("validate", help="Validate alignment, translation status, relation reviews, surface tokens, and glossary use.")
    add_common_paths(validate)
    validate.set_defaults(func=command_validate)

    export = subparsers.add_parser("export", help="Validate, then export deterministic aligned JSON and bilingual Markdown.")
    add_common_paths(export)
    export.add_argument("--markdown", required=True, help="Editable bilingual Markdown output.")
    export.set_defaults(func=command_export)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValidationFailure as exc:
        print(json.dumps(exc.report, ensure_ascii=False, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # Exact documented internal-error exit, without fabricating a result.
        print(f"internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
