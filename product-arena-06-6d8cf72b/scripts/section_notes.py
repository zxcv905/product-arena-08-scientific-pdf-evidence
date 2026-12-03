#!/usr/bin/env python3
"""Draft, validate, search, and export section-aligned, evidence-backed notes.

Standard library only. This program deliberately consumes an existing UTF-8 source
text; it does not parse PDFs or infer printed page numbers. Generated drafts are
verbatim passage inventories with heuristic field labels, never final summaries.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import itertools
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
CORE_FIELDS = (
    "research_question",
    "data_sample",
    "methods_conditions",
    "key_result",
    "conclusion",
    "limitation",
    "unresolved_not_reported",
)
ALLOWED_FIELDS = CORE_FIELDS + ("context", "other")
NUMERIC_COMPLETE_FIELDS = {"data_sample", "methods_conditions", "key_result"}
SECTION_STATUSES = {"covered", "partial", "not_requested"}
EXTRACTION_STATUSES = {"complete", "partial", "failed"}
CONTRADICTION_STATUSES = {"unresolved", "explained", "source_conflict"}
NUMBER_RE = re.compile(
    r"(?<![\w.])[-+]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"
)
CONDITION_CUE_RE = re.compile(
    r"\b(?:under|when|using|with|without|if|provided\s+that|at)\b", re.IGNORECASE
)
FIGURE_TABLE_RE = re.compile(
    r"(?:\b(?:Figure|Fig\.|Table)\s+[A-Za-z0-9][A-Za-z0-9._-]*|"
    r"(?:图|表)\s*[A-Za-z0-9][A-Za-z0-9._-]*)"
)
LIMITATION_HEADING_RE = re.compile(r"limitation|局限", re.IGNORECASE)
UNIT_AFTER_RE = re.compile(
    r"^[ \t]*(?:participants|subjects|samples|specimens|ppm|ppb|kHz|MHz|GHz|Hz|"
    r"keV|MeV|GeV|eV|kPa|MPa|GPa|Pa|ms|min|mol|mM|nM|µm|μm|nm|mm|cm|km|"
    r"mL|µL|μL|kg|mg|µg|μg|h|s|K|C|F|N|V|A|W|%)(?![A-Za-z])"
)
BLANK_LINE_RE = re.compile(r"(?:\r\n|\r|\n)[\t ]*(?:(?:\r\n|\r|\n)[\t ]*)+")
RESEARCH_CUE_RE = re.compile(
    r"\?|？|\b(?:we\s+(?:ask|investigate|examine)|research\s+question|"
    r"aim(?:s|ed)?|objective|purpose|hypothes[ie]s|whether)\b|"
    r"研究问题|研究目的|旨在|本文目的|假设|探讨",
    re.IGNORECASE,
)
DATA_CUE_RE = re.compile(
    r"\b(?:participants?|subjects?|samples?|specimens?|datasets?|cohorts?|"
    r"corpus|corpora|we\s+(?:enrolled|collected))\b|"
    r"数据集|样本|受试者|参与者|队列|语料",
    re.IGNORECASE,
)
METHOD_CUE_RE = re.compile(
    r"\b(?:methods?|methodology|procedures?|protocols?|measurements?|"
    r"experiments?|algorithms?|we\s+used|were\s+measured|using)\b|"
    r"方法|实验步骤|测量|采用|使用|算法",
    re.IGNORECASE,
)
RESULT_CUE_RE = re.compile(
    r"\b(?:results?|we\s+(?:found|observed)|showed|demonstrated|"
    r"significant(?:ly)?|increased|decreased|outperformed|accuracy)\b|%|"
    r"结果|表明|发现|显著|提高|降低|优于|准确率",
    re.IGNORECASE,
)
CONCLUSION_CUE_RE = re.compile(
    r"\b(?:conclusions?|we\s+conclude|in\s+summary|overall)\b|"
    r"结论|综上|总之",
    re.IGNORECASE,
)
NOT_REPORTED_CUE_RE = re.compile(
    r"\b(?:not\s+(?:reported|specified|available|provided)|"
    r"unknown|unclear|not\s+determined)\b|"
    r"未报告|未说明|未提供|无法确定|尚不清楚|未知",
    re.IGNORECASE,
)
LIMITATION_CUE_RE = re.compile(
    r"\b(?:limitations?|limited\s+by|caveats?|may\s+not\s+generalize)\b|"
    r"局限|限制|可能无法推广",
    re.IGNORECASE,
)
METHOD_HEADING_RE = re.compile(r"method|materials?|experimental|方法|材料|实验", re.IGNORECASE)
RESULT_HEADING_RE = re.compile(r"results?|findings?|结果|发现", re.IGNORECASE)
CONCLUSION_HEADING_RE = re.compile(r"conclusions?|结论", re.IGNORECASE)
INTRO_HEADING_RE = re.compile(r"introduction|background|abstract|引言|背景|摘要", re.IGNORECASE)
SUCCESS_STATUS_RE = re.compile(r"^(?:success|complete|completed)$", re.IGNORECASE)
DRAFT_REVIEWER_NOTE = (
    "Draft passage candidate only: verify the field, scientific meaning, conditions, "
    "and argument role against the quoted source before reuse."
)


class InputError(Exception):
    """An input or output could not be used as requested."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def normalized(text: Any) -> str:
    if text is None:
        return ""
    return " ".join(str(text).casefold().split())


def number_tokens(text: str) -> list[str]:
    return [match.group(0) for match in NUMBER_RE.finditer(text)]


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def json_object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def read_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=json_object_no_duplicates
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"invalid UTF-8 JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise InputError(f"JSON top level must be an object: {path}")
    return value, sha256_bytes(raw)


def read_source(path: Path) -> tuple[str, str, int]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"source text is not valid UTF-8: {path}: {exc}") from exc
    return text, sha256_bytes(raw), len(raw)


def occurrences(haystack: str, needle: str) -> list[int]:
    if not needle:
        return []
    found: list[int] = []
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index < 0:
            return found
        found.append(index)
        start = index + len(needle)


def paragraphs_with_offsets(text: str, base_offset: int) -> list[dict[str, Any]]:
    """Return non-empty, blank-line-delimited blocks with 1-based indices."""
    blocks: list[dict[str, Any]] = []
    cursor = 0
    pieces: list[tuple[int, int]] = []
    for match in BLANK_LINE_RE.finditer(text):
        pieces.append((cursor, match.start()))
        cursor = match.end()
    pieces.append((cursor, len(text)))
    for start, end in pieces:
        if text[start:end].strip():
            blocks.append(
                {
                    "start": base_offset + start,
                    "end": base_offset + end,
                    "text": text[start:end],
                    "paragraph": len(blocks) + 1,
                }
            )
    return blocks


def read_utf8_document(path: Path) -> tuple[str, str]:
    """Read a non-JSON UTF-8 input without changing its bytes."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8"), sha256_bytes(raw)
    except UnicodeDecodeError as exc:
        raise InputError(f"document is not valid UTF-8: {path}: {exc}") from exc


def resolve_draft_outline(values: list[str], source_text: str) -> list[dict[str, Any]]:
    """Resolve explicit section_id[@occurrence]=exact heading arguments."""
    if not values:
        raise InputError("draft requires at least one --heading SECTION_ID[@N]=EXACT_HEADING")
    outline: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_starts: set[int] = set()
    previous_start = -1
    for value in values:
        if "=" not in value:
            raise InputError(f"invalid --heading {value!r}; expected SECTION_ID[@N]=EXACT_HEADING")
        left, heading = value.split("=", 1)
        occurrence = 1
        if "@" in left:
            section_id, occurrence_text = left.rsplit("@", 1)
            if not occurrence_text.isdigit() or int(occurrence_text) < 1:
                raise InputError(f"invalid heading occurrence in {value!r}; N must be positive")
            occurrence = int(occurrence_text)
        else:
            section_id = left
        if not section_id or section_id != section_id.strip():
            raise InputError(f"invalid empty or whitespace-padded section ID in {value!r}")
        if not heading or heading != heading.strip():
            raise InputError(f"heading must be nonempty exact text without edge whitespace: {value!r}")
        if section_id in seen_ids:
            raise InputError(f"duplicate draft section ID: {section_id!r}")
        seen_ids.add(section_id)
        positions = occurrences(source_text, heading)
        if occurrence > len(positions):
            raise InputError(
                f"heading occurrence {occurrence} for {section_id!r} not found; "
                f"found {len(positions)} exact occurrence(s)"
            )
        start = positions[occurrence - 1]
        if start <= previous_start or start in seen_starts:
            raise InputError("draft headings must identify distinct locations in source order")
        previous_start = start
        seen_starts.add(start)
        outline.append(
            {
                "section_id": section_id,
                "heading": heading,
                "occurrence": occurrence,
                "heading_start": start,
                "body_start": start + len(heading),
            }
        )
    for index, item in enumerate(outline):
        item["section_end"] = (
            outline[index + 1]["heading_start"]
            if index + 1 < len(outline)
            else len(source_text)
        )
    return outline


def passage_candidates(block: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a paragraph only at real page boundaries, retaining exact offsets."""
    candidates: list[dict[str, Any]] = []
    cursor = 0
    for piece in block["text"].split("\f"):
        piece_start = cursor
        cursor += len(piece) + 1
        quote = piece.strip()
        if not quote:
            continue
        leading = len(piece) - len(piece.lstrip())
        candidates.append(
            {
                "quote": quote,
                "start": block["start"] + piece_start + leading,
                "paragraph": block["paragraph"],
                "paragraph_text": block["text"],
            }
        )
    return candidates


