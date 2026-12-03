#!/usr/bin/env python3
"""Validate source-bound scientific assertions and export JSON plus JSON-LD.

Standard library only. The JSON-LD output is an evidence graph, not a signed or
trusty Nanopublication.
"""

from __future__ import annotations

import argparse
import bisect
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any


PROFILE_V1 = "nanopublication-evidence/1.0"
PROFILE = "nanopublication-evidence/2.0"
ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
METADATA_FIELDS = ("title", "authors", "year", "version", "identifiers")
CLAIM_ORIGINS = {"author_assertion", "author_inference", "reviewer_inference"}
EVIDENCE_MODES = {"direct", "indirect_inference"}
EVIDENCE_STRENGTHS = {"strong", "moderate", "weak", "insufficient"}
EVIDENCE_SUFFICIENCY = {"sufficient", "insufficient"}
CONFIDENCE_LEVELS = {"low": 1, "moderate": 2, "high": 3}
DEFERRED_REASONS = {
    "not_reported", "evidence_missing", "evidence_insufficient", "source_inaccessible",
    "unextracted_figure_or_table", "ambiguous", "conflicting_evidence", "other",
}
IDENTIFIER_PATTERNS = {
    "doi": re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE),
    "pmid": re.compile(r"[1-9]\d{0,8}"),
    "pmcid": re.compile(r"PMC[1-9]\d*", re.IGNORECASE),
    "arxiv": re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]+/\d{7})(?:v\d+)?", re.IGNORECASE),
}

# Direction is preserved for every asymmetric relation. Symmetric relations are
# normalized only for duplicate/contradiction detection, not rewritten in output.
# V2 additionally requires an explicit source cue that maps to the controlled
# predicate; an implicit or distorted triple must use a faithful proposition.
RELATIONS = {
    "activates": {"symmetric": False, "meaning": "The subject directly initiates or increases activity of the object.", "cue": r"activate(?:s|d)?|activation"},
    "associated_with": {"symmetric": True, "meaning": "The subject and object co-occur or are linked without implied causation or direction.", "cue": r"(?:associated|linked|related)(?:\s+with|\s+to)?"},
    "binds": {"symmetric": False, "meaning": "The subject physically binds the object.", "cue": r"bind(?:s|ing)?|bound"},
    "causes": {"symmetric": False, "meaning": "The subject is reported to bring about the object; association alone is insufficient.", "cue": r"cause(?:s|d)?|causation|leads?\s+to|led\s+to"},
    "compared_with": {"symmetric": False, "meaning": "The subject is the compared entity and the object is the comparator stated in the source.", "cue": r"compared(?:\s+with|\s+to)?|versus|vs\.?"},
    "correlates_with": {"symmetric": True, "meaning": "The subject and object have a stated statistical covariation, without implied causation.", "cue": r"(?:correlate(?:s|d)?|correlation)(?:\s+with)?"},
    "decreases": {"symmetric": False, "meaning": "The subject reduces or lowers the object.", "cue": r"decrease(?:s|d)?|reduc(?:es|ed)|lower(?:s|ed)?"},
    "derives_from": {"symmetric": False, "meaning": "The subject originates from the object.", "cue": r"derive(?:s|d)?\s+from|originates?\s+from"},
    "different_from": {"symmetric": True, "meaning": "The subject and object are explicitly distinguished.", "cue": r"different\s+from|differs?\s+from|distinct\s+from"},
    "downregulates": {"symmetric": False, "meaning": "The subject downregulates the object.", "cue": r"down-?regulate(?:s|d)?|down-?regulation"},
    "expresses": {"symmetric": False, "meaning": "The subject expresses the object, preserving biological direction.", "cue": r"express(?:es|ed|ion)?"},
    "has_part": {"symmetric": False, "meaning": "The whole subject contains the component object.", "cue": r"has\s+parts?|contains?|includes?"},
    "has_property": {"symmetric": False, "meaning": "The subject has the named property object.", "cue": r"has\s+propert(?:y|ies)|exhibits?"},
    "has_value": {"symmetric": False, "meaning": "The subject has the literal value object.", "cue": r"has\s+values?|="},
    "increases": {"symmetric": False, "meaning": "The subject increases or elevates the object.", "cue": r"increase(?:s|d)?|elevate(?:s|d)?|higher"},
    "inhibits": {"symmetric": False, "meaning": "The subject inhibits the object.", "cue": r"inhibit(?:s|ed|ion)?"},
    "located_in": {"symmetric": False, "meaning": "The subject is located in the object.", "cue": r"located\s+in|localized\s+(?:in|to)|resides?\s+in"},
    "measures": {"symmetric": False, "meaning": "The subject measures the object; do not reverse instrument and measurand.", "cue": r"measure(?:s|d)?|measurement"},
    "part_of": {"symmetric": False, "meaning": "The component subject belongs to the whole object.", "cue": r"part\s+of|component\s+of"},
    "predicts": {"symmetric": False, "meaning": "The subject predicts the object without implying a causal effect.", "cue": r"predict(?:s|ed|ion)?"},
    "prevents": {"symmetric": False, "meaning": "The subject prevents the object.", "cue": r"prevent(?:s|ed|ion)?"},
    "produces": {"symmetric": False, "meaning": "The subject produces the object.", "cue": r"produce(?:s|d)?|production"},
    "regulates": {"symmetric": False, "meaning": "The subject regulates the object without an asserted up/down direction.", "cue": r"regulate(?:s|d)?|regulation"},
    "same_as": {"symmetric": True, "meaning": "The subject and object are explicitly the same entity.", "cue": r"same\s+as|identical\s+to|equivalent\s+to"},
    "treats": {"symmetric": False, "meaning": "The subject is used to treat the object.", "cue": r"treat(?:s|ed|ment)?"},
    "upregulates": {"symmetric": False, "meaning": "The subject upregulates the object.", "cue": r"up-?regulate(?:s|d)?|up-?regulation"},
    "uses": {"symmetric": False, "meaning": "The subject uses the object as a method, material, or resource.", "cue": r"use(?:s|d)?|using"},
}

NEGATION_RE = re.compile(
    r"\b(?:no|not|never|neither|without|failed\s+to|did\s+not|does\s+not|do\s+not)\b"
    r"|未|没有|无|不",
    re.IGNORECASE,
)
RELATION_CUE_RE = re.compile(
    r"\b(?:is|are|was|were|has|have|had|increases?|increased|decreases?|decreased|"
    r"improves?|improved|reduces?|reduced|causes?|caused|inhibits?|inhibited|"
    r"activates?|activated|predicts?|predicted|associated|correlated|binds?|bound|"
    r"treats?|treated|prevents?|prevented|expresses?|expressed)\b",
    re.IGNORECASE,
)


class InputError(Exception):
    """A command-line or package-level input error."""


def reject_json_constant(value: str) -> None:
    raise InputError("Non-standard JSON numeric constant is not allowed: " + value)


def parse_json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise InputError("Non-finite JSON number is not allowed: " + value)
    return parsed


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def actual_bool(value: Any) -> bool:
    return type(value) is bool


def actual_int(value: Any) -> bool:
    return type(value) is int


def norm(value: str) -> str:
    return " ".join(value.split()).casefold()


class IssueLog:
    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []

    def add(
        self,
        severity: str,
        code: str,
        path: str,
        message: str,
        **details: Any,
    ) -> None:
        issue: dict[str, Any] = {
            "severity": severity,
            "code": code,
            "path": path,
            "message": message,
        }
        issue.update(details)
        self.issues.append(issue)

    def error(self, code: str, path: str, message: str, **details: Any) -> None:
        self.add("error", code, path, message, **details)

    def review(self, code: str, path: str, message: str, **details: Any) -> None:
        self.add("review", code, path, message, **details)

    @property
    def has_errors(self) -> bool:
        return any(issue["severity"] == "error" for issue in self.issues)

    @property
    def has_reviews(self) -> bool:
        return any(issue["severity"] == "review" for issue in self.issues)

    def sorted(self) -> list[dict[str, Any]]:
        return sorted(
            self.issues,
            key=lambda item: (
                item["severity"],
                item["code"],
                item["path"],
                item["message"],
                canonical_json({k: v for k, v in item.items() if k not in {"severity", "code", "path", "message"}}),
            ),
        )


class SourceIndex:
    """Exact UTF-8 source text with global lines and form-feed-delimited pages."""

    LOCATOR_FIELDS = {"page", "end_page", "start_line", "end_line", "section", "start_char", "end_char"}

    def __init__(self, path: Path) -> None:
        raw = path.read_bytes()
        self.file_sha256 = sha256_bytes(raw)
        self.text = raw.decode("utf-8-sig")
        self.text_sha256 = sha256_text(self.text)
        self.line_starts = [0]
        self.line_starts.extend(match.end() for match in re.finditer("\n", self.text))
        self.sections = self._index_sections()

    def _index_sections(self) -> list[str | None]:
        sections: list[str | None] = []
        heading_stack: list[tuple[int, str]] = []
        plain_section: str | None = None
        for index, start in enumerate(self.line_starts):
            end = self.line_starts[index + 1] - 1 if index + 1 < len(self.line_starts) else len(self.text)
            line = self.text[start:end].rstrip("\r").lstrip("\f")
            markdown = re.match(r"^\s{0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$", line)
            plain = re.match(
                r"^\s*(?:(\d+(?:\.\d+)*)[.)]?\s+)?"
                r"(abstract|introduction|background|methods?|materials\s+and\s+methods|results?|"
                r"discussion|conclusions?|limitations|references|acknowledg(?:e)?ments|supplementary\s+material)\s*$",
                line,
                re.IGNORECASE,
            )
            if markdown:
                level = len(markdown.group(1))
                title = markdown.group(2).strip()
                heading_stack = [item for item in heading_stack if item[0] < level]
                heading_stack.append((level, title))
                plain_section = None
            elif plain and not markdown:
                number = plain.group(1)
                level = number.count(".") + 1 if number else 1
                title = ((number + " ") if number else "") + plain.group(2).strip()
                heading_stack = [item for item in heading_stack if item[0] < level]
                heading_stack.append((level, title))
                plain_section = title
            if heading_stack:
                sections.append(heading_stack[-1][1])
            else:
                sections.append(plain_section)
        return sections

    def summary(self) -> dict[str, Any]:
        return {
            "file_sha256": self.file_sha256,
            "text_sha256": self.text_sha256,
            "character_count": len(self.text),
            "page_count": self.text.count("\f") + 1,
            "line_count": len(self.line_starts),
            "form_feed_pages": "\f" in self.text,
            "locator_convention": "page=1-based form-feed page; lines=1-based global LF-delimited lines; start_char/end_char=0-based Unicode half-open offsets; section=nearest current Markdown or recognized plain-text heading",
        }

    def _position(self, offset: int) -> tuple[int, int, str | None]:
        line_index = max(0, bisect.bisect_right(self.line_starts, offset) - 1)
        page = self.text.count("\f", 0, offset) + 1
        section = self.sections[line_index] if line_index < len(self.sections) else None
        return page, line_index + 1, section

    def occurrences(self, quote: str) -> list[dict[str, Any]]:
        if not quote:
            return []
        found: list[dict[str, Any]] = []
        start = self.text.find(quote)
        while start >= 0:
            end = start + len(quote)
            page, start_line, section = self._position(start)
            end_page, end_line, _ = self._position(end - 1)
            actual: dict[str, Any] = {
                "page": page,
                "end_page": end_page,
                "start_line": start_line,
                "end_line": end_line,
                "start_char": start,
                "end_char": end,
            }
            if section is not None:
                actual["section"] = section
            found.append(actual)
            start = self.text.find(quote, start + 1)
        return found

    def resolve_binding(self, binding: Any, path: str, log: IssueLog, require_grounding: bool = False) -> dict[str, Any]:
        if not isinstance(binding, dict):
            log.error("INVALID_EVIDENCE_BINDING", path, "Evidence binding must be an object.")
            return {"quote": "", "locator": {}}
        allowed = {"id", "quote", "locator"}
        if require_grounding:
            allowed.update({"anchors", "minimality_rationale"})
        unknown = sorted(set(binding) - allowed)
        for key in unknown:
            log.error("UNKNOWN_EVIDENCE_FIELD", path + "." + key, "Unknown evidence-binding field.")
        quote = binding.get("quote")
        locator = binding.get("locator")
        if not nonempty_string(quote):
            log.error("MISSING_EVIDENCE_QUOTE", path + ".quote", "A nonempty exact source quote is required.")
            return {"quote": quote if isinstance(quote, str) else "", "locator": locator if isinstance(locator, dict) else {}}
        if not isinstance(locator, dict):
            log.error("MISSING_EVIDENCE_LOCATOR", path + ".locator", "A locator object is required.")
            return {"quote": quote, "locator": {}}
        for key in sorted(set(locator) - self.LOCATOR_FIELDS):
            log.error("UNKNOWN_LOCATOR_FIELD", path + ".locator." + key, "Unknown locator field.")
        for key in ("page", "start_line", "end_line"):
            if key not in locator:
                log.error("MISSING_LOCATOR_FIELD", path + ".locator." + key, "Required locator field is missing.")
            elif not actual_int(locator[key]) or locator[key] < 1:
                log.error("INVALID_LOCATOR_FIELD", path + ".locator." + key, "Locator value must be a positive integer.")
        if "end_page" in locator and (not actual_int(locator["end_page"]) or locator["end_page"] < 1):
            log.error("INVALID_LOCATOR_FIELD", path + ".locator.end_page", "end_page must be a positive integer.")
        for key in ("start_char", "end_char"):
            if key in locator and (not actual_int(locator[key]) or locator[key] < 0):
                log.error("INVALID_LOCATOR_FIELD", path + ".locator." + key, "Character offsets must be nonnegative integers.")
        if "section" in locator and not nonempty_string(locator["section"]):
            log.error("INVALID_LOCATOR_FIELD", path + ".locator.section", "Section must be a nonempty string when supplied.")

        candidates = self.occurrences(quote)
        if not candidates:
            log.error("QUOTE_NOT_FOUND", path + ".quote", "Quote is not an exact substring of the decoded source text.")
            return {"quote": quote, "quote_sha256": sha256_text(quote), "locator": copy.deepcopy(locator)}
        matching = [
            actual
            for actual in candidates
            if all(key in actual and actual[key] == locator[key] for key in locator if key in self.LOCATOR_FIELDS)
        ]
        if not matching:
            log.error(
                "QUOTE_LOCATOR_MISMATCH",
                path + ".locator",
                "No exact quote occurrence matches the supplied locator.",
                actual_occurrences=candidates,
            )
            return {"quote": quote, "quote_sha256": sha256_text(quote), "locator": copy.deepcopy(locator)}
        if len(matching) > 1:
            log.error(
                "AMBIGUOUS_QUOTE_LOCATION",
                path + ".locator",
                "More than one exact occurrence matches; add start_char/end_char to disambiguate.",
                actual_occurrences=matching,
            )
        actual = matching[0]
        return {"quote": quote, "quote_sha256": sha256_text(quote), "locator": actual}


def validate_unknown_fields(value: dict[str, Any], allowed: set[str], path: str, log: IssueLog) -> None:
    for key in sorted(set(value) - allowed):
        log.error("UNKNOWN_FIELD", path + "." + key, "Field is not part of this package schema.")