def exact_number_spans(quote: str) -> list[str]:
    """Retain every draft number and any adjacent unit recognized by validation."""
    spans: list[str] = []
    for match in NUMBER_RE.finditer(quote):
        end = match.end()
        unit_match = UNIT_AFTER_RE.match(quote[end:])
        if unit_match:
            end += unit_match.end()
        span = quote[match.start() : end]
        if span not in spans:
            spans.append(span)
    return spans


def exact_condition_spans(quote: str) -> list[str]:
    """Return cue-to-sentence-end source spans as conservative draft conditions."""
    spans: list[str] = []
    for match in CONDITION_CUE_RE.finditer(quote):
        remainder = quote[match.end() :]
        boundary = re.search(r"[.!?。！？](?:\s|$)|[\r\n]", remainder)
        end = match.end() + (boundary.start() if boundary else len(remainder))
        span = quote[match.start() : end].strip()
        if span and span not in spans:
            spans.append(span)
    if not spans and CONDITION_CUE_RE.search(quote):
        spans.append(quote)
    return spans


def classify_passage(heading: str, quote: str) -> str:
    """Assign a reviewable heuristic field without inventing source content."""
    if NOT_REPORTED_CUE_RE.search(quote):
        return "unresolved_not_reported"
    if LIMITATION_HEADING_RE.search(heading) or LIMITATION_CUE_RE.search(quote):
        return "limitation"
    if CONCLUSION_HEADING_RE.search(heading):
        return "conclusion"
    if METHOD_HEADING_RE.search(heading):
        return "data_sample" if DATA_CUE_RE.search(quote) else "methods_conditions"
    if RESULT_HEADING_RE.search(heading):
        return "key_result"
    if INTRO_HEADING_RE.search(heading) and RESEARCH_CUE_RE.search(quote):
        return "research_question"
    if RESEARCH_CUE_RE.search(quote):
        return "research_question"
    if DATA_CUE_RE.search(quote):
        return "data_sample"
    if METHOD_CUE_RE.search(quote):
        return "methods_conditions"
    if RESULT_CUE_RE.search(quote):
        return "key_result"
    if CONCLUSION_CUE_RE.search(quote):
        return "conclusion"
    return "context"


def draft_note(
    source_text: str,
    outline: dict[str, Any],
    candidate: dict[str, Any],
    section_index: int,
    candidate_index: int,
    first_note: bool,
) -> dict[str, Any]:
    """Create one verbatim, exactly located draft note."""
    quote = candidate["quote"]
    body = source_text[outline["body_start"] : outline["section_end"]]
    relative_start = candidate["start"] - outline["body_start"]
    positions = occurrences(body, quote)
    if relative_start not in positions:
        raise InputError("internal draft offset did not resolve to an exact section quote")
    page = source_text.count("\f", 0, candidate["start"]) + 1
    detected = FIGURE_TABLE_RE.search(candidate["paragraph_text"])
    field = classify_passage(outline["heading"], quote)
    return {
        "id": f"draft-s{section_index}-p{candidate['paragraph']}-c{candidate_index}",
        "field": field,
        "claim_key": (
            f"draft:{outline['section_id']}:{candidate['paragraph']}:"
            f"{candidate_index}:{sha256_text(quote)[:12]}"
        ),
        "author_claim": quote,
        "reviewer_synthesis": DRAFT_REVIEWER_NOTE if first_note else "",
        "numbers": exact_number_spans(quote),
        "conditions": (
            exact_condition_spans(quote)
            if field in {"key_result", "methods_conditions"}
            else []
        ),
        "limitations": [quote] if field == "limitation" else [],
        "not_reported": [quote] if field == "unresolved_not_reported" else [],
        "evidence": {
            "quote": quote,
            "section_id": outline["section_id"],
            "section_heading": outline["heading"],
            "paragraph": candidate["paragraph"],
            "quote_occurrence": positions.index(relative_start) + 1,
            "page": page if "\f" in source_text else None,
            "form_feed_index": page - 1 if "\f" in source_text else None,
            "figure_table": detected.group(0).rstrip(".") if detected else None,
            "quote_sha256": sha256_text(quote),
        },
    }


def output_contract_specs(case: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Read common field-list, JSON-schema, and direct-map output contracts."""
    contract = case.get("output_contract")
    if isinstance(contract, dict) and "fields" in contract:
        contract = contract["fields"]
    elif isinstance(contract, dict) and isinstance(contract.get("properties"), dict):
        contract = contract["properties"]
    elif isinstance(contract, dict) and "required" in contract and len(contract) <= 6:
        contract = contract["required"]
    elif isinstance(contract, dict):
        contract = {
            key: value
            for key, value in contract.items()
            if key not in {"$schema", "type", "additionalProperties"}
        }
    items: list[tuple[Any, Any]]
    if isinstance(contract, list):
        items = [(item, item) for item in contract]
    elif isinstance(contract, dict):
        items = list(contract.items())
    else:
        raise InputError(
            "case output_contract must be a field list, field map, or JSON schema with properties"
        )
    result: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for key, value in items:
        spec = value if isinstance(value, dict) else {}
        if isinstance(key, dict):
            field = next(
                (key.get(name) for name in ("name", "key", "field") if key.get(name)),
                None,
            )
        else:
            field = key
        if not nonempty_string(field):
            raise InputError("every output_contract field needs a nonempty string name")
        if field in seen:
            raise InputError(f"duplicate output_contract field: {field!r}")
        seen.add(field)
        result.append((field, spec))
    if not result:
        raise InputError("case output_contract contains no fields")
    return result


def contract_type(spec: dict[str, Any]) -> str | None:
    value = spec.get("type")
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return next((item for item in value if item != "null" and isinstance(item, str)), None)
    return None


def initial_result_fields(
    fields: list[tuple[str, dict[str, Any]]],
    case_id: str,
    source_id: str,
    source_hash: str,
    extraction_status: str,
) -> dict[str, Any]:
    """Initialize every contract key with explicit partial, non-answer values."""
    uncertainties = [
        "Machine-generated draft only: passage selection and field labels require full human/agent review.",
        "The requested task answers and scientific synthesis have not yet been completed.",
        f"Source extraction is declared {extraction_status}; completeness and reading order remain review items.",
    ]
    changes = [{"change": "Created a partial verbatim section-passage draft; no final answer is asserted."}]
    source_object = {"source_id": source_id, "text_sha256": source_hash}
    result: dict[str, Any] = {}
    for field, spec in fields:
        kind = contract_type(spec)
        if field == "case_id":
            value: Any = case_id
        elif field == "status":
            value = "partial"
        elif field == "sources":
            if kind == "string":
                value = source_id
            elif kind == "object":
                value = source_object
            else:
                item_spec = spec.get("items") if isinstance(spec.get("items"), dict) else {}
                value = [source_object if contract_type(item_spec) == "object" else source_id]
        elif field == "uncertainty":
            value = "\n".join(uncertainties) if kind == "string" else uncertainties
        elif field == "change_records":
            value = changes
        elif field in {"result", "answer"}:
            if kind == "string":
                value = ""
            elif kind == "array":
                value = []
            else:
                value = {
                    "status": "partial",
                    "answer": None,
                    "message": "Draft notes only; answer the actual task after evidence review.",
                }
        elif kind == "array":
            value = []
        elif kind == "object":
            value = {}
        elif kind == "string":
            value = ""
        else:
            value = None
        result[field] = value
    if "case_id" not in result:
        result["case_id"] = case_id
    return result


def build_draft_package(
    source_text: str,
    source_hash: str,
    case: dict[str, Any],
    case_hash: str,
    task_text: str,
    task_hash: str,
    args: argparse.Namespace,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a partial package covering every passage under supplied real headings."""
    case_id = case.get("case_id")
    if not nonempty_string(case_id):
        raise InputError("actual case.json requires a nonempty string case_id")
    fields = output_contract_specs(case)
    outline = resolve_draft_outline(args.heading, source_text)
    source_id = args.source_id or f"{case_id}-source"
    title = args.title or case.get("paper_title") or "Paper title not yet verified"
    result = initial_result_fields(
        fields, case_id, source_id, source_hash, args.extraction_status
    )
    uncertainties = result.get("uncertainty")
    if isinstance(uncertainties, list) and source_text[: outline[0]["heading_start"]].strip():
        uncertainties.append("Nonempty source text before the first declared heading is not yet outlined.")
    sections: list[dict[str, Any]] = []
    note_total = 0
    for section_index, item in enumerate(outline, 1):
        body = source_text[item["body_start"] : item["section_end"]]
        notes: list[dict[str, Any]] = []
        for block in paragraphs_with_offsets(body, item["body_start"]):
            for candidate in passage_candidates(block):
                candidate_index = len(notes) + 1
                notes.append(
                    draft_note(
                        source_text,
                        item,
                        candidate,
                        section_index,
                        candidate_index,
                        first_note=note_total == 0,
                    )
                )
                note_total += 1
        previous_heading = outline[section_index - 2]["heading"] if section_index > 1 else None
        sections.append(
            {
                "section_id": item["section_id"],
                "status": "partial",
                "summary": (
                    f"Draft inventory of {len(notes)} exact source passage(s) under "
                    f"{item['heading']!r}; section synthesis is pending."
                ),
                "connection_from_previous": (
                    ""
                    if previous_heading is None
                    else f"Source-order draft follows {previous_heading!r}; argument connection is pending review."
                ),
                "coverage_note": (
                    "Every blank-line-delimited passage candidate is retained, but section summary, "
                    "field labels, argument flow, and scientific completeness require review."
                ),
                "notes": notes,
            }
        )
    warnings = [
        "Machine-generated partial draft: verbatim passage coverage is not a substitute for scientific synthesis.",
        "Requested sections default to every supplied outline heading; compare them with the actual task and correct omissions explicitly.",
    ]
    if source_text[: outline[0]["heading_start"]].strip():
        warnings.append("Nonempty pre-heading source text requires review and is not represented by an outline section.")
    changes = [{"change": "Generated partial notes from actual case, task, source text, and explicit real headings."}]
    package = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "source": {
            "source_id": source_id,
            "title": title,
            "text_sha256": source_hash,
            "extraction_status": args.extraction_status,
            "extraction_warnings": list(args.extraction_warning or []),
            "outline": [
                {
                    "section_id": item["section_id"],
                    "heading": item["heading"],
                    "occurrence": item["occurrence"],
                }
                for item in outline
            ],
        },
        "task": {
            "requested_sections": [item["section_id"] for item in outline],
            "required_fields": list(CORE_FIELDS),
            "output_contract_fields": [field for field, _ in fields],
            "case_json_sha256": case_hash,
            "task_md_sha256": task_hash,
            "task_text": task_text,
        },
        "result_fields": result,
        "sections": sections,
        "terms": [],
        "contradictions": [],
        "not_reported": [],
        "warnings": warnings,
        "change_records": changes,
    }
    return package, result