def validate_source(source: Any, index: SourceIndex, log: IssueLog, is_v2: bool = False) -> dict[str, Any]:
    if not isinstance(source, dict):
        log.error("INVALID_SOURCE", "source", "Source metadata must be an object.")
        return {}
    validate_unknown_fields(
        source,
        {"paper_id", "title", "authors", "year", "version", "identifiers", "metadata_gaps", "metadata_evidence", "data_source", "file_sha256"},
        "source",
        log,
    )
    resolved = copy.deepcopy(source)
    paper_id = source.get("paper_id")
    if not nonempty_string(paper_id) or not ID_RE.fullmatch(paper_id) or len(paper_id) > 64:
        log.error("INVALID_SOURCE_ID", "source.paper_id", "paper_id must be a lowercase kebab-case local identifier of at most 64 characters.")

    expected_hash = source.get("file_sha256")
    if expected_hash is not None:
        if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
            log.error("INVALID_SOURCE_HASH", "source.file_sha256", "file_sha256 must be 64 lowercase hexadecimal characters.")
        elif expected_hash != index.file_sha256:
            log.error("SOURCE_HASH_MISMATCH", "source.file_sha256", "Declared hash does not match the supplied source bytes.", actual=index.file_sha256)

    gaps = source.get("metadata_gaps")
    if not isinstance(gaps, list) or any(not isinstance(item, str) for item in gaps):
        log.error("INVALID_METADATA_GAPS", "source.metadata_gaps", "metadata_gaps must be a list of field names.")
        gaps = []
    elif len(set(gaps)) != len(gaps) or any(item not in METADATA_FIELDS for item in gaps):
        log.error("INVALID_METADATA_GAPS", "source.metadata_gaps", "metadata_gaps contains duplicates or unsupported fields.")
    for field in METADATA_FIELDS:
        present = field in source and source[field] is not None
        if present and field in gaps:
            log.error("METADATA_GAP_CONFLICT", "source.metadata_gaps", "A reported field cannot also be listed as a gap.", field=field)
        if not present and field not in gaps:
            log.error("UNDECLARED_METADATA_GAP", "source.metadata_gaps", "Unavailable metadata must be explicitly listed as a gap.", field=field)

    if "title" in source and not nonempty_string(source["title"]):
        log.error("INVALID_SOURCE_METADATA", "source.title", "Title must be a nonempty string.")
    if "authors" in source and (
        not isinstance(source["authors"], list)
        or not source["authors"]
        or any(not nonempty_string(author) for author in source["authors"])
    ):
        log.error("INVALID_SOURCE_METADATA", "source.authors", "Authors must be a nonempty list of nonempty strings when reported.")
    if "year" in source and (not actual_int(source["year"]) or not 1000 <= source["year"] <= 9999):
        log.error("INVALID_SOURCE_METADATA", "source.year", "Year must be a four-digit integer when reported.")
    if "version" in source and not nonempty_string(source["version"]):
        log.error("INVALID_SOURCE_METADATA", "source.version", "Version must be a nonempty string.")
    if "identifiers" in source and (
        not isinstance(source["identifiers"], dict)
        or not source["identifiers"]
        or any(not nonempty_string(key) or not nonempty_string(value) for key, value in source["identifiers"].items())
    ):
        log.error("INVALID_SOURCE_METADATA", "source.identifiers", "Identifiers must be a nonempty object of nonempty string values.")
    elif is_v2 and isinstance(source.get("identifiers"), dict):
        for key, value in source["identifiers"].items():
            pattern = IDENTIFIER_PATTERNS.get(key.lower()) if isinstance(key, str) else None
            if pattern is None:
                log.error(
                    "UNCONTROLLED_IDENTIFIER",
                    "source.identifiers." + str(key),
                    "V2 accepts only doi, pmid, pmcid, or arxiv keys; retain other labels in data_source details instead.",
                    allowed=sorted(IDENTIFIER_PATTERNS),
                )
            elif not isinstance(value, str) or not pattern.fullmatch(value):
                log.error(
                    "INVALID_IDENTIFIER_SYNTAX",
                    "source.identifiers." + key,
                    "Identifier does not have the required bare syntax for its declared type; verify it against the exact source quote.",
                    identifier_type=key.lower(),
                )

    data_source = source.get("data_source")
    if not isinstance(data_source, dict) or not nonempty_string(data_source.get("name")):
        log.error("INVALID_DATA_SOURCE", "source.data_source", "data_source must be an object with a nonempty logical name.")
    elif not isinstance(data_source.get("extraction"), str) or data_source.get("extraction") not in {"plain_text", "markdown", "pdf_text_extraction", "ocr", "other", "unknown"}:
        log.error("INVALID_DATA_SOURCE", "source.data_source.extraction", "Use plain_text, markdown, pdf_text_extraction, ocr, other, or unknown.")

    metadata_evidence = source.get("metadata_evidence", {})
    if not isinstance(metadata_evidence, dict):
        log.error("INVALID_METADATA_EVIDENCE", "source.metadata_evidence", "metadata_evidence must be an object.")
        metadata_evidence = {}
    for field in sorted(set(metadata_evidence) - set(METADATA_FIELDS)):
        log.error("INVALID_METADATA_EVIDENCE", "source.metadata_evidence." + field, "Unsupported metadata evidence field.")
    resolved_evidence: dict[str, Any] = {}
    for field in METADATA_FIELDS:
        if field not in source or source[field] is None:
            continue
        binding = metadata_evidence.get(field)
        if binding is None:
            log.error("MISSING_METADATA_EVIDENCE", "source.metadata_evidence." + field, "Reported source metadata requires exact source-text evidence.")
            continue
        resolved_binding = index.resolve_binding(binding, "source.metadata_evidence." + field, log)
        resolved_evidence[field] = resolved_binding
        quote = resolved_binding.get("quote", "")
        value = source[field]
        missing_values: list[str] = []
        if field in {"title", "version"} and isinstance(value, str) and value not in quote:
            missing_values.append(value)
        elif field == "year" and actual_int(value) and str(value) not in quote:
            missing_values.append(str(value))
        elif field == "authors" and isinstance(value, list):
            missing_values.extend(author for author in value if isinstance(author, str) and author not in quote)
        elif field == "identifiers" and isinstance(value, dict):
            missing_values.extend(item for item in value.values() if isinstance(item, str) and item not in quote)
        if missing_values:
            log.error(
                "SOURCE_METADATA_VALUE_MISMATCH",
                "source." + field,
                "Metadata value is not contained in its exact evidence quote.",
                missing_values=missing_values,
            )
    resolved["metadata_evidence"] = resolved_evidence
    return resolved


def compound_review_reasons(assertion: dict[str, Any]) -> list[str]:
    proposition = assertion.get("proposition")
    reasons: list[str] = []
    if isinstance(proposition, str):
        if re.search(r";|；|\brespectively\b|\bwhereas\b|\bin\s+contrast\b|\bwhile\b|此外|同时|并且|分别", proposition, re.IGNORECASE):
            reasons.append("A clause separator or contrast/respective marker may join independently assessable propositions.")
        if re.search(r"\b(?:and|but)\b|以及|并且", proposition, re.IGNORECASE) and len(RELATION_CUE_RE.findall(proposition)) >= 2:
            reasons.append("A conjunction joins two or more relation cues; review for separate assertions.")
        qualifiers = assertion.get("qualifiers", {})
        negation = qualifiers.get("negation", False) if isinstance(qualifiers, dict) else False
        if bool(NEGATION_RE.search(proposition)) != negation:
            reasons.append("Proposition negation wording and the explicit negation flag differ; review polarity.")
    spo = assertion.get("spo")
    if isinstance(spo, dict):
        for role in ("subject", "object"):
            value = spo.get(role)
            if isinstance(value, str) and re.search(r"\s+and\s+|\s*以及\s*|；", value, re.IGNORECASE):
                reasons.append("The " + role + " may contain multiple entities; confirm that this is one intended group entity.")
    return reasons


def obviously_compound(assertion: dict[str, Any]) -> bool:
    """Conservative V2 stop rule for explicitly coordinated independent clauses."""
    proposition = assertion.get("proposition")
    if not isinstance(proposition, str):
        return False
    if re.search(r"\brespectively\b|分别", proposition, re.IGNORECASE):
        return True
    cue_count = len(RELATION_CUE_RE.findall(proposition))
    return cue_count >= 2 and bool(
        re.search(r";|；|\b(?:and|but|whereas)\b|\bin\s+contrast\b|以及|并且|此外|同时", proposition, re.IGNORECASE)
    )


def anchor_texts(value: Any) -> list[str]:
    if nonempty_string(value):
        return [value]
    if isinstance(value, list) and value and all(nonempty_string(item) for item in value):
        return value
    return []


def required_anchor_facets(assertion: dict[str, Any]) -> set[str]:
    required = {"subject", "predicate", "object"} if "spo" in assertion else {"proposition"}
    qualifiers = assertion.get("qualifiers", {})
    if isinstance(qualifiers, dict):
        conditions = qualifiers.get("conditions")
        if isinstance(conditions, list) and conditions:
            required.add("conditions")
        if nonempty_string(qualifiers.get("scope")):
            required.add("scope")
        if qualifiers.get("negation") is True:
            required.add("negation")
    return required


def validate_evidence_grounding(
    assertion: dict[str, Any],
    raw_evidence: Any,
    resolved_evidence: list[dict[str, Any]],
    path: str,
    log: IssueLog,
) -> None:
    """Bind normalized assertion facets to literal sub-spans inside each quote."""
    allowed_facets = (
        {"subject", "predicate", "object", "conditions", "scope", "negation"}
        if "spo" in assertion
        else {"proposition", "conditions", "scope", "negation"}
    )
    covered: set[str] = set()
    seen_quotes: dict[str, int] = {}
    if not isinstance(raw_evidence, list):
        return
    for position, raw in enumerate(raw_evidence):
        if position >= len(resolved_evidence) or not isinstance(raw, dict):
            continue
        evidence_path = path + ".evidence[" + str(position) + "]"
        quote = raw.get("quote")
        if isinstance(quote, str):
            if quote in seen_quotes:
                log.error(
                    "REDUNDANT_EVIDENCE_BINDING",
                    evidence_path + ".quote",
                    "The same quote is already bound at index " + str(seen_quotes[quote]) + "; merge its anchors instead of attaching redundant evidence.",
                )
            else:
                seen_quotes[quote] = position
        anchors = raw.get("anchors")
        if not isinstance(anchors, dict) or not anchors:
            log.error(
                "MISSING_EVIDENCE_ANCHORS",
                evidence_path + ".anchors",
                "V2 requires a nonempty object mapping supported assertion facets to literal quote substrings.",
            )
        else:
            resolved_evidence[position]["anchors"] = copy.deepcopy(anchors)
            for facet, value in anchors.items():
                facet_path = evidence_path + ".anchors." + str(facet)
                if facet not in allowed_facets:
                    log.error("INVALID_ANCHOR_FACET", facet_path, "Anchor facet is not applicable to this assertion form.", allowed=sorted(allowed_facets))
                    continue
                texts = anchor_texts(value)
                if not texts:
                    log.error("INVALID_EVIDENCE_ANCHOR", facet_path, "Use one nonempty literal quote substring or a nonempty list of them.")
                    continue
                covered.add(facet)
                for anchor in texts:
                    if not isinstance(quote, str) or anchor not in quote:
                        log.error(
                            "ANCHOR_NOT_IN_QUOTE",
                            facet_path,
                            "Every anchor must occur literally and contiguously inside this evidence binding's quote.",
                            anchor=anchor,
                        )
        rationale = raw.get("minimality_rationale")
        if not nonempty_string(rationale):
            log.error(
                "MISSING_MINIMALITY_RATIONALE",
                evidence_path + ".minimality_rationale",
                "Explain why this is the smallest quote and binding set that covers its assigned facets without surrounding text.",
            )
        else:
            resolved_evidence[position]["minimality_rationale"] = rationale
    missing = sorted(required_anchor_facets(assertion) - covered)
    if missing:
        log.error(
            "INCOMPLETE_EVIDENCE_ANCHORS",
            path + ".evidence",
            "The evidence bindings do not literally anchor every required assertion facet.",
            missing_facets=missing,
        )