class Validator:
    def __init__(
        self,
        package: dict[str, Any],
        source_text: str,
        source_sha256: str,
        source_bytes: int,
        package_sha256: str,
    ) -> None:
        self.package = package
        self.text = source_text
        self.actual_source_sha256 = source_sha256
        self.source_bytes = source_bytes
        self.package_sha256 = package_sha256
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []
        self.outline: list[dict[str, Any]] = []
        self.outline_by_id: dict[str, dict[str, Any]] = {}
        self.section_records: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self.notes_by_id: dict[str, dict[str, Any]] = {}
        self.requested: list[str] = []
        self.required_fields: list[str] = []
        self.not_reported_by_field: dict[str, list[str]] = {}
        self.has_form_feeds = "\f" in source_text

    def error(self, code: str, path: str, message: str) -> None:
        self.errors.append({"code": code, "path": path, "message": message})

    def warning(self, code: str, path: str, message: str) -> None:
        self.warnings.append({"code": code, "path": path, "message": message})

    def string_list(
        self, value: Any, path: str, *, allow_empty: bool = True
    ) -> list[str]:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", path, "expected an array of strings")
            return []
        result: list[str] = []
        for index, item in enumerate(value):
            if not isinstance(item, str) or (not allow_empty and not item.strip()):
                self.error(
                    "TYPE_ERROR",
                    f"{path}[{index}]",
                    "expected a string" + (" with non-whitespace content" if not allow_empty else ""),
                )
            else:
                result.append(item)
        return result

    def validate(self) -> dict[str, Any]:
        if self.package.get("schema_version") != SCHEMA_VERSION:
            self.error(
                "SCHEMA_VERSION",
                "$.schema_version",
                f"expected {SCHEMA_VERSION!r}",
            )
        if not nonempty_string(self.package.get("case_id")):
            self.error("REQUIRED_STRING", "$.case_id", "case_id is required")

        source = self.package.get("source")
        task = self.package.get("task")
        if not isinstance(source, dict):
            self.error("TYPE_ERROR", "$.source", "source must be an object")
            source = {}
        if not isinstance(task, dict):
            self.error("TYPE_ERROR", "$.task", "task must be an object")
            task = {}

        self.validate_source_metadata(source)
        self.validate_task(task)
        self.validate_result_fields(task)
        self.build_outline(source.get("outline"))
        self.validate_requested_sections(task.get("requested_sections"))
        self.validate_sections(self.package.get("sections"))
        self.validate_not_reported(self.package.get("not_reported"))
        self.validate_contradictions(self.package.get("contradictions"))
        self.validate_terms(self.package.get("terms"))
        self.detect_duplicate_and_conflicting_notes()
        self.validate_change_records(self.package.get("change_records"))

        for index, item in enumerate(
            self.string_list(self.package.get("warnings", []), "$.warnings")
        ):
            self.warning("PACKAGE_WARNING", f"$.warnings[{index}]", item)

        if not self.has_form_feeds:
            self.warning(
                "NO_FORM_FEEDS",
                "$.source",
                "source has no form feeds; page and form_feed_index must be null",
            )
        if not any(nonempty_string(n["note"].get("author_claim")) for n in self.notes):
            self.error(
                "MISSING_AUTHOR_CLAIM",
                "$.sections",
                "at least one note must preserve an author/source claim",
            )
        if not any(
            nonempty_string(n["note"].get("reviewer_synthesis")) for n in self.notes
        ):
            self.error(
                "MISSING_REVIEWER_SYNTHESIS",
                "$.sections",
                "at least one note must separate reviewer synthesis from the author claim",
            )

        source_matrix = [
            {
                "order": item["order"],
                "section_id": item["section_id"],
                "heading": item["heading"],
                "occurrence": item["occurrence"],
                "heading_start_offset": item.get("heading_start"),
                "body_start_offset": item.get("body_start"),
                "section_end_offset": item.get("section_end"),
            }
            for item in self.outline
        ]
        coverage_matrix, field_coverage = self.build_coverage()
        self.validate_success_claim(source, coverage_matrix)
        self.errors.sort(key=lambda x: (x["path"], x["code"], x["message"]))
        self.warnings.sort(key=lambda x: (x["path"], x["code"], x["message"]))
        status = (
            "invalid"
            if self.errors
            else "valid_with_warnings"
            if self.warnings
            else "valid"
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "case_id": self.package.get("case_id"),
            "status": status,
            "valid": not self.errors,
            "source": {
                "source_id": source.get("source_id"),
                "title": source.get("title"),
                "declared_text_sha256": source.get("text_sha256"),
                "actual_text_sha256": self.actual_source_sha256,
                "notes_package_sha256": self.package_sha256,
                "source_bytes": self.source_bytes,
                "form_feed_count": self.text.count("\f"),
                "extraction_status": source.get("extraction_status"),
            },
            "source_matrix": source_matrix,
            "coverage_matrix": coverage_matrix,
            "field_coverage": field_coverage,
            "counts": {
                "source_sections": len(self.outline),
                "requested_sections": len(self.requested),
                "notes": len(self.notes),
                "errors": len(self.errors),
                "warnings": len(self.warnings),
            },
            "errors": self.errors,
            "warnings": self.warnings,
        }

    def validate_source_metadata(self, source: dict[str, Any]) -> None:
        for key in ("source_id", "title", "text_sha256"):
            if not nonempty_string(source.get(key)):
                self.error("REQUIRED_STRING", f"$.source.{key}", f"{key} is required")
        declared_hash = source.get("text_sha256")
        if isinstance(declared_hash, str) and not re.fullmatch(
            r"[0-9a-f]{64}", declared_hash
        ):
            self.error(
                "SOURCE_HASH_FORMAT",
                "$.source.text_sha256",
                "expected 64 lowercase hexadecimal characters",
            )
        elif isinstance(declared_hash, str) and declared_hash != self.actual_source_sha256:
            self.error(
                "SOURCE_HASH_MISMATCH",
                "$.source.text_sha256",
                "declared hash does not match the source file bytes",
            )
        extraction_status = source.get("extraction_status")
        if not isinstance(extraction_status, str) or extraction_status not in EXTRACTION_STATUSES:
            self.error(
                "EXTRACTION_STATUS",
                "$.source.extraction_status",
                "expected complete, partial, or failed",
            )
        elif extraction_status == "partial":
            self.warning(
                "PARTIAL_EXTRACTION",
                "$.source.extraction_status",
                "notes cover partial extraction only; human completion is required",
            )
        elif extraction_status == "failed":
            self.error(
                "EXTRACTION_FAILED",
                "$.source.extraction_status",
                "source extraction is marked failed; final coverage cannot be validated",
            )
        for index, item in enumerate(
            self.string_list(
                source.get("extraction_warnings", []), "$.source.extraction_warnings"
            )
        ):
            self.warning(
                "EXTRACTION_WARNING", f"$.source.extraction_warnings[{index}]", item
            )

    def validate_task(self, task: dict[str, Any]) -> None:
        required = self.string_list(
            task.get("required_fields"), "$.task.required_fields", allow_empty=False
        )
        self.required_fields = required
        for index, field in enumerate(required):
            if field not in ALLOWED_FIELDS:
                self.error(
                    "UNKNOWN_FIELD",
                    f"$.task.required_fields[{index}]",
                    f"unsupported field {field!r}",
                )
        if len(set(required)) != len(required):
            self.error(
                "DUPLICATE_REQUIRED_FIELD",
                "$.task.required_fields",
                "required field names must be unique",
            )
        for field in CORE_FIELDS:
            if field not in required:
                self.error(
                    "MISSING_CORE_FIELD_DECLARATION",
                    "$.task.required_fields",
                    f"required_fields must include {field!r}; use not_reported when absent",
                )
        contract = self.string_list(
            task.get("output_contract_fields"),
            "$.task.output_contract_fields",
            allow_empty=False,
        )
        if len(set(contract)) != len(contract):
            self.error(
                "DUPLICATE_CONTRACT_FIELD",
                "$.task.output_contract_fields",
                "output contract field names must be unique",
            )

    def validate_result_fields(self, task: dict[str, Any]) -> None:
        result_fields = self.package.get("result_fields")
        if not isinstance(result_fields, dict):
            self.error(
                "TYPE_ERROR", "$.result_fields", "result_fields must be an object"
            )
            return
        contract = task.get("output_contract_fields")
        if not isinstance(contract, list):
            return
        for index, key in enumerate(contract):
            if isinstance(key, str) and key not in result_fields:
                self.error(
                    "LOST_RESULT_FIELD",
                    f"$.result_fields.{key}",
                    f"original output_contract field {key!r} is missing",
                )
        declared = {key for key in contract if isinstance(key, str)}
        for key in sorted(set(result_fields) - declared):
            self.warning(
                "UNDECLARED_RESULT_FIELD",
                f"$.result_fields.{key}",
                "field is retained but not declared in output_contract_fields",
            )
        if "case_id" not in result_fields:
            self.error(
                "MISSING_RESULT_CASE_ID",
                "$.result_fields.case_id",
                "the actual result object must always retain case_id",
            )
        elif result_fields["case_id"] != self.package.get("case_id"):
            self.error(
                "CASE_ID_MISMATCH",
                "$.result_fields.case_id",
                "must equal the package case_id",
            )
        if "sources" in declared and not result_fields.get("sources"):
            self.error(
                "EMPTY_DECLARED_SOURCES",
                "$.result_fields.sources",
                "a declared sources field must identify the supplied material, including for partial results",
            )

    def build_outline(self, value: Any) -> None:
        if not isinstance(value, list) or not value:
            self.error(
                "TYPE_ERROR", "$.source.outline", "outline must be a non-empty array"
            )
            return
        previous_start = -1
        seen_locations: set[tuple[str, int]] = set()
        for index, item in enumerate(value):
            path = f"$.source.outline[{index}]"
            if not isinstance(item, dict):
                self.error("TYPE_ERROR", path, "outline entry must be an object")
                continue
            section_id = item.get("section_id")
            heading = item.get("heading")
            occurrence = item.get("occurrence")
            if not nonempty_string(section_id):
                self.error("REQUIRED_STRING", f"{path}.section_id", "required")
                continue
            if section_id in self.outline_by_id:
                self.error(
                    "DUPLICATE_SECTION_ID", f"{path}.section_id", section_id
                )
                continue
            if not nonempty_string(heading):
                self.error("REQUIRED_STRING", f"{path}.heading", "required")
                continue
            if not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1:
                self.error(
                    "OCCURRENCE",
                    f"{path}.occurrence",
                    "occurrence must be a 1-based integer",
                )
                continue
            location = (heading, occurrence)
            if location in seen_locations:
                self.error(
                    "DUPLICATE_OUTLINE_LOCATION",
                    path,
                    "two outline entries resolve to the same heading occurrence",
                )
            seen_locations.add(location)
            positions = occurrences(self.text, heading)
            record: dict[str, Any] = {
                "order": index + 1,
                "section_id": section_id,
                "heading": heading,
                "occurrence": occurrence,
            }
            if occurrence > len(positions):
                self.error(
                    "HEADING_NOT_FOUND",
                    f"{path}.occurrence",
                    f"heading occurrence {occurrence} not found; found {len(positions)}",
                )
            else:
                start = positions[occurrence - 1]
                record["heading_start"] = start
                record["body_start"] = start + len(heading)
                if start < previous_start:
                    self.error(
                        "OUTLINE_ORDER",
                        path,
                        "outline headings do not follow source text order",
                    )
                previous_start = start
            self.outline.append(record)
            self.outline_by_id[section_id] = record
        valid = [item for item in self.outline if "heading_start" in item]
        if valid and self.text[: valid[0]["heading_start"]].strip():
            prefix = self.text[: valid[0]["heading_start"]]
            self.warning(
                "UNOUTLINED_PREFIX",
                "$.source.outline",
                f"nonempty source prefix of {len(prefix)} character(s) precedes the first declared heading; review title/abstract/metadata coverage",
            )
        for index, item in enumerate(valid):
            item["section_end"] = (
                valid[index + 1]["heading_start"]
                if index + 1 < len(valid)
                else len(self.text)
            )

    def validate_requested_sections(self, value: Any) -> None:
        requested = self.string_list(
            value, "$.task.requested_sections", allow_empty=False
        )
        self.requested = requested
        seen: set[str] = set()
        for index, section_id in enumerate(requested):
            path = f"$.task.requested_sections[{index}]"
            if section_id in seen:
                self.error("DUPLICATE_REQUESTED_SECTION", path, section_id)
            seen.add(section_id)
            if section_id not in self.outline_by_id:
                self.error("UNKNOWN_REQUESTED_SECTION", path, section_id)
        requested_positions = [
            self.outline_by_id[s]["order"] for s in requested if s in self.outline_by_id
        ]
        if requested_positions != sorted(requested_positions):
            self.error(
                "REQUESTED_SECTION_ORDER",
                "$.task.requested_sections",
                "requested sections must follow source outline order",
            )

    def validate_sections(self, value: Any) -> None:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", "$.sections", "sections must be an array")
            return
        seen: set[str] = set()
        for index, section in enumerate(value):
            path = f"$.sections[{index}]"
            if not isinstance(section, dict):
                self.error("TYPE_ERROR", path, "section must be an object")
                continue
            section_id = section.get("section_id")
            if not nonempty_string(section_id):
                self.error("REQUIRED_STRING", f"{path}.section_id", "required")
                continue
            if section_id in seen:
                self.error("DUPLICATE_SECTION_ENTRY", f"{path}.section_id", section_id)
                continue
            seen.add(section_id)
            if index < len(self.outline):
                expected = self.outline[index]["section_id"]
                if section_id != expected:
                    self.error(
                        "SECTION_ORDER",
                        f"{path}.section_id",
                        f"expected {expected!r} at this position, found {section_id!r}",
                    )
            outline = self.outline_by_id.get(section_id)
            if outline is None:
                self.error(
                    "UNEXPECTED_SECTION", f"{path}.section_id", "not in source outline"
                )
                continue
            self.validate_section(section, outline, index, path)
        for index, outline in enumerate(self.outline):
            if outline["section_id"] not in seen:
                self.error(
                    "MISSING_SECTION",
                    "$.sections",
                    f"missing {outline['section_id']!r} at section index {index}",
                )

    def validate_section(
        self, section: dict[str, Any], outline: dict[str, Any], index: int, path: str
    ) -> None:
        status = section.get("status")
        if not isinstance(status, str) or status not in SECTION_STATUSES:
            self.error(
                "SECTION_STATUS",
                f"{path}.status",
                "expected covered, partial, or not_requested",
            )
        if isinstance(status, str) and status in {"covered", "partial"} and not nonempty_string(
            section.get("summary")
        ):
            self.error("REQUIRED_STRING", f"{path}.summary", "section summary required")
        if not isinstance(section.get("connection_from_previous"), str):
            self.error(
                "TYPE_ERROR",
                f"{path}.connection_from_previous",
                "string required; use an empty string only for the first section",
            )
        elif (
            index > 0
            and isinstance(status, str)
            and status in {"covered", "partial"}
            and not section["connection_from_previous"].strip()
        ):
            self.error(
                "MISSING_ARGUMENT_FLOW",
                f"{path}.connection_from_previous",
                "state how this section follows the preceding one",
            )
        if not isinstance(section.get("coverage_note"), str):
            self.error("TYPE_ERROR", f"{path}.coverage_note", "string required")
        elif isinstance(status, str) and status in {"partial", "not_requested"} and not section[
            "coverage_note"
        ].strip():
            self.error(
                "MISSING_COVERAGE_REASON",
                f"{path}.coverage_note",
                f"explain {status} status",
            )
        if status == "partial":
            self.warning(
                "PARTIAL_SECTION",
                f"{path}.status",
                section.get("coverage_note") or "section is partial",
            )
        requested = outline["section_id"] in self.requested
        if requested and status == "not_requested":
            self.error(
                "REQUESTED_SECTION_SKIPPED",
                f"{path}.status",
                "a requested section cannot be marked not_requested",
            )
        notes = section.get("notes")
        if not isinstance(notes, list):
            self.error("TYPE_ERROR", f"{path}.notes", "notes must be an array")
            notes = []
        if requested and status == "covered" and not notes:
            self.error(
                "EMPTY_REQUESTED_SECTION",
                f"{path}.notes",
                "a covered requested section needs at least one evidence note",
            )
        if status == "not_requested" and notes:
            self.warning(
                "NOTES_IN_SKIPPED_SECTION",
                f"{path}.notes",
                "notes exist although status is not_requested",
            )
        record = {
            "section": section,
            "outline": outline,
            "note_count": len(notes),
            "fields": [],
        }
        self.section_records.append(record)
        for note_index, note in enumerate(notes):
            field = self.validate_note(
                note, outline, index, note_index, f"{path}.notes[{note_index}]"
            )
            if field:
                record["fields"].append(field)

    def validate_note(
        self,
        note: Any,
        outline: dict[str, Any],
        section_index: int,
        note_index: int,
        path: str,
    ) -> str | None:
        if not isinstance(note, dict):
            self.error("TYPE_ERROR", path, "note must be an object")
            return None
        note_id = note.get("id")
        if not nonempty_string(note_id):
            self.error("REQUIRED_STRING", f"{path}.id", "required")
            note_id = None
        field = note.get("field")
        if field not in ALLOWED_FIELDS:
            self.error(
                "UNKNOWN_FIELD",
                f"{path}.field",
                f"expected one of {', '.join(ALLOWED_FIELDS)}",
            )
            field = None
        if not nonempty_string(note.get("claim_key")):
            self.error("REQUIRED_STRING", f"{path}.claim_key", "required")
        author = note.get("author_claim")
        reviewer = note.get("reviewer_synthesis")
        if not isinstance(author, str):
            self.error("TYPE_ERROR", f"{path}.author_claim", "string required")
            author = ""
        if not isinstance(reviewer, str):
            self.error("TYPE_ERROR", f"{path}.reviewer_synthesis", "string required")
            reviewer = ""
        if not author.strip() and not reviewer.strip():
            self.error(
                "EMPTY_NOTE",
                path,
                "author_claim and reviewer_synthesis cannot both be empty",
            )
        lists: dict[str, list[str]] = {}
        for key in ("numbers", "conditions", "limitations", "not_reported"):
            lists[key] = self.string_list(
                note.get(key), f"{path}.{key}", allow_empty=False
            )
        if field == "limitation" and not lists["limitations"]:
            self.error(
                "LIMITATION_LIST_EMPTY",
                f"{path}.limitations",
                "limitation notes must retain exact limitation source spans",
            )
        if field == "unresolved_not_reported" and not lists["not_reported"]:
            self.error(
                "MISSING_NOT_REPORTED_DETAIL",
                f"{path}.not_reported",
                "state what is unresolved or not reported",
            )
        evidence = note.get("evidence")
        if not isinstance(evidence, dict):
            self.error("TYPE_ERROR", f"{path}.evidence", "evidence object required")
            evidence = {}
        quote = self.validate_evidence(evidence, outline, f"{path}.evidence")
        combined = author + "\n" + reviewer
        if quote is not None:
            for key in ("numbers", "conditions", "limitations"):
                for item_index, item in enumerate(lists[key]):
                    if item not in quote:
                        self.error(
                            f"{key[:-1].upper()}_NOT_IN_QUOTE",
                            f"{path}.{key}[{item_index}]",
                            "preservation span must be an exact substring of the evidence quote",
                        )
            for item_index, item in enumerate(lists["numbers"]):
                if item not in combined:
                    self.error(
                        "NUMBER_NOT_IN_SYNTHESIS",
                        f"{path}.numbers[{item_index}]",
                        "exact numeric source span must survive in author_claim or reviewer_synthesis",
                    )
            for item_index, item in enumerate(lists["conditions"]):
                if item not in combined:
                    self.error(
                        "CONDITION_NOT_IN_SYNTHESIS",
                        f"{path}.conditions[{item_index}]",
                        "condition span must survive in author_claim or reviewer_synthesis",
                    )
            self.validate_numbers(note, field, quote, lists["numbers"], combined, path)
            if (
                field in {"key_result", "methods_conditions"}
                and not lists["conditions"]
                and CONDITION_CUE_RE.search(quote)
            ):
                self.error(
                    "MISSING_CONDITION",
                    f"{path}.conditions",
                    "the quote has a condition cue but no exact condition span was retained",
                )
        record = {
            "note": note,
            "note_id": note_id,
            "section_id": outline["section_id"],
            "section_heading": outline["heading"],
            "section_index": section_index,
            "note_index": note_index,
            "field": field,
            "path": path,
        }
        self.notes.append(record)
        if note_id is not None:
            if note_id in self.notes_by_id:
                self.error("DUPLICATE_NOTE_ID", f"{path}.id", note_id)
            else:
                self.notes_by_id[note_id] = record
        return field

    def validate_evidence(
        self, evidence: dict[str, Any], outline: dict[str, Any], path: str
    ) -> str | None:
        quote = evidence.get("quote")
        if not nonempty_string(quote):
            self.error("REQUIRED_STRING", f"{path}.quote", "exact quote required")
            return None
        if quote != quote.strip():
            self.error(
                "QUOTE_EDGE_WHITESPACE",
                f"{path}.quote",
                "trim leading/trailing whitespace and keep the exact interior text",
            )
        if evidence.get("section_id") != outline["section_id"]:
            self.error(
                "EVIDENCE_SECTION_MISMATCH",
                f"{path}.section_id",
                f"expected {outline['section_id']!r}",
            )
        if evidence.get("section_heading") != outline["heading"]:
            self.error(
                "EVIDENCE_HEADING_MISMATCH",
                f"{path}.section_heading",
                f"expected {outline['heading']!r}",
            )
        quote_hash = evidence.get("quote_sha256")
        if not isinstance(quote_hash, str) or not re.fullmatch(
            r"[0-9a-f]{64}", quote_hash
        ):
            self.error(
                "QUOTE_HASH_FORMAT",
                f"{path}.quote_sha256",
                "expected 64 lowercase hexadecimal characters",
            )
        elif quote_hash != sha256_text(quote):
            self.error(
                "QUOTE_HASH_MISMATCH",
                f"{path}.quote_sha256",
                "hash must be SHA-256 of the exact quote encoded as UTF-8",
            )
        for key in ("paragraph", "quote_occurrence"):
            value = evidence.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                self.error(
                    "LOCATOR",
                    f"{path}.{key}",
                    f"{key} must be a 1-based integer",
                )
        if "body_start" not in outline or "section_end" not in outline:
            return quote
        body_start = outline["body_start"]
        body = self.text[body_start : outline["section_end"]]
        positions = occurrences(body, quote)
        if not positions:
            self.error(
                "QUOTE_NOT_FOUND",
                f"{path}.quote",
                f"exact quote not found inside section {outline['section_id']!r}",
            )
            return quote
        quote_occurrence = evidence.get("quote_occurrence")
        if not isinstance(quote_occurrence, int) or isinstance(quote_occurrence, bool):
            return quote
        if quote_occurrence < 1 or quote_occurrence > len(positions):
            self.error(
                "QUOTE_OCCURRENCE",
                f"{path}.quote_occurrence",
                f"quote occurs {len(positions)} time(s) in this section",
            )
            return quote
        absolute_start = body_start + positions[quote_occurrence - 1]
        absolute_end = absolute_start + len(quote)
        if "\f" in quote:
            self.error(
                "QUOTE_CROSSES_PAGE",
                f"{path}.quote",
                "choose a quote within one form-feed-delimited text page",
            )
        expected_page = self.text.count("\f", 0, absolute_start) + 1
        page = evidence.get("page")
        form_feed_index = evidence.get("form_feed_index")
        if self.has_form_feeds:
            if page != expected_page or isinstance(page, bool):
                self.error(
                    "PAGE_MISMATCH",
                    f"{path}.page",
                    f"expected form-feed text page {expected_page}; never use an inferred printed page",
                )
            if form_feed_index != expected_page - 1 or isinstance(form_feed_index, bool):
                self.error(
                    "FORM_FEED_MISMATCH",
                    f"{path}.form_feed_index",
                    f"expected zero-based form-feed index {expected_page - 1}",
                )
        else:
            if page is not None:
                self.error(
                    "INVENTED_PAGE",
                    f"{path}.page",
                    "page must be null because the source has no form feeds",
                )
            if form_feed_index is not None:
                self.error(
                    "INVENTED_FORM_FEED",
                    f"{path}.form_feed_index",
                    "form_feed_index must be null because the source has no form feeds",
                )
        paragraph = next(
            (
                block
                for block in paragraphs_with_offsets(body, body_start)
                if block["start"] <= absolute_start and absolute_end <= block["end"]
            ),
            None,
        )
        if paragraph is None:
            self.error(
                "PARAGRAPH_NOT_SINGLE",
                f"{path}.quote",
                "quote must lie wholly inside one blank-line-delimited section paragraph",
            )
            return quote
        if evidence.get("paragraph") != paragraph["paragraph"]:
            self.error(
                "PARAGRAPH_MISMATCH",
                f"{path}.paragraph",
                f"expected section-relative paragraph {paragraph['paragraph']}",
            )
        figure_table = evidence.get("figure_table")
        detected = FIGURE_TABLE_RE.search(paragraph["text"])
        if figure_table is not None:
            if not nonempty_string(figure_table) or figure_table not in paragraph["text"]:
                self.error(
                    "FIGURE_TABLE_NOT_FOUND",
                    f"{path}.figure_table",
                    "figure/table label must occur exactly in the quoted paragraph",
                )
        elif detected:
            self.error(
                "MISSING_FIGURE_TABLE_LOCATOR",
                f"{path}.figure_table",
                f"quoted paragraph contains {detected.group(0)!r}; retain that label",
            )
        return quote

    def validate_numbers(
        self,
        note: dict[str, Any],
        field: str | None,
        quote: str,
        number_spans: list[str],
        combined: str,
        path: str,
    ) -> None:
        quote_tokens = number_tokens(quote)
        claim_tokens = number_tokens(combined)
        span_tokens = [token for span in number_spans for token in number_tokens(span)]
        for token in claim_tokens:
            if token not in quote_tokens:
                self.error(
                    "CLAIM_NUMBER_NOT_IN_QUOTE",
                    path,
                    f"claim number {token!r} is absent from the evidence quote",
                )
            if token not in span_tokens:
                self.error(
                    "CLAIM_NUMBER_NOT_RECORDED",
                    f"{path}.numbers",
                    f"claim number {token!r} needs an exact numeric source span",
                )
        if field in NUMERIC_COMPLETE_FIELDS:
            for token in quote_tokens:
                if token not in span_tokens:
                    self.error(
                        "MISSING_QUOTE_NUMBER",
                        f"{path}.numbers",
                        f"quote number {token!r} was not retained in numbers",
                    )
        for match in NUMBER_RE.finditer(quote):
            unit_match = UNIT_AFTER_RE.match(quote[match.end() :])
            if not unit_match:
                continue
            unit = unit_match.group(0).strip()
            candidates = [span for span in number_spans if match.group(0) in span]
            if candidates and not any(unit in span for span in candidates):
                self.error(
                    "MISSING_UNIT",
                    f"{path}.numbers",
                    f"numeric span for {match.group(0)!r} must retain adjacent unit {unit!r}",
                )

    def validate_not_reported(self, value: Any) -> None:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", "$.not_reported", "array required")
            return
        for index, item in enumerate(value):
            path = f"$.not_reported[{index}]"
            if not isinstance(item, dict):
                self.error("TYPE_ERROR", path, "object required")
                continue
            field = item.get("field")
            statement = item.get("statement")
            scope = item.get("scope")
            if field not in ALLOWED_FIELDS:
                self.error("UNKNOWN_FIELD", f"{path}.field", "unsupported field")
                continue
            if not nonempty_string(statement):
                self.error("REQUIRED_STRING", f"{path}.statement", "required")
                continue
            if not nonempty_string(scope):
                self.error("REQUIRED_STRING", f"{path}.scope", "required")
            self.not_reported_by_field.setdefault(field, []).append(statement)
            self.warning(
                "NOT_REPORTED",
                path,
                f"{field}: {statement} (scope: {scope})",
            )

    def validate_contradictions(self, value: Any) -> None:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", "$.contradictions", "array required")
            return
        for index, item in enumerate(value):
            path = f"$.contradictions[{index}]"
            if not isinstance(item, dict):
                self.error("TYPE_ERROR", path, "object required")
                continue
            ids = self.string_list(
                item.get("note_ids"), f"{path}.note_ids", allow_empty=False
            )
            if len(ids) < 2 or len(set(ids)) != len(ids):
                self.error(
                    "CONTRADICTION_IDS",
                    f"{path}.note_ids",
                    "provide at least two distinct note ids",
                )
            for note_id in ids:
                if note_id not in self.notes_by_id:
                    self.error(
                        "UNKNOWN_CONTRADICTION_NOTE",
                        f"{path}.note_ids",
                        note_id,
                    )
            status = item.get("status")
            if not isinstance(status, str) or status not in CONTRADICTION_STATUSES:
                self.error(
                    "CONTRADICTION_STATUS",
                    f"{path}.status",
                    "expected unresolved, explained, or source_conflict",
                )
            if not nonempty_string(item.get("explanation")):
                self.error("REQUIRED_STRING", f"{path}.explanation", "required")
            if isinstance(status, str) and status in {"unresolved", "source_conflict"}:
                self.warning(
                    "OPEN_CONTRADICTION",
                    path,
                    item.get("explanation") or "contradiction remains open",
                )

    def validate_terms(self, value: Any) -> None:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", "$.terms", "array required")
            return
        owners: dict[str, str] = {}
        canonical_seen: dict[str, int] = {}
        for index, term in enumerate(value):
            path = f"$.terms[{index}]"
            if not isinstance(term, dict):
                self.error("TYPE_ERROR", path, "object required")
                continue
            canonical = term.get("canonical")
            if not nonempty_string(canonical):
                self.error("REQUIRED_STRING", f"{path}.canonical", "required")
                continue
            canonical_key = normalized(canonical)
            if canonical_key in canonical_seen:
                self.error(
                    "DUPLICATE_TERM",
                    f"{path}.canonical",
                    f"duplicates term at index {canonical_seen[canonical_key]}",
                )
            canonical_seen[canonical_key] = index
            aliases = self.string_list(
                term.get("aliases"), f"{path}.aliases", allow_empty=False
            )
            local_seen: set[str] = set()
            for alias_index, alias in enumerate([canonical] + aliases):
                alias_key = normalized(alias)
                alias_path = (
                    f"{path}.canonical"
                    if alias_index == 0
                    else f"{path}.aliases[{alias_index - 1}]"
                )
                if alias_key in local_seen:
                    self.error(
                        "TERM_ALIAS_DUPLICATE", alias_path, "duplicate within term"
                    )
                local_seen.add(alias_key)
                if alias_key in owners and owners[alias_key] != canonical_key:
                    self.error(
                        "TERM_ALIAS_COLLISION",
                        alias_path,
                        f"alias already belongs to canonical term {owners[alias_key]!r}; no automatic conceptual merge is performed",
                    )
                else:
                    owners[alias_key] = canonical_key
            note_ids = self.string_list(
                term.get("note_ids"), f"{path}.note_ids", allow_empty=False
            )
            if len(set(note_ids)) != len(note_ids):
                self.error(
                    "DUPLICATE_TERM_NOTE", f"{path}.note_ids", "duplicate note id"
                )
            for note_id in note_ids:
                if note_id not in self.notes_by_id:
                    self.error(
                        "UNKNOWN_TERM_NOTE", f"{path}.note_ids", note_id
                    )
            if not note_ids:
                self.warning(
                    "UNLINKED_TERM", f"{path}.note_ids", "term has no linked notes"
                )

    def contradiction_pairs(self) -> set[frozenset[str]]:
        pairs: set[frozenset[str]] = set()
        contradictions = self.package.get("contradictions")
        if not isinstance(contradictions, list):
            return pairs
        for item in contradictions:
            if not isinstance(item, dict) or not isinstance(item.get("note_ids"), list):
                continue
            ids = [x for x in item["note_ids"] if isinstance(x, str)]
            for left, right in itertools.combinations(sorted(set(ids)), 2):
                pairs.add(frozenset((left, right)))
        return pairs

    def detect_duplicate_and_conflicting_notes(self) -> None:
        groups: dict[str, list[dict[str, Any]]] = {}
        for record in self.notes:
            key = record["note"].get("claim_key")
            if nonempty_string(key):
                groups.setdefault(key, []).append(record)
        registered = self.contradiction_pairs()
        for claim_key, records in groups.items():
            for left, right in itertools.combinations(records, 2):
                left_note = left["note"]
                right_note = right["note"]
                left_id = left_note.get("id")
                right_id = right_note.get("id")
                if not isinstance(left_id, str) or not isinstance(right_id, str):
                    continue
                pair = frozenset((left_id, right_id))
                same_content = all(
                    normalized(left_note.get(key, ""))
                    == normalized(right_note.get(key, ""))
                    for key in ("field", "author_claim", "reviewer_synthesis")
                ) and left_note.get("numbers") == right_note.get("numbers")
                left_evidence = left_note.get("evidence")
                right_evidence = right_note.get("evidence")
                left_quote = (
                    left_evidence.get("quote")
                    if isinstance(left_evidence, dict)
                    else None
                )
                right_quote = (
                    right_evidence.get("quote")
                    if isinstance(right_evidence, dict)
                    else None
                )
                if same_content and left_quote == right_quote:
                    self.error(
                        "DUPLICATE_NOTE",
                        right["path"],
                        f"duplicates {left_id!r} for claim_key {claim_key!r}",
                    )
                elif pair not in registered:
                    if same_content:
                        self.warning(
                            "REPEATED_CLAIM",
                            right["path"],
                            f"same claim as {left_id!r} with different evidence; consider separate claim keys only if the assertions differ",
                        )
                    else:
                        self.error(
                            "CLAIM_KEY_CONFLICT",
                            right["path"],
                            f"claim_key {claim_key!r} has different assertions; use distinct fine-grained keys or register a contradiction with {left_id!r}",
                        )

    def validate_change_records(self, value: Any) -> None:
        if not isinstance(value, list):
            self.error("TYPE_ERROR", "$.change_records", "array required")
            return
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                self.error(
                    "TYPE_ERROR", f"$.change_records[{index}]", "object required"
                )
                continue
            if not nonempty_string(item.get("change")):
                self.error(
                    "REQUIRED_STRING",
                    f"$.change_records[{index}].change",
                    "describe the change",
                )

    def validate_success_claim(
        self, source: dict[str, Any], coverage_matrix: list[dict[str, Any]]
    ) -> None:
        """Prevent a partial extraction/requested section from being labelled success."""
        result = self.package.get("result_fields")
        if not isinstance(result, dict):
            return
        status = result.get("status")
        if not isinstance(status, str) or not SUCCESS_STATUS_RE.fullmatch(status.strip()):
            return
        if source.get("extraction_status") != "complete":
            self.error(
                "SUCCESS_WITH_PARTIAL_EXTRACTION",
                "$.result_fields.status",
                "success requires extraction_status='complete'; retain partial status and limits otherwise",
            )
        incomplete = [
            row["section_id"]
            for row in coverage_matrix
            if row["requested"] and row["status"] != "covered"
        ]
        if incomplete:
            self.error(
                "SUCCESS_WITH_PARTIAL_SECTION",
                "$.result_fields.status",
                "success requires every requested section to be covered; incomplete: "
                + ", ".join(incomplete),
            )

    def build_coverage(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        matrix: list[dict[str, Any]] = []
        records_by_id = {
            record["outline"]["section_id"]: record for record in self.section_records
        }
        for outline in self.outline:
            section_id = outline["section_id"]
            record = records_by_id.get(section_id)
            section = record["section"] if record else {}
            fields = list(dict.fromkeys(record["fields"] if record else []))
            paragraphs = (
                paragraphs_with_offsets(
                    self.text[outline["body_start"] : outline["section_end"]],
                    outline["body_start"],
                )
                if "body_start" in outline and "section_end" in outline
                else []
            )
            noted_paragraphs: set[int] = set()
            for note_record in self.notes:
                if note_record["section_id"] != section_id:
                    continue
                if "body_start" not in outline or "section_end" not in outline:
                    continue
                evidence = note_record["note"].get("evidence")
                if not isinstance(evidence, dict) or not isinstance(evidence.get("quote"), str):
                    continue
                quote = evidence["quote"]
                occurrence = evidence.get("quote_occurrence")
                if not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1:
                    continue
                body = self.text[outline["body_start"] : outline["section_end"]]
                positions = occurrences(body, quote)
                if occurrence > len(positions):
                    continue
                start = outline["body_start"] + positions[occurrence - 1]
                end = start + len(quote)
                for block in paragraphs:
                    if block["start"] <= start and end <= block["end"]:
                        noted_paragraphs.add(block["paragraph"])
                        break
            paragraph_numbers = {block["paragraph"] for block in paragraphs}
            matrix.append(
                {
                    "order": outline["order"],
                    "section_id": section_id,
                    "heading": outline["heading"],
                    "requested": section_id in self.requested,
                    "status": section.get("status"),
                    "note_count": record["note_count"] if record else 0,
                    "source_paragraphs": len(paragraphs),
                    "paragraphs_with_evidence": sorted(noted_paragraphs),
                    "paragraphs_without_evidence": sorted(paragraph_numbers - noted_paragraphs),
                    "fields": fields,
                    "coverage_note": section.get("coverage_note"),
                    "heading_start_offset": outline.get("heading_start"),
                    "section_end_offset": outline.get("section_end"),
                }
            )
            if (
                record
                and isinstance(section.get("status"), str)
                and section.get("status") in {"covered", "partial"}
                and LIMITATION_HEADING_RE.search(outline["heading"])
                and "limitation" not in fields
            ):
                self.error(
                    "MISSING_LIMITATION_SECTION_NOTE",
                    f"$.sections[{outline['order'] - 1}].notes",
                    "a limitations section must contain a limitation note with exact source spans",
                )
        field_coverage: dict[str, Any] = {}
        coverage_fields = list(dict.fromkeys(self.required_fields + list(CORE_FIELDS)))
        for field in coverage_fields:
            if field not in ALLOWED_FIELDS:
                continue
            note_ids = [
                record["note_id"]
                for record in self.notes
                if record["field"] == field and record["note_id"] is not None
            ]
            absent = self.not_reported_by_field.get(field, [])
            coverage = "notes" if note_ids else "not_reported" if absent else "missing"
            field_coverage[field] = {
                "coverage": coverage,
                "note_ids": note_ids,
                "not_reported": absent,
            }
            if coverage == "missing":
                self.error(
                    "MISSING_REQUIRED_FIELD",
                    f"$.field_coverage.{field}",
                    f"add a {field} note or an explicit scoped not_reported entry",
                )
        return matrix, field_coverage


def inline(value: Any) -> str:
    if value is None:
        return "—"
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def display_list(value: Any) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def quote_block(text: str) -> str:
    return "\n".join("> " + line if line else ">" for line in text.splitlines())


def json_fence(value: Any) -> str:
    rendered = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", rendered)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}json\n{rendered}\n{fence}"


def render_markdown(package: dict[str, Any], report: dict[str, Any]) -> str:
    source = package.get("source") if isinstance(package.get("source"), dict) else {}
    lines = [
        f"# Section evidence notes: {source.get('title', package.get('case_id', 'untitled'))}",
        "",
        f"- Case: `{package.get('case_id')}`",
        f"- Source: `{source.get('source_id')}`",
        f"- Source SHA-256: `{report['source']['actual_text_sha256']}`",
        f"- Notes package SHA-256: `{report['source']['notes_package_sha256']}`",
        f"- Validation status: **{report['status']}**",
        f"- Extraction status: **{source.get('extraction_status')}**",
        "",
        "This file separates author/source claims from reviewer synthesis. Page numbers are form-feed-delimited text pages, never inferred printed pages.",
        "",
        "## Validation and extraction warnings",
        "",
    ]
    if report["errors"]:
        lines.append("### Errors (draft only; do not treat as validated)")
        lines.extend(
            f"- **{item['code']}** `{item['path']}`: {item['message']}"
            for item in report["errors"]
        )
    else:
        lines.append("- No validation errors.")
    if report["warnings"]:
        lines.append("### Warnings and explicit boundaries")
        lines.extend(
            f"- **{item['code']}** `{item['path']}`: {item['message']}"
            for item in report["warnings"]
        )
    else:
        lines.append("- No warnings.")
    lines.extend(
        [
            "",
            "## Source and coverage matrix",
            "",
            "| Order | Section ID | Source heading | Source offsets | Requested | Status | Notes | Evidence paragraphs | Fields |",
            "|---:|---|---|---|---|---|---:|---|---|",
        ]
    )
    for row in report["coverage_matrix"]:
        lines.append(
            "| {order} | `{section_id}` | {heading} | {start}–{end} | {requested} | {status} | {count} | {paragraphs} | {fields} |".format(
                order=row["order"],
                section_id=inline(row["section_id"]),
                heading=inline(row["heading"]),
                start=row["heading_start_offset"],
                end=row["section_end_offset"],
                requested="yes" if row["requested"] else "no",
                status=inline(row["status"]),
                count=row["note_count"],
                paragraphs=f"{len(row['paragraphs_with_evidence'])}/{row['source_paragraphs']} (without evidence: {row['paragraphs_without_evidence']})",
                fields=inline(", ".join(row["fields"])),
            )
        )
    lines.extend(["", "## Field coverage", "", "| Field | Coverage | Notes / explicit absence |", "|---|---|---|"])
    for field, row in report["field_coverage"].items():
        details = row["note_ids"] if row["coverage"] == "notes" else row["not_reported"]
        lines.append(
            f"| `{field}` | {row['coverage']} | {inline('; '.join(str(x) for x in details))} |"
        )

    outline_by_id = {
        item["section_id"]: item for item in report.get("source_matrix", [])
    }
    sections = package.get("sections") if isinstance(package.get("sections"), list) else []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            continue
        section_id = section.get("section_id")
        lookup_id = section_id if isinstance(section_id, str) else ""
        heading = outline_by_id.get(lookup_id, {}).get("heading", section_id)
        lines.extend(["", f"## {index + 1}. {heading}", "", f"Section ID: `{section_id}`; status: **{section.get('status')}**.", ""])
        if section.get("summary"):
            lines.extend(["**Section summary (reviewer):** " + str(section["summary"]), ""])
        if section.get("connection_from_previous"):
            lines.extend(["**Argument flow:** " + str(section["connection_from_previous"]), ""])
        if section.get("coverage_note"):
            lines.extend(["**Coverage boundary:** " + str(section["coverage_note"]), ""])
        notes = section.get("notes") if isinstance(section.get("notes"), list) else []
        for note in notes:
            if not isinstance(note, dict):
                continue
            lines.extend(["", f"### {note.get('id')} — {note.get('field')}", ""])
            lines.append(f"- Claim key: `{note.get('claim_key')}`")
            lines.append(f"- **Author/source claim:** {note.get('author_claim') or '—'}")
            lines.append(f"- **Reviewer synthesis:** {note.get('reviewer_synthesis') or '—'}")
            for label, key in (
                ("Exact numeric spans", "numbers"),
                ("Conditions (exact source spans)", "conditions"),
                ("Limitations (exact source spans)", "limitations"),
                ("Unresolved / not reported", "not_reported"),
            ):
                values = display_list(note.get(key))
                lines.append(f"- {label}: " + ("; ".join(values) if values else "None recorded"))
            evidence = note.get("evidence") if isinstance(note.get("evidence"), dict) else {}
            lines.extend(
                [
                    f"- Evidence: section `{evidence.get('section_id')}` / {evidence.get('section_heading')}; section paragraph {evidence.get('paragraph')}; quote occurrence {evidence.get('quote_occurrence')}; text page {evidence.get('page')}; zero-based form-feed index {evidence.get('form_feed_index')}; figure/table {evidence.get('figure_table') or '—'}.",
                    f"- Quote SHA-256: `{evidence.get('quote_sha256')}`",
                    "",
                    quote_block(str(evidence.get("quote", ""))),
                ]
            )

    lines.extend(["", "## Terms and aliases", "", "Only exact normalized aliases are deduplicated; conceptual merges are not automatic.", ""])
    terms = package.get("terms") if isinstance(package.get("terms"), list) else []
    if terms:
        for term in terms:
            if isinstance(term, dict):
                lines.append(
                    f"- **{term.get('canonical')}**; aliases: {', '.join(display_list(term.get('aliases'))) or 'none'}; notes: {', '.join(display_list(term.get('note_ids'))) or 'none'}"
                )
    else:
        lines.append("- None.")
    lines.extend(["", "## Contradictions", ""])
    contradictions = package.get("contradictions") if isinstance(package.get("contradictions"), list) else []
    if contradictions:
        for item in contradictions:
            if isinstance(item, dict):
                lines.append(
                    f"- **{item.get('status')}** {', '.join(display_list(item.get('note_ids')))}: {item.get('explanation')}"
                )
    else:
        lines.append("- None registered.")
    lines.extend(["", "## Scoped unresolved / not-reported statements", ""])
    absent = package.get("not_reported") if isinstance(package.get("not_reported"), list) else []
    if absent:
        for item in absent:
            if isinstance(item, dict):
                lines.append(
                    f"- `{item.get('field')}` ({item.get('scope')}): {item.get('statement')}"
                )
    else:
        lines.append("- None beyond note-level not_reported fields.")
    lines.extend(
        [
            "",
            "## Original result fields (lossless JSON)",
            "",
            "These values are copied from `result_fields`; the editable notes package and final `result.json` remain authoritative.",
            "",
            json_fence(package.get("result_fields", {})),
            "",
        ]
    )
    return "\n".join(lines)


def term_index(package: dict[str, Any]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    by_note: dict[str, set[str]] = {}
    names: dict[str, set[str]] = {}
    terms = package.get("terms") if isinstance(package.get("terms"), list) else []
    for term in terms:
        if not isinstance(term, dict) or not isinstance(term.get("canonical"), str):
            continue
        labels = {normalized(term["canonical"])}
        aliases = term.get("aliases") if isinstance(term.get("aliases"), list) else []
        labels.update(normalized(x) for x in aliases if isinstance(x, str))
        for label in labels:
            names.setdefault(label, set()).add(term["canonical"])
        note_ids = term.get("note_ids") if isinstance(term.get("note_ids"), list) else []
        for note_id in note_ids:
            if isinstance(note_id, str):
                by_note.setdefault(note_id, set()).update(labels)
    return by_note, names


def search_results(
    package: dict[str, Any], validator: Validator, args: argparse.Namespace
) -> list[dict[str, Any]]:
    query = args.query.casefold()
    query_terms = args.query.casefold().split() if args.query_mode == "all_terms" else []
    fields = set(args.field or [])
    sections = set(args.section or [])
    requested_terms = {normalized(x) for x in (args.term or [])}
    note_terms, term_names = term_index(package)
    results: list[dict[str, Any]] = []
    for record in validator.notes:
        note = record["note"]
        note_id = note.get("id")
        if fields and note.get("field") not in fields:
            continue
        if sections and record["section_id"] not in sections:
            continue
        labels = note_terms.get(note_id, set())
        if requested_terms:
            note_canonicals: set[str] = set()
            for label in labels:
                note_canonicals.update(term_names.get(label, {label}))
            terms_match = all(
                not note_canonicals.isdisjoint(term_names.get(requested, {requested}))
                for requested in requested_terms
            )
            if not terms_match:
                continue
        evidence = note.get("evidence") if isinstance(note.get("evidence"), dict) else {}
        haystacks: dict[str, str] = {
            "id": str(note_id),
            "field": str(note.get("field", "")),
            "claim_key": str(note.get("claim_key", "")),
            "author_claim": str(note.get("author_claim", "")),
            "reviewer_synthesis": str(note.get("reviewer_synthesis", "")),
            "numbers": "\n".join(display_list(note.get("numbers"))),
            "conditions": "\n".join(display_list(note.get("conditions"))),
            "limitations": "\n".join(display_list(note.get("limitations"))),
            "not_reported": "\n".join(display_list(note.get("not_reported"))),
            "section": record["section_heading"],
            "evidence_quote": str(evidence.get("quote", "")),
            "terms": "\n".join(sorted(labels)),
        }
        if query_terms:
            combined = "\n".join(haystacks.values()).casefold()
            if not all(term in combined for term in query_terms):
                continue
            matched_on = sorted(
                key
                for key, value in haystacks.items()
                if any(term in value.casefold() for term in query_terms)
            )
        else:
            matched_on = (
                sorted(key for key, value in haystacks.items() if query in value.casefold())
                if query
                else []
            )
            if query and not matched_on:
                continue
        results.append(
            {
                "section_id": record["section_id"],
                "section_heading": record["section_heading"],
                "section_index": record["section_index"] + 1,
                "note_index": record["note_index"] + 1,
                "matched_on": matched_on,
                "note": copy.deepcopy(note),
            }
        )
    return results


def write_output(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def write_json(path: Path, value: Any) -> None:
    write_output(
        path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )


def ensure_distinct_paths(source: Path, package: Path, output: Path) -> None:
    resolved = [
        os.path.normcase(str(path.resolve()))
        for path in (source, package, output)
    ]
    if len(set(resolved)) != len(resolved):
        raise InputError("--source-text, --notes-package, and --output must be distinct files")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="section_notes.py",
        description="Draft, validate, synchronize results, search, or export section-aligned evidence notes from existing UTF-8 text.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument("--source-text", required=True, type=Path)
        subparser.add_argument("--notes-package", required=True, type=Path)
        subparser.add_argument("--output", required=True, type=Path)

    draft = subparsers.add_parser(
        "draft", help="write a partial verbatim section-passage package and original-contract result"
    )
    draft.add_argument("--source-text", required=True, type=Path)
    draft.add_argument("--case-json", required=True, type=Path)
    draft.add_argument("--task-md", required=True, type=Path)
    draft.add_argument("--output", required=True, type=Path, help="new notes.json; never overwritten")
    draft.add_argument("--result-output", required=True, type=Path, help="new result.json; never overwritten")
    draft.add_argument(
        "--heading",
        action="append",
        required=True,
        metavar="SECTION_ID[@N]=EXACT_HEADING",
        help="real heading in source order; repeatable; @N selects an exact occurrence",
    )
    draft.add_argument("--source-id", help="stable source identifier; default derives from case_id")
    draft.add_argument("--title", help="verified paper title; otherwise explicitly marked unverified")
    draft.add_argument(
        "--extraction-status",
        choices=sorted(EXTRACTION_STATUSES - {"failed"}),
        default="partial",
        help="default partial; choose complete only after source inspection",
    )
    draft.add_argument("--extraction-warning", action="append", help="honest extraction boundary; repeatable")

    common(subparsers.add_parser("validate", help="write a validation and coverage report"))
    common(subparsers.add_parser("export", help="write readable Markdown notes"))
    common(
        subparsers.add_parser(
            "sync-result",
            help="validate notes, then write and read back exact result_fields as result JSON",
        )
    )
    search = subparsers.add_parser("search", help="write deterministic filtered note results as JSON")
    common(search)
    search.add_argument("--query", default="", help="case-insensitive query; empty matches all")
    search.add_argument(
        "--query-mode",
        choices=("literal", "all_terms"),
        default="literal",
        help="literal substring (default) or ANDed whitespace-delimited terms across each note",
    )
    search.add_argument(
        "--allow-invalid",
        action="store_true",
        help="return explicitly draft-only matches from an invalid partial package; command still exits 1",
    )
    search.add_argument("--field", action="append", choices=ALLOWED_FIELDS)
    search.add_argument("--section", action="append", help="source outline section_id; repeatable")
    search.add_argument("--term", action="append", help="exact normalized canonical term or alias; repeatable")
    return parser


def run_draft(args: argparse.Namespace) -> int:
    """Write and read back a new partial draft without overwriting human work."""
    named_paths = {
        "--source-text": args.source_text,
        "--case-json": args.case_json,
        "--task-md": args.task_md,
        "--output": args.output,
        "--result-output": args.result_output,
    }
    resolved = [os.path.normcase(str(path.resolve())) for path in named_paths.values()]
    if len(set(resolved)) != len(resolved):
        raise InputError("all draft input and output paths must be distinct files")
    for name, path in (("--output", args.output), ("--result-output", args.result_output)):
        if path.exists():
            raise InputError(f"refusing to overwrite existing draft output {name}: {path}")
    source_text, source_hash, source_bytes = read_source(args.source_text)
    case, case_hash = read_json(args.case_json)
    task_text, task_hash = read_utf8_document(args.task_md)
    package, result = build_draft_package(
        source_text, source_hash, case, case_hash, task_text, task_hash, args
    )
    write_json(args.output, package)
    write_json(args.result_output, result)
    package, package_hash = read_json(args.output)
    result_readback, _ = read_json(args.result_output)
    if result_readback != package.get("result_fields"):
        raise InputError("result.json readback differs from notes.json result_fields")
    report = Validator(
        package, source_text, source_hash, source_bytes, package_hash
    ).validate()
    print(
        f"draft: {report['status']}; result=partial; "
        f"{len(report['errors'])} error(s), {len(report['warnings'])} warning(s); "
        f"output={args.output.resolve()}; result_output={args.result_output.resolve()}"
    )
    return 0 if report["valid"] else 1


def run(args: argparse.Namespace) -> int:
    if args.command == "draft":
        return run_draft(args)
    ensure_distinct_paths(args.source_text, args.notes_package, args.output)
    source_text, source_hash, source_bytes = read_source(args.source_text)
    package, package_hash = read_json(args.notes_package)
    validator = Validator(
        package, source_text, source_hash, source_bytes, package_hash
    )
    report = validator.validate()
    if args.command == "validate":
        write_json(args.output, report)
    elif args.command == "export":
        write_output(args.output, render_markdown(package, report))
    elif args.command == "sync-result":
        if not report["valid"]:
            print(
                f"sync-result: {report['status']}; "
                f"{len(report['errors'])} error(s), {len(report['warnings'])} warning(s); "
                "result not written; run validate for details"
            )
            return 1
        write_json(args.output, package["result_fields"])
        result_readback, _ = read_json(args.output)
        if result_readback != package["result_fields"]:
            raise InputError("synchronized result.json readback differs from notes.json result_fields")
    elif args.command == "search":
        results = (
            search_results(package, validator, args)
            if report["valid"] or args.allow_invalid
            else []
        )
        write_json(
            args.output,
            {
                "schema_version": SCHEMA_VERSION,
                "case_id": package.get("case_id"),
                "status": report["status"],
                "source_sha256": source_hash,
                "notes_package_sha256": package_hash,
                "query": args.query,
                "query_mode": args.query_mode,
                "query_terms": args.query.casefold().split() if args.query_mode == "all_terms" else [],
                "results_validated": report["valid"],
                "draft_only": not report["valid"],
                "filters": {
                    "field": args.field or [],
                    "section": args.section or [],
                    "term": args.term or [],
                },
                "count": len(results),
                "results": results,
                "errors": report["errors"],
                "warnings": report["warnings"],
            },
        )
    else:
        raise InputError(f"unsupported command {args.command!r}")
    print(
        f"{args.command}: {report['status']}; "
        f"{len(report['errors'])} error(s), {len(report['warnings'])} warning(s); "
        f"output={args.output.resolve()}"
    )
    return 0 if report["valid"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except (InputError, OSError) as exc:
        print(f"input/output error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # Stable documented exit for an unexpected program failure.
        print(f"internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