def validate_relation_mapping(
    assertion: dict[str, Any], resolved_evidence: list[dict[str, Any]], path: str, log: IssueLog
) -> None:
    mapping = assertion.get("relation_mapping")
    if "spo" not in assertion:
        if mapping is not None:
            log.error("UNEXPECTED_RELATION_MAPPING", path + ".relation_mapping", "Proposition-only assertions cannot contain an SPO relation mapping.")
        return
    if not isinstance(mapping, dict):
        log.error("MISSING_RELATION_MAPPING", path + ".relation_mapping", "V2 SPO assertions require an explicit controlled-relation mapping.")
        return
    validate_unknown_fields(mapping, {"evidence_id", "source_phrase", "direction", "rationale"}, path + ".relation_mapping", log)
    evidence_id = mapping.get("evidence_id")
    source_phrase = mapping.get("source_phrase")
    direction = mapping.get("direction")
    if not nonempty_string(mapping.get("rationale")):
        log.error("INVALID_RELATION_MAPPING", path + ".relation_mapping.rationale", "Explain how the source phrase establishes the predicate and subject/object direction.")
    by_evidence_id = {
        item.get("id"): item
        for item in resolved_evidence
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    binding = by_evidence_id.get(evidence_id) if isinstance(evidence_id, str) else None
    if binding is None:
        log.error("UNKNOWN_RELATION_EVIDENCE", path + ".relation_mapping.evidence_id", "The relation mapping must cite evidence belonging to this assertion.", id=evidence_id)
        return
    if not nonempty_string(source_phrase):
        log.error("INVALID_RELATION_MAPPING", path + ".relation_mapping.source_phrase", "A nonempty literal relation phrase is required.")
        return
    if source_phrase not in binding.get("quote", ""):
        log.error("RELATION_PHRASE_NOT_IN_QUOTE", path + ".relation_mapping.source_phrase", "The relation phrase must be a literal substring of the cited evidence quote.")
    predicate_anchors = anchor_texts(binding.get("anchors", {}).get("predicate")) if isinstance(binding.get("anchors"), dict) else []
    if source_phrase not in predicate_anchors:
        log.error("RELATION_ANCHOR_MISMATCH", path + ".relation_mapping.source_phrase", "The relation phrase must also be the cited binding's predicate anchor.")
    predicate = assertion.get("spo", {}).get("predicate") if isinstance(assertion.get("spo"), dict) else None
    if isinstance(predicate, str) and predicate in RELATIONS:
        if re.fullmatch(RELATIONS[predicate]["cue"], source_phrase, re.IGNORECASE) is None:
            log.error(
                "RELATION_CUE_MISMATCH",
                path + ".relation_mapping.source_phrase",
                "The literal source phrase is not an accepted explicit cue for the selected controlled predicate; use another predicate or a faithful proposition.",
                predicate=predicate,
                cue_pattern=RELATIONS[predicate]["cue"],
            )
        expected_direction = "symmetric" if RELATIONS[predicate]["symmetric"] else "subject_to_object"
        if direction != expected_direction:
            log.error(
                "RELATION_DIRECTION_MISMATCH",
                path + ".relation_mapping.direction",
                "Direction must match controlled relation semantics and preserve source subject/object order.",
                expected=expected_direction,
            )
    elif not isinstance(direction, str):
        log.error("INVALID_RELATION_MAPPING", path + ".relation_mapping.direction", "Relation direction must be a string.")


def validate_confidence(assertion: dict[str, Any], path: str, log: IssueLog) -> None:
    confidence = assertion.get("confidence")
    if not isinstance(confidence, dict):
        log.error("MISSING_CONFIDENCE", path + ".confidence", "V2 requires confidence.level and a concrete confidence.basis.")
        return
    validate_unknown_fields(confidence, {"level", "basis"}, path + ".confidence", log)
    level = confidence.get("level")
    if not isinstance(level, str) or level not in CONFIDENCE_LEVELS:
        log.error("INVALID_CONFIDENCE", path + ".confidence.level", "Use low, moderate, or high.", allowed=sorted(CONFIDENCE_LEVELS))
    if not nonempty_string(confidence.get("basis")):
        log.error("MISSING_CONFIDENCE_BASIS", path + ".confidence.basis", "State the evidence and limitations supporting this confidence level; do not report an unjustified probability.")
    strength = assertion.get("evidence_strength")
    strength_caps = {"strong": 3, "moderate": 2, "weak": 1, "insufficient": 0}
    if isinstance(level, str) and level in CONFIDENCE_LEVELS and isinstance(strength, str) and strength in strength_caps:
        if CONFIDENCE_LEVELS[level] > strength_caps[strength]:
            log.error(
                "CONFIDENCE_STRENGTH_MISMATCH",
                path + ".confidence.level",
                "Confidence cannot exceed the cap implied by declared evidence strength.",
                maximum={3: "high", 2: "moderate", 1: "low", 0: "none"}[strength_caps[strength]],
            )
    if level == "high" and assertion.get("claim_origin") == "reviewer_inference":
        log.error("REVIEWER_CONFIDENCE_TOO_HIGH", path + ".confidence.level", "A reviewer inference cannot receive high confidence merely from its source anchors.")


def validate_assertions(
    assertions: Any, index: SourceIndex, log: IssueLog, is_v2: bool = False, allow_empty: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not isinstance(assertions, list):
        log.error("INVALID_ASSERTIONS", "assertions", "assertions must be a list.")
        return [], {}
    if not assertions and not allow_empty:
        log.error("NO_ASSERTIONS", "assertions", "A valid export requires at least one assertion or, in V2, an explicit deferred candidate; otherwise retain an honest partial result.")
    resolved: list[dict[str, Any]] = []
    by_id: dict[str, Any] = {}
    used_ids: set[str] = set()
    allowed = {
        "id", "spo", "proposition", "qualifiers", "evidence", "claim_origin", "evidence_mode",
        "evidence_strength", "evidence_sufficiency", "evidence_rationale", "inference",
    }
    if is_v2:
        allowed.update({"confidence", "relation_mapping"})
    for position, assertion in enumerate(assertions):
        path = "assertions[" + str(position) + "]"
        if not isinstance(assertion, dict):
            log.error("INVALID_ASSERTION", path, "Assertion must be an object.")
            continue
        validate_unknown_fields(assertion, allowed, path, log)
        current = copy.deepcopy(assertion)
        assertion_id = assertion.get("id")
        if not nonempty_string(assertion_id) or not ID_RE.fullmatch(assertion_id) or len(assertion_id) > 64:
            log.error("INVALID_ASSERTION_ID", path + ".id", "Assertion id must be lowercase kebab-case and at most 64 characters.")
        elif assertion_id in used_ids:
            log.error("DUPLICATE_ID", path + ".id", "Identifier is already used by an assertion or evidence binding.", id=assertion_id)
        else:
            used_ids.add(assertion_id)
            by_id[assertion_id] = current

        has_spo = "spo" in assertion
        has_proposition = "proposition" in assertion
        if has_spo == has_proposition:
            log.error("AMBIGUOUS_ASSERTION_FORM", path, "Supply exactly one of spo or proposition.")
        if has_proposition and not nonempty_string(assertion.get("proposition")):
            log.error("INVALID_PROPOSITION", path + ".proposition", "Proposition must be a nonempty faithful string.")
        spo = assertion.get("spo")
        if has_spo:
            if not isinstance(spo, dict):
                log.error("INVALID_SPO", path + ".spo", "spo must be an object.")
            else:
                validate_unknown_fields(spo, {"subject", "predicate", "object"}, path + ".spo", log)
                for role in ("subject", "object"):
                    if not nonempty_string(spo.get(role)):
                        log.error("INVALID_SPO", path + ".spo." + role, "Subject and object must be nonempty strings.")
                predicate = spo.get("predicate")
                if not isinstance(predicate, str) or predicate not in RELATIONS:
                    log.error("UNCONTROLLED_RELATION", path + ".spo.predicate", "Predicate is not in the controlled relation vocabulary.", allowed=sorted(RELATIONS))

        qualifiers = assertion.get("qualifiers")
        if not isinstance(qualifiers, dict):
            log.error("INVALID_QUALIFIERS", path + ".qualifiers", "qualifiers must be an object.")
        else:
            validate_unknown_fields(qualifiers, {"conditions", "scope", "negation"}, path + ".qualifiers", log)
            conditions = qualifiers.get("conditions")
            if not isinstance(conditions, list) or any(not nonempty_string(item) for item in conditions):
                log.error("INVALID_QUALIFIERS", path + ".qualifiers.conditions", "conditions must be a list of nonempty strings; use [] when none are explicit.")
            scope = qualifiers.get("scope")
            if scope is not None and not nonempty_string(scope):
                log.error("INVALID_QUALIFIERS", path + ".qualifiers.scope", "scope must be a nonempty string or null when not explicit.")
            if not actual_bool(qualifiers.get("negation")):
                log.error("INVALID_QUALIFIERS", path + ".qualifiers.negation", "negation must be explicitly true or false.")

        evidence = assertion.get("evidence")
        resolved_evidence: list[dict[str, Any]] = []
        if not isinstance(evidence, list) or not evidence:
            log.error("MISSING_EVIDENCE", path + ".evidence", "At least one exact evidence binding is required.")
        else:
            for evidence_position, binding in enumerate(evidence):
                evidence_path = path + ".evidence[" + str(evidence_position) + "]"
                if isinstance(binding, dict):
                    evidence_id = binding.get("id")
                    if not nonempty_string(evidence_id) or not ID_RE.fullmatch(evidence_id) or len(evidence_id) > 64:
                        log.error("INVALID_EVIDENCE_ID", evidence_path + ".id", "Evidence id must be lowercase kebab-case and at most 64 characters.")
                    elif evidence_id in used_ids:
                        log.error("DUPLICATE_ID", evidence_path + ".id", "Identifier is already used by an assertion or evidence binding.", id=evidence_id)
                    else:
                        used_ids.add(evidence_id)
                resolved_binding = index.resolve_binding(binding, evidence_path, log, require_grounding=is_v2)
                if isinstance(binding, dict) and "id" in binding:
                    resolved_binding = {"id": binding["id"], **resolved_binding}
                resolved_evidence.append(resolved_binding)
                quote = resolved_binding.get("quote", "")
                if len(quote) > 1500 or re.search(r"\n\s*\n", quote):
                    log.review("EVIDENCE_QUOTE_BROAD_REVIEW", evidence_path + ".quote", "Quote is long or spans paragraphs; confirm that it is the minimal sufficient evidence.")
        if is_v2:
            validate_evidence_grounding(assertion, evidence, resolved_evidence, path, log)
            validate_relation_mapping(assertion, resolved_evidence, path, log)
            validate_confidence(assertion, path, log)
        current["evidence"] = resolved_evidence

        origin = assertion.get("claim_origin")
        mode = assertion.get("evidence_mode")
        strength = assertion.get("evidence_strength")
        sufficiency = assertion.get("evidence_sufficiency")
        if not isinstance(origin, str) or origin not in CLAIM_ORIGINS:
            log.error("INVALID_CLAIM_ORIGIN", path + ".claim_origin", "Use author_assertion, author_inference, or reviewer_inference.")
        if not isinstance(mode, str) or mode not in EVIDENCE_MODES:
            log.error("INVALID_EVIDENCE_MODE", path + ".evidence_mode", "Use direct or indirect_inference.")
        if not isinstance(strength, str) or strength not in EVIDENCE_STRENGTHS:
            log.error("INVALID_EVIDENCE_STRENGTH", path + ".evidence_strength", "Use strong, moderate, weak, or insufficient.")
        if not isinstance(sufficiency, str) or sufficiency not in EVIDENCE_SUFFICIENCY:
            log.error("INVALID_EVIDENCE_SUFFICIENCY", path + ".evidence_sufficiency", "Use sufficient or insufficient.")
        if not nonempty_string(assertion.get("evidence_rationale")):
            log.error("MISSING_EVIDENCE_RATIONALE", path + ".evidence_rationale", "Explain why the quote supports the assertion and assigned strength.")
        expected_mode = "indirect_inference" if origin == "reviewer_inference" else "direct"
        if isinstance(origin, str) and origin in CLAIM_ORIGINS and isinstance(mode, str) and mode in EVIDENCE_MODES and mode != expected_mode:
            log.error("CLAIM_ORIGIN_MODE_MISMATCH", path, "Author claims require direct evidence mode; reviewer inference requires indirect_inference.")
        inference = assertion.get("inference")
        if origin == "reviewer_inference":
            if not isinstance(inference, dict) or not nonempty_string(inference.get("explanation")):
                log.error("MISSING_INFERENCE", path + ".inference", "Reviewer inference requires an explicit explanation.")
            else:
                validate_unknown_fields(inference, {"explanation", "basis_assertion_ids"}, path + ".inference", log)
                basis = inference.get("basis_assertion_ids", [])
                if not isinstance(basis, list) or any(not isinstance(item, str) for item in basis) or len(set(basis)) != len(basis):
                    log.error("INVALID_INFERENCE_BASIS", path + ".inference.basis_assertion_ids", "Basis assertion ids must be a list of unique strings.")
            log.review("REVIEWER_INFERENCE", path, "This is a reviewer inference, not a directly stated author claim; retain human review.")
        elif inference is not None:
            log.error("UNEXPECTED_INFERENCE", path + ".inference", "Only reviewer_inference assertions may contain an inference object.")
        if strength == "insufficient":
            log.error("INSUFFICIENT_EVIDENCE_STRENGTH", path + ".evidence_strength", "Insufficient-strength evidence cannot be exported as a supported assertion.")
        elif strength == "weak":
            log.review("WEAK_EVIDENCE", path + ".evidence_strength", "Weak evidence requires explicit human review.")
        if sufficiency == "insufficient":
            log.error("INSUFFICIENT_EVIDENCE", path + ".evidence_sufficiency", "Insufficient evidence cannot be exported as a supported assertion; keep it in a partial/uncertain result.")
        if is_v2 and obviously_compound(assertion):
            log.error(
                "NON_ATOMIC_ASSERTION",
                path + ".proposition",
                "This proposition explicitly coordinates independently assessable clauses or respective values; split it before supported export.",
                assertion_id=assertion_id,
            )
        for reason in compound_review_reasons(assertion):
            log.review("COMPOUND_OR_POLARITY_REVIEW", path, reason, assertion_id=assertion_id)
        resolved.append(current)

    # Resolve inference references after all ids have been seen.
    for position, assertion in enumerate(assertions):
        if not isinstance(assertion, dict) or assertion.get("claim_origin") != "reviewer_inference":
            continue
        inference = assertion.get("inference")
        if not isinstance(inference, dict):
            continue
        basis_ids = inference.get("basis_assertion_ids", [])
        if not isinstance(basis_ids, list) or any(not isinstance(item, str) for item in basis_ids):
            continue
        for basis_id in basis_ids:
            if basis_id not in by_id:
                log.error("UNKNOWN_INFERENCE_BASIS", "assertions[" + str(position) + "].inference.basis_assertion_ids", "Basis assertion id does not exist.", id=basis_id)
            elif basis_id == assertion.get("id"):
                log.error("SELF_INFERENCE_BASIS", "assertions[" + str(position) + "].inference.basis_assertion_ids", "An assertion cannot be its own inference basis.")
    return resolved, by_id


def validate_deferred_assertions(
    deferred: Any, occupied_ids: set[str], log: IssueLog
) -> list[dict[str, Any]]:
    """Retain unsupported candidates without promoting them into the evidence graph."""
    if deferred is None:
        return []
    if not isinstance(deferred, list):
        log.error("INVALID_DEFERRED_ASSERTIONS", "deferred_assertions", "deferred_assertions must be a list.")
        return []
    resolved = copy.deepcopy(deferred)
    seen_ids: set[str] = set()
    for position, item in enumerate(deferred):
        path = "deferred_assertions[" + str(position) + "]"
        if not isinstance(item, dict):
            log.error("INVALID_DEFERRED_ASSERTION", path, "A deferred candidate must be an object.")
            continue
        validate_unknown_fields(item, {"id", "candidate", "reason", "details"}, path, log)
        candidate_id = item.get("id")
        if not nonempty_string(candidate_id) or not ID_RE.fullmatch(candidate_id) or len(candidate_id) > 64:
            log.error("INVALID_DEFERRED_ID", path + ".id", "Deferred id must be lowercase kebab-case and at most 64 characters.")
        elif candidate_id in seen_ids or candidate_id in occupied_ids:
            log.error("DUPLICATE_ID", path + ".id", "Deferred id duplicates another package record.", id=candidate_id)
        else:
            seen_ids.add(candidate_id)
        if not nonempty_string(item.get("candidate")):
            log.error("INVALID_DEFERRED_ASSERTION", path + ".candidate", "State the unsupported candidate as text; it is not exported as a supported assertion.")
        reason = item.get("reason")
        if not isinstance(reason, str) or reason not in DEFERRED_REASONS:
            log.error("INVALID_DEFERRED_REASON", path + ".reason", "Use a controlled deferral reason.", allowed=sorted(DEFERRED_REASONS))
        if not nonempty_string(item.get("details")):
            log.error("INVALID_DEFERRED_ASSERTION", path + ".details", "Explain what is missing, where human review should resume, and any material limitation.")
    if deferred:
        log.review(
            "DEFERRED_ASSERTIONS",
            "deferred_assertions",
            "One or more candidates were retained as unsupported; completion_status is partial and these are not ScientificAssertion nodes.",
            count=len(deferred),
        )
    return resolved


def qualifier_key(qualifiers: Any, include_negation: bool) -> str:
    if not isinstance(qualifiers, dict):
        return canonical_json(qualifiers)
    conditions = qualifiers.get("conditions", [])
    if not isinstance(conditions, list):
        conditions = [str(conditions)]
    value: dict[str, Any] = {
        "conditions": sorted(norm(item) if isinstance(item, str) else str(item) for item in conditions),
        "scope": norm(qualifiers["scope"]) if isinstance(qualifiers.get("scope"), str) else None,
    }
    if include_negation:
        value["negation"] = qualifiers.get("negation")
    return canonical_json(value)


def assertion_key(assertion: dict[str, Any], include_negation: bool) -> str | None:
    qkey = qualifier_key(assertion.get("qualifiers"), include_negation)
    spo = assertion.get("spo")
    if isinstance(spo, dict) and isinstance(spo.get("predicate"), str) and spo.get("predicate") in RELATIONS:
        subject = norm(spo.get("subject", "")) if isinstance(spo.get("subject"), str) else ""
        obj = norm(spo.get("object", "")) if isinstance(spo.get("object"), str) else ""
        predicate = spo["predicate"]
        if RELATIONS[predicate]["symmetric"]:
            subject, obj = sorted((subject, obj))
        return canonical_json(["spo", subject, predicate, obj, qkey])
    if nonempty_string(assertion.get("proposition")):
        return canonical_json(["proposition", norm(assertion["proposition"]), qkey])
    return None


def validate_conflicts(conflicts: Any, by_id: dict[str, Any], log: IssueLog, occupied_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], set[frozenset[str]]]:
    if conflicts is None:
        conflicts = []
    if occupied_ids is None:
        occupied_ids = set(by_id)
    if not isinstance(conflicts, list):
        log.error("INVALID_CONFLICTS", "conflicts", "conflicts must be a list.")
        return [], set()
    resolved = copy.deepcopy(conflicts)
    declared_pairs: set[frozenset[str]] = set()
    seen_ids: set[str] = set()
    for position, conflict in enumerate(conflicts):
        path = "conflicts[" + str(position) + "]"
        if not isinstance(conflict, dict):
            log.error("INVALID_CONFLICT", path, "Conflict must be an object.")
            continue
        validate_unknown_fields(conflict, {"id", "assertion_ids", "description", "status", "resolution"}, path, log)
        conflict_id = conflict.get("id")
        if not nonempty_string(conflict_id) or not ID_RE.fullmatch(conflict_id) or len(conflict_id) > 64:
            log.error("INVALID_CONFLICT_ID", path + ".id", "Conflict id must be lowercase kebab-case and at most 64 characters.")
        elif conflict_id in seen_ids or conflict_id in occupied_ids:
            log.error("DUPLICATE_ID", path + ".id", "Conflict id duplicates another assertion, evidence, or conflict record.", id=conflict_id)
        else:
            seen_ids.add(conflict_id)
        ids = conflict.get("assertion_ids")
        if not isinstance(ids, list) or len(ids) < 2 or any(not isinstance(item, str) for item in ids) or len(set(ids)) != len(ids):
            log.error("INVALID_CONFLICT_MEMBERS", path + ".assertion_ids", "A conflict requires at least two distinct assertion ids.")
            ids = []
        for assertion_id in ids:
            if assertion_id not in by_id:
                log.error("UNKNOWN_CONFLICT_MEMBER", path + ".assertion_ids", "Conflict references an unknown assertion id.", id=assertion_id)
        if len(ids) >= 2:
            for left in range(len(ids)):
                for right in range(left + 1, len(ids)):
                    declared_pairs.add(frozenset((ids[left], ids[right])))
        if not nonempty_string(conflict.get("description")):
            log.error("INVALID_CONFLICT", path + ".description", "Conflict description is required.")
        status = conflict.get("status")
        if not isinstance(status, str) or status not in {"unresolved", "resolved"}:
            log.error("INVALID_CONFLICT_STATUS", path + ".status", "Use unresolved or resolved.")
        if status == "resolved" and not nonempty_string(conflict.get("resolution")):
            log.error("MISSING_CONFLICT_RESOLUTION", path + ".resolution", "A resolved conflict requires a resolution explanation.")
        if status == "unresolved":
            log.review("UNRESOLVED_CONFLICT", path, "Conflicting assertions remain unresolved; do not silently merge them.", conflict_id=conflict_id)
    return resolved, declared_pairs


def detect_duplicates_and_contradictions(
    assertions: list[dict[str, Any]], declared_pairs: set[frozenset[str]], log: IssueLog
) -> None:
    groups: dict[str, list[dict[str, Any]]] = {}
    for assertion in assertions:
        if not isinstance(assertion, dict) or not isinstance(assertion.get("id"), str):
            continue
        key = assertion_key(assertion, include_negation=False)
        if key is not None:
            groups.setdefault(key, []).append(assertion)
    for group in groups.values():
        for left in range(len(group)):
            for right in range(left + 1, len(group)):
                first = group[left]
                second = group[right]
                first_qualifiers = first.get("qualifiers", {})
                second_qualifiers = second.get("qualifiers", {})
                first_negation = first_qualifiers.get("negation") if isinstance(first_qualifiers, dict) else None
                second_negation = second_qualifiers.get("negation") if isinstance(second_qualifiers, dict) else None
                ids = [first["id"], second["id"]]
                pair = frozenset(ids)
                if first_negation == second_negation:
                    log.error(
                        "DUPLICATE_ASSERTION",
                        "assertions",
                        "Assertions have the same normalized proposition/SPO, qualifiers, scope, and polarity. Merge them and retain all evidence under one record.",
                        assertion_ids=ids,
                    )
                elif pair not in declared_pairs:
                    log.error(
                        "UNDECLARED_CONTRADICTION",
                        "assertions",
                        "Assertions have opposite polarity for the same normalized SPO/proposition and scope. Declare a conflict instead of silently choosing one.",
                        assertion_ids=ids,
                    )


def make_result_root(package: dict[str, Any], log: IssueLog) -> dict[str, Any]:
    result_fields = package.get("result_fields", {})
    if not isinstance(result_fields, dict):
        log.error("INVALID_RESULT_FIELDS", "result_fields", "result_fields must be an object containing the original output_contract fields.")
        result_fields = {}
    if "nanopublication" in result_fields:
        log.error("RESERVED_RESULT_FIELD", "result_fields.nanopublication", "nanopublication is reserved for generated output.")
    if "case_id" in result_fields and result_fields["case_id"] != package.get("case_id"):
        log.error("CASE_ID_MISMATCH", "result_fields.case_id", "result_fields.case_id must equal package case_id.")
    root = copy.deepcopy(result_fields)
    if nonempty_string(package.get("case_id")):
        root["case_id"] = package["case_id"]
    return root


def package_identifier(package: dict[str, Any]) -> str:
    return "urn:npe:package:" + sha256_text(canonical_json(package))


def record_identifier(package_id: str, kind: str, local_id: str) -> str:
    digest = sha256_text(package_id + "\0" + kind + "\0" + local_id)
    return "urn:npe:" + kind + ":" + digest


def compact_node(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: compact_node(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [compact_node(item) for item in value]
    return value


def build_jsonld(package: dict[str, Any], resolved: dict[str, Any], package_id: str) -> dict[str, Any]:
    context = {
        "@vocab": "https://example.org/nanopublication-evidence#",
        "npe": "https://example.org/nanopublication-evidence#",
        "prov": "http://www.w3.org/ns/prov#",
        "dct": "http://purl.org/dc/terms/",
        "schema": "https://schema.org/",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
    }
    source = resolved["source"]
    source_id = "urn:npe:source:" + resolved["source_index"]["file_sha256"]
    source_node: dict[str, Any] = {
        "@id": source_id,
        "@type": ["schema:CreativeWork", "npe:SourceText"],
        "npe:paperId": source.get("paper_id"),
        "dct:title": source.get("title"),
        "schema:author": source.get("authors"),
        "schema:datePublished": {"@value": str(source["year"]), "@type": "xsd:gYear"} if actual_int(source.get("year")) else None,
        "npe:version": source.get("version"),
        "npe:metadataGap": source.get("metadata_gaps", []),
        "npe:dataSourceName": source.get("data_source", {}).get("name"),
        "npe:dataSourceExtraction": source.get("data_source", {}).get("extraction"),
        "npe:fileSha256": resolved["source_index"]["file_sha256"],
        "npe:textSha256": resolved["source_index"]["text_sha256"],
    }
    identifiers = source.get("identifiers", {})
    if isinstance(identifiers, dict):
        source_node["schema:identifier"] = [
            {"@type": "schema:PropertyValue", "schema:propertyID": key, "schema:value": value}
            for key, value in sorted(identifiers.items())
        ] or None

    graph: list[dict[str, Any]] = []
    assertion_refs: list[dict[str, str]] = []
    evidence_nodes: list[dict[str, Any]] = []
    for assertion in resolved["assertions"]:
        local_id = assertion["id"]
        assertion_id = record_identifier(package_id, "assertion", local_id)
        assertion_refs.append({"@id": assertion_id})
        qualifiers = assertion.get("qualifiers", {})
        evidence_refs: list[dict[str, str]] = []
        for evidence in assertion.get("evidence", []):
            evidence_id = record_identifier(package_id, "evidence", evidence["id"])
            evidence_refs.append({"@id": evidence_id})
            locator = evidence.get("locator", {})
            evidence_nodes.append(compact_node({
                "@id": evidence_id,
                "@type": "npe:EvidenceBinding",
                "npe:localId": evidence["id"],
                "npe:exactQuote": evidence.get("quote"),
                "npe:quoteSha256": evidence.get("quote_sha256"),
                "npe:evidenceAnchor": [
                    {"npe:facet": facet, "npe:anchorText": evidence.get("anchors", {})[facet]}
                    for facet in sorted(evidence.get("anchors", {}))
                ] if isinstance(evidence.get("anchors"), dict) else None,
                "npe:minimalityRationale": evidence.get("minimality_rationale"),
                "npe:page": locator.get("page"),
                "npe:endPage": locator.get("end_page"),
                "npe:startLine": locator.get("start_line"),
                "npe:endLine": locator.get("end_line"),
                "npe:startChar": locator.get("start_char"),
                "npe:endChar": locator.get("end_char"),
                "npe:section": locator.get("section"),
                "prov:wasDerivedFrom": {"@id": source_id},
            }))
        spo = assertion.get("spo")
        inference = assertion.get("inference", {})
        confidence = assertion.get("confidence", {})
        relation_mapping = assertion.get("relation_mapping", {})
        node = compact_node({
            "@id": assertion_id,
            "@type": "npe:ScientificAssertion",
            "npe:localId": local_id,
            "npe:assertionForm": "spo" if isinstance(spo, dict) else "proposition",
            "npe:subject": spo.get("subject") if isinstance(spo, dict) else None,
            "npe:predicate": {"@id": record_identifier(package_id, "relation", spo["predicate"])} if isinstance(spo, dict) and spo.get("predicate") in RELATIONS else None,
            "npe:object": spo.get("object") if isinstance(spo, dict) else None,
            "npe:proposition": assertion.get("proposition"),
            "npe:condition": qualifiers.get("conditions", []),
            "npe:scope": qualifiers.get("scope"),
            "npe:isNegated": qualifiers.get("negation"),
            "npe:claimOrigin": assertion.get("claim_origin"),
            "npe:evidenceMode": assertion.get("evidence_mode"),
            "npe:evidenceStrength": assertion.get("evidence_strength"),
            "npe:evidenceSufficiency": assertion.get("evidence_sufficiency"),
            "npe:evidenceRationale": assertion.get("evidence_rationale"),
            "npe:confidenceLevel": confidence.get("level") if isinstance(confidence, dict) else None,
            "npe:confidenceBasis": confidence.get("basis") if isinstance(confidence, dict) else None,
            "npe:relationSourcePhrase": relation_mapping.get("source_phrase") if isinstance(relation_mapping, dict) else None,
            "npe:relationDirection": relation_mapping.get("direction") if isinstance(relation_mapping, dict) else None,
            "npe:relationMappingRationale": relation_mapping.get("rationale") if isinstance(relation_mapping, dict) else None,
            "npe:relationMappingEvidence": {
                "@id": record_identifier(package_id, "evidence", relation_mapping["evidence_id"])
            } if isinstance(relation_mapping, dict) and isinstance(relation_mapping.get("evidence_id"), str) else None,
            "npe:inferenceExplanation": inference.get("explanation") if isinstance(inference, dict) else None,
            "npe:inferenceBasis": [
                {"@id": record_identifier(package_id, "assertion", basis)}
                for basis in inference.get("basis_assertion_ids", [])
            ] if isinstance(inference, dict) else None,
            "prov:wasDerivedFrom": evidence_refs,
        })
        graph.append(node)

    metadata_evidence_nodes: list[dict[str, Any]] = []
    metadata_evidence_refs: list[dict[str, str]] = []
    metadata_evidence = source.get("metadata_evidence", {})
    if isinstance(metadata_evidence, dict):
        for field in METADATA_FIELDS:
            binding = metadata_evidence.get(field)
            if not isinstance(binding, dict):
                continue
            binding_id = record_identifier(package_id, "metadata-evidence", field)
            metadata_evidence_refs.append({"@id": binding_id})
            locator = binding.get("locator", {})
            metadata_evidence_nodes.append(compact_node({
                "@id": binding_id,
                "@type": "npe:MetadataEvidenceBinding",
                "npe:metadataField": field,
                "npe:exactQuote": binding.get("quote"),
                "npe:quoteSha256": binding.get("quote_sha256"),
                "npe:page": locator.get("page"),
                "npe:endPage": locator.get("end_page"),
                "npe:startLine": locator.get("start_line"),
                "npe:endLine": locator.get("end_line"),
                "npe:startChar": locator.get("start_char"),
                "npe:endChar": locator.get("end_char"),
                "npe:section": locator.get("section"),
                "prov:wasDerivedFrom": {"@id": source_id},
            }))
    source_node["npe:hasMetadataEvidence"] = metadata_evidence_refs or None

    relation_nodes: list[dict[str, Any]] = []
    used_predicates = sorted({
        assertion.get("spo", {}).get("predicate")
        for assertion in resolved["assertions"]
        if isinstance(assertion.get("spo"), dict)
        and assertion.get("spo", {}).get("predicate") in RELATIONS
    })
    for predicate in used_predicates:
        relation_nodes.append({
            "@id": record_identifier(package_id, "relation", predicate),
            "@type": "npe:ControlledRelation",
            "npe:localId": predicate,
            "npe:symmetric": RELATIONS[predicate]["symmetric"],
            "npe:meaning": RELATIONS[predicate]["meaning"],
            "npe:sourceCuePattern": RELATIONS[predicate]["cue"],
        })

    deferred_nodes: list[dict[str, Any]] = []
    deferred_refs: list[dict[str, str]] = []
    for deferred in resolved.get("deferred_assertions", []):
        deferred_id = record_identifier(package_id, "deferred", deferred["id"])
        deferred_refs.append({"@id": deferred_id})
        deferred_nodes.append({
            "@id": deferred_id,
            "@type": "npe:DeferredAssertion",
            "npe:localId": deferred["id"],
            "npe:candidate": deferred.get("candidate"),
            "npe:deferralReason": deferred.get("reason"),
            "npe:deferralDetails": deferred.get("details"),
        })

    conflict_nodes: list[dict[str, Any]] = []
    for conflict in resolved["conflicts"]:
        conflict_nodes.append(compact_node({
            "@id": record_identifier(package_id, "conflict", conflict["id"]),
            "@type": "npe:EvidenceConflict",
            "npe:localId": conflict["id"],
            "npe:description": conflict.get("description"),
            "npe:conflictStatus": conflict.get("status"),
            "npe:resolution": conflict.get("resolution"),
            "npe:concernsAssertion": [
                {"@id": record_identifier(package_id, "assertion", member)}
                for member in conflict.get("assertion_ids", [])
            ],
        }))
    package_node = compact_node({
        "@id": package_id,
        "@type": "npe:EvidencePackage",
        "npe:profile": resolved["profile"],
        "npe:validationStatus": resolved["status"],
        "npe:completionStatus": resolved["completion_status"],
        "npe:nanopublicationStatus": "not-a-trusty-nanopublication",
        "npe:hasTrustyUri": False,
        "npe:hasDigitalSignature": False,
        "npe:serializationNote": "JSON-LD evidence graph only; no TriG head/assertion/provenance/publicationInfo named graphs, trusty URI, signature, or publication act.",
        "npe:validationIssue": [issue["code"] + ": " + issue["message"] for issue in resolved["issues"]],
        "prov:used": {"@id": source_id},
        "npe:hasAssertion": assertion_refs,
        "npe:hasDeferredAssertion": deferred_refs,
    })
    return {
        "@context": context,
        "@graph": [
            package_node, source_node, *graph, *evidence_nodes, *metadata_evidence_nodes,
            *relation_nodes, *deferred_nodes, *conflict_nodes,
        ],
    }


def verify_jsonld_shape(document: dict[str, Any]) -> None:
    """Internal sanity checks, not a replacement for a full RDF/SHACL validator."""
    context = document.get("@context")
    if not isinstance(context, dict) or "@vocab" not in context:
        raise RuntimeError("Internal JSON-LD context is missing @vocab.")
    prefixes = set(context)
    graph = document.get("@graph")
    if not isinstance(graph, list) or not graph:
        raise RuntimeError("Internal JSON-LD graph is empty.")

    def walk(value: Any, path: str) -> None:
        if isinstance(value, list):
            for position, item in enumerate(value):
                walk(item, path + "[" + str(position) + "]")
            return
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            if key.startswith("@"):
                if key not in {"@id", "@type", "@value"}:
                    raise RuntimeError("Unexpected JSON-LD keyword at " + path + ": " + key)
            elif ":" in key:
                if key.split(":", 1)[0] not in prefixes:
                    raise RuntimeError("Undeclared JSON-LD prefix at " + path + ": " + key)
            elif "@vocab" not in context:
                raise RuntimeError("Unmapped JSON-LD key at " + path + ": " + key)
            if key == "@id":
                absolute = isinstance(item, str) and re.match(r"^(?:urn:|https?://|_:[A-Za-z])", item)
                curie = isinstance(item, str) and ":" in item and item.split(":", 1)[0] in prefixes
                if not absolute and not curie:
                    raise RuntimeError("Invalid absolute or prefixed JSON-LD @id at " + path + ".")
            else:
                walk(item, path + "." + key)

    for position, node in enumerate(graph):
        if not isinstance(node, dict) or "@id" not in node or "@type" not in node:
            raise RuntimeError("Every top-level JSON-LD node requires @id and @type.")
        walk(node, "@graph[" + str(position) + "]")
    json.loads(json.dumps(document, ensure_ascii=False, sort_keys=True, allow_nan=False))


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temporary_name = handle.name
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
        os.replace(temporary_name, path)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def process(package: dict[str, Any], source_path: Path) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
    log = IssueLog()
    version = package.get("package_version")
    is_v2 = version == "2.0"
    allowed_root = {"package_version", "case_id", "result_fields", "source", "assertions", "conflicts", "uncertainties", "change_records"}
    if is_v2:
        allowed_root.add("deferred_assertions")
    validate_unknown_fields(package, allowed_root, "$", log)
    if not isinstance(version, str) or version not in {"1.0", "2.0"}:
        log.error("INVALID_PACKAGE_VERSION", "package_version", "package_version must be exactly '1.0' (legacy) or '2.0' (anchored evidence and partial-export workflow).")
    if not nonempty_string(package.get("case_id")):
        log.error("INVALID_CASE_ID", "case_id", "case_id must be a nonempty string copied from the actual case.")
    root = make_result_root(package, log)
    index = SourceIndex(source_path)
    resolved_source = validate_source(package.get("source"), index, log, is_v2=is_v2)
    raw_deferred = package.get("deferred_assertions", []) if is_v2 else []
    allow_empty = is_v2 and isinstance(raw_deferred, list) and bool(raw_deferred)
    resolved_assertions, by_id = validate_assertions(package.get("assertions"), index, log, is_v2=is_v2, allow_empty=allow_empty)
    occupied_ids = set(by_id)
    for assertion in resolved_assertions:
        for evidence in assertion.get("evidence", []):
            if isinstance(evidence, dict) and isinstance(evidence.get("id"), str):
                occupied_ids.add(evidence["id"])
    resolved_conflicts, declared_pairs = validate_conflicts(package.get("conflicts"), by_id, log, occupied_ids)
    for conflict in resolved_conflicts:
        if isinstance(conflict, dict) and isinstance(conflict.get("id"), str):
            occupied_ids.add(conflict["id"])
    resolved_deferred = validate_deferred_assertions(raw_deferred, occupied_ids, log) if is_v2 else []
    detect_duplicates_and_contradictions(package.get("assertions", []) if isinstance(package.get("assertions"), list) else [], declared_pairs, log)

    uncertainties = package.get("uncertainties", [])
    if not isinstance(uncertainties, list) or any(not nonempty_string(item) for item in uncertainties):
        log.error("INVALID_UNCERTAINTIES", "uncertainties", "uncertainties must be a list of nonempty strings.")
        uncertainties = []
    changes = package.get("change_records", [])
    if not isinstance(changes, list):
        log.error("INVALID_CHANGE_RECORDS", "change_records", "change_records must be a list.")
        changes = []
    else:
        for position, change in enumerate(changes):
            if not isinstance(change, dict) or not actual_int(change.get("sequence")) or not nonempty_string(change.get("action")) or not nonempty_string(change.get("details")):
                log.error("INVALID_CHANGE_RECORD", "change_records[" + str(position) + "]", "Each change requires integer sequence and nonempty action/details strings.")

    profile = PROFILE if is_v2 else PROFILE_V1
    status = "invalid" if log.has_errors else ("needs_review" if log.has_reviews else "valid")
    package_id = package_identifier(package)
    generated: dict[str, Any] = {
        "profile": profile,
        "status": status,
        "completion_status": "partial" if resolved_deferred else "complete",
        "package_id": package_id,
        "source_index": index.summary(),
        "source": resolved_source,
        "assertions": resolved_assertions,
        "deferred_assertions": resolved_deferred,
        "conflicts": resolved_conflicts,
        "unresolved_conflicts": [item for item in resolved_conflicts if isinstance(item, dict) and item.get("status") == "unresolved"],
        "uncertainties": copy.deepcopy(uncertainties),
        "change_records": copy.deepcopy(changes),
        "issues": log.sorted(),
        "validation_scope": "Mechanical schema, identifier syntax, exact-quote, locator, literal facet-anchor, relation-cue/direction, confidence-consistency, duplicate, contradiction, and JSON-LD checks. Scientific truth, semantic entailment, true evidence minimality/sufficiency, atomicity beyond conservative stop rules, and intended relation direction still require source review.",
        "nanopublication_compliance": {
            "is_trusty_nanopublication": False,
            "has_trusty_uri": False,
            "has_digital_signature": False,
            "has_trig_named_graphs": False,
            "note": "The editable JSON and JSON-LD form an evidence package. They do not establish Nanopublication head/assertion/provenance/publicationInfo named graphs, a trusty URI, a signature, or publication.",
        },
    }
    root["nanopublication"] = generated
    if log.has_errors:
        return root, None, False
    jsonld = build_jsonld(package, generated, package_id)
    verify_jsonld_shape(jsonld)
    return root, jsonld, True


def invalid_result(package: dict[str, Any] | None, code: str, message: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    case_id = None
    if isinstance(package, dict):
        fields = package.get("result_fields")
        if isinstance(fields, dict):
            root = copy.deepcopy(fields)
        if nonempty_string(package.get("case_id")):
            case_id = package["case_id"]
            root["case_id"] = case_id
    root.pop("nanopublication", None)
    root["nanopublication"] = {
        "profile": PROFILE if isinstance(package, dict) and package.get("package_version") == "2.0" else PROFILE_V1,
        "status": "invalid",
        "completion_status": "unknown",
        "issues": [{"severity": "error", "code": code, "path": "$", "message": message}],
        "source": {},
        "assertions": [],
        "deferred_assertions": [],
        "conflicts": [],
        "unresolved_conflicts": [],
        "uncertainties": [],
        "change_records": [],
        "nanopublication_compliance": {
            "is_trusty_nanopublication": False,
            "has_trusty_uri": False,
            "has_digital_signature": False,
            "has_trig_named_graphs": False,
        },
    }
    return root


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate source-bound scientific assertions and export deterministic JSON plus JSON-LD.")
    parser.add_argument("--source-text", required=True, type=Path, help="UTF-8 plain/Markdown source text; form feeds delimit pages.")
    parser.add_argument("--assertion-package", required=True, type=Path, help="UTF-8 assertion package JSON.")
    parser.add_argument("--output", required=True, type=Path, help="Editable result JSON path.")
    parser.add_argument("--jsonld-output", type=Path, help="JSON-LD path; default is --output with a .jsonld suffix.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    jsonld_path = args.jsonld_output if args.jsonld_output else args.output.with_suffix(".jsonld")
    try:
        resolved_paths = [path.resolve() for path in (args.source_text, args.assertion_package, args.output, jsonld_path)]
        if args.output.resolve() in resolved_paths[:2] or jsonld_path.resolve() in resolved_paths[:2] or args.output.resolve() == jsonld_path.resolve():
            raise InputError("Output paths must be distinct from each other and from both input paths.")

        package: dict[str, Any] | None = None
        try:
            with args.assertion_package.open("r", encoding="utf-8-sig") as handle:
                loaded = json.load(handle, parse_constant=reject_json_constant, parse_float=parse_json_float)
            if not isinstance(loaded, dict):
                raise InputError("Assertion package root must be a JSON object.")
            package = loaded
        except json.JSONDecodeError as error:
            atomic_write_json(args.output, invalid_result(None, "INVALID_PACKAGE_JSON", str(error)))
            if jsonld_path.exists() and jsonld_path.is_file():
                jsonld_path.unlink()
            print("invalid: INVALID_PACKAGE_JSON", file=sys.stderr)
            return 2
        except InputError as error:
            atomic_write_json(args.output, invalid_result(None, "INVALID_PACKAGE", str(error)))
            if jsonld_path.exists() and jsonld_path.is_file():
                jsonld_path.unlink()
            print("invalid: " + str(error), file=sys.stderr)
            return 2

        result, jsonld, exportable = process(package, args.source_text)
        atomic_write_json(args.output, result)
        if exportable and jsonld is not None:
            atomic_write_json(jsonld_path, jsonld)
        elif jsonld_path.exists() and jsonld_path.is_file():
            jsonld_path.unlink()
        status = result["nanopublication"]["status"]
        print(json.dumps({"status": status, "output": str(args.output), "jsonld_output": str(jsonld_path) if exportable else None}, ensure_ascii=False, sort_keys=True))
        return 0 if exportable else 2
    except InputError as error:
        print("input error: " + str(error), file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as error:
        print("I/O or decoding error: " + str(error), file=sys.stderr)
        return 3
    except Exception as error:  # Honest nonzero failure rather than a misleading export.
        print("internal error: " + type(error).__name__ + ": " + str(error), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
