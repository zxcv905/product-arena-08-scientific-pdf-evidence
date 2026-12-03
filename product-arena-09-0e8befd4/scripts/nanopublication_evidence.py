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


PROFILE = "nanopublication-evidence/1.0"
ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
METADATA_FIELDS = ("title", "authors", "year", "version", "identifiers")
CLAIM_ORIGINS = {"author_assertion", "author_inference", "reviewer_inference"}
EVIDENCE_MODES = {"direct", "indirect_inference"}
EVIDENCE_STRENGTHS = {"strong", "moderate", "weak", "insufficient"}
EVIDENCE_SUFFICIENCY = {"sufficient", "insufficient"}

# Direction is preserved for every asymmetric relation. Symmetric relations are
# normalized only for duplicate/contradiction detection, not rewritten in output.
RELATIONS = {
    "activates": {"symmetric": False},
    "associated_with": {"symmetric": True},
    "binds": {"symmetric": False},
    "causes": {"symmetric": False},
    "compared_with": {"symmetric": False},
    "correlates_with": {"symmetric": True},
    "decreases": {"symmetric": False},
    "derives_from": {"symmetric": False},
    "different_from": {"symmetric": True},
    "downregulates": {"symmetric": False},
    "expresses": {"symmetric": False},
    "has_part": {"symmetric": False},
    "has_property": {"symmetric": False},
    "has_value": {"symmetric": False},
    "increases": {"symmetric": False},
    "inhibits": {"symmetric": False},
    "located_in": {"symmetric": False},
    "measures": {"symmetric": False},
    "part_of": {"symmetric": False},
    "predicts": {"symmetric": False},
    "prevents": {"symmetric": False},
    "produces": {"symmetric": False},
    "regulates": {"symmetric": False},
    "same_as": {"symmetric": True},
    "treats": {"symmetric": False},
    "upregulates": {"symmetric": False},
    "uses": {"symmetric": False},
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

    def resolve_binding(self, binding: Any, path: str, log: IssueLog) -> dict[str, Any]:
        if not isinstance(binding, dict):
            log.error("INVALID_EVIDENCE_BINDING", path, "Evidence binding must be an object.")
            return {"quote": "", "locator": {}}
        unknown = sorted(set(binding) - {"id", "quote", "locator"})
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


def validate_source(source: Any, index: SourceIndex, log: IssueLog) -> dict[str, Any]:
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


def validate_assertions(assertions: Any, index: SourceIndex, log: IssueLog) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not isinstance(assertions, list):
        log.error("INVALID_ASSERTIONS", "assertions", "assertions must be a list.")
        return [], {}
    if not assertions:
        log.error("NO_ASSERTIONS", "assertions", "A valid export requires at least one assertion; use an honest partial result instead.")
    resolved: list[dict[str, Any]] = []
    by_id: dict[str, Any] = {}
    used_ids: set[str] = set()
    allowed = {
        "id", "spo", "proposition", "qualifiers", "evidence", "claim_origin", "evidence_mode",
        "evidence_strength", "evidence_sufficiency", "evidence_rationale", "inference",
    }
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
                resolved_binding = index.resolve_binding(binding, evidence_path, log)
                if isinstance(binding, dict) and "id" in binding:
                    resolved_binding = {"id": binding["id"], **resolved_binding}
                resolved_evidence.append(resolved_binding)
                quote = resolved_binding.get("quote", "")
                if len(quote) > 1500 or re.search(r"\n\s*\n", quote):
                    log.review("EVIDENCE_QUOTE_BROAD_REVIEW", evidence_path + ".quote", "Quote is long or spans paragraphs; confirm that it is the minimal sufficient evidence.")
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


def output_contract_fields(case: dict[str, Any]) -> list[str]:
    """Read common field-list, field-map, and JSON-schema contract shapes."""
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
    items = list(contract) if isinstance(contract, (list, dict)) else None
    if items is None:
        raise InputError("case output_contract must be a field list, field map, or JSON schema with properties")
    fields: list[str] = []
    for item in items:
        if isinstance(item, dict):
            field = next((item.get(name) for name in ("name", "key", "field") if item.get(name)), None)
        else:
            field = item
        if not nonempty_string(field):
            raise InputError("every output_contract field needs a nonempty string name")
        if field in fields:
            raise InputError("duplicate output_contract field: " + field)
        fields.append(field)
    if not fields:
        raise InputError("case output_contract contains no fields")
    return fields


def validate_case_contract(
    package: dict[str, Any], case: dict[str, Any], case_sha256: str, log: IssueLog
) -> dict[str, Any]:
    """Close the actual case contract to result_fields without changing its values."""
    actual_case_id = case.get("case_id")
    if not nonempty_string(actual_case_id):
        log.error("INVALID_CASE_INPUT_ID", "case_id", "The actual case JSON requires a nonempty string case_id.")
    elif package.get("case_id") != actual_case_id:
        log.error(
            "CASE_INPUT_MISMATCH",
            "case_id",
            "Package case_id must equal the actual case JSON case_id.",
            actual_case_id=actual_case_id,
        )
    try:
        fields = output_contract_fields(case)
    except InputError as error:
        log.error("INVALID_CASE_CONTRACT", "output_contract", str(error))
        return {
            "checked": False,
            "case_json_sha256": case_sha256,
            "case_id": actual_case_id if isinstance(actual_case_id, str) else None,
            "required_fields": [],
            "preserved_fields": [],
            "missing_fields": [],
        }
    result_fields = package.get("result_fields")
    if not isinstance(result_fields, dict):
        result_fields = {}
    missing = [field for field in fields if field not in result_fields]
    for field in missing:
        log.error(
            "LOST_RESULT_FIELD",
            "result_fields." + field,
            "Original output_contract field is missing from result_fields; retain its contract-compliant value, including an honest partial value.",
            field=field,
        )
    return {
        "checked": True,
        "case_json_sha256": case_sha256,
        "case_id": actual_case_id if isinstance(actual_case_id, str) else None,
        "required_fields": fields,
        "preserved_fields": [field for field in fields if field in result_fields],
        "missing_fields": missing,
    }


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
        node = compact_node({
            "@id": assertion_id,
            "@type": "npe:ScientificAssertion",
            "npe:localId": local_id,
            "npe:assertionForm": "spo" if isinstance(spo, dict) else "proposition",
            "npe:subject": spo.get("subject") if isinstance(spo, dict) else None,
            "npe:predicate": {"@id": "npe:" + spo["predicate"]} if isinstance(spo, dict) and spo.get("predicate") in RELATIONS else None,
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
            "npe:inferenceExplanation": inference.get("explanation") if isinstance(inference, dict) else None,
            "npe:inferenceBasis": [
                {"@id": record_identifier(package_id, "assertion", basis)}
                for basis in inference.get("basis_assertion_ids", [])
            ] if isinstance(inference, dict) else None,
            "prov:wasDerivedFrom": evidence_refs,
        })
        graph.append(node)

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
        "npe:profile": PROFILE,
        "npe:validationStatus": resolved["status"],
        "npe:nanopublicationStatus": "not-a-trusty-nanopublication",
        "npe:hasTrustyUri": False,
        "npe:hasDigitalSignature": False,
        "npe:serializationNote": "JSON-LD evidence graph only; no TriG head/assertion/provenance/publicationInfo named graphs, trusty URI, signature, or publication act.",
        "npe:validationIssue": [issue["code"] + ": " + issue["message"] for issue in resolved["issues"]],
        "prov:used": {"@id": source_id},
        "npe:hasAssertion": assertion_refs,
    })
    return {"@context": context, "@graph": [package_node, source_node, *graph, *evidence_nodes, *conflict_nodes]}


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


def process(
    package: dict[str, Any],
    source_path: Path,
    case: dict[str, Any] | None = None,
    case_sha256: str = "",
) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
    log = IssueLog()
    validate_unknown_fields(
        package,
        {"package_version", "case_id", "result_fields", "source", "assertions", "conflicts", "uncertainties", "change_records"},
        "$",
        log,
    )
    if package.get("package_version") != "1.0":
        log.error("INVALID_PACKAGE_VERSION", "package_version", "package_version must be exactly '1.0'.")
    if not nonempty_string(package.get("case_id")):
        log.error("INVALID_CASE_ID", "case_id", "case_id must be a nonempty string copied from the actual case.")
    root = make_result_root(package, log)
    index = SourceIndex(source_path)
    resolved_source = validate_source(package.get("source"), index, log)
    resolved_assertions, by_id = validate_assertions(package.get("assertions"), index, log)
    occupied_ids = set(by_id)
    for assertion in resolved_assertions:
        for evidence in assertion.get("evidence", []):
            if isinstance(evidence, dict) and isinstance(evidence.get("id"), str):
                occupied_ids.add(evidence["id"])
    resolved_conflicts, declared_pairs = validate_conflicts(package.get("conflicts"), by_id, log, occupied_ids)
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

    package_id = package_identifier(package)
    result_contract = validate_case_contract(package, case, case_sha256, log) if case is not None else None
    status = "invalid" if log.has_errors else ("needs_review" if log.has_reviews else "valid")
    generated: dict[str, Any] = {
        "profile": PROFILE,
        "status": status,
        "package_id": package_id,
        "source_index": index.summary(),
        "source": resolved_source,
        "assertions": resolved_assertions,
        "conflicts": resolved_conflicts,
        "unresolved_conflicts": [item for item in resolved_conflicts if isinstance(item, dict) and item.get("status") == "unresolved"],
        "uncertainties": copy.deepcopy(uncertainties),
        "change_records": copy.deepcopy(changes),
        "issues": log.sorted(),
        "validation_scope": "Mechanical schema, identifier, exact-quote, locator, metadata, duplicate, contradiction, direction-normalization, and JSON-LD checks only. Scientific truth, semantic evidence sufficiency, minimality, atomicity, and relation direction still require source review.",
        "nanopublication_compliance": {
            "is_trusty_nanopublication": False,
            "has_trusty_uri": False,
            "has_digital_signature": False,
            "has_trig_named_graphs": False,
            "note": "The editable JSON and JSON-LD form an evidence package. They do not establish Nanopublication head/assertion/provenance/publicationInfo named graphs, a trusty URI, a signature, or publication.",
        },
    }
    if result_contract is not None:
        generated["result_contract"] = result_contract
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
        "profile": PROFILE,
        "status": "invalid",
        "issues": [{"severity": "error", "code": code, "path": "$", "message": message}],
        "source": {},
        "assertions": [],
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
    parser.add_argument("--case-json", type=Path, help="Actual case JSON; checks case_id and every original output_contract field against result_fields.")
    parser.add_argument("--output", required=True, type=Path, help="Editable result JSON path.")
    parser.add_argument("--jsonld-output", type=Path, help="JSON-LD path; default is --output with a .jsonld suffix.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    jsonld_path = args.jsonld_output if args.jsonld_output else args.output.with_suffix(".jsonld")
    try:
        input_paths = [args.source_text, args.assertion_package]
        if args.case_json is not None:
            input_paths.append(args.case_json)
        resolved_inputs = [path.resolve() for path in input_paths]
        if args.output.resolve() in resolved_inputs or jsonld_path.resolve() in resolved_inputs or args.output.resolve() == jsonld_path.resolve():
            raise InputError("Output paths must be distinct from each other and from every input path.")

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

        case: dict[str, Any] | None = None
        case_sha256 = ""
        if args.case_json is not None:
            try:
                case_raw = args.case_json.read_bytes()
                case_loaded = json.loads(
                    case_raw.decode("utf-8-sig"),
                    parse_constant=reject_json_constant,
                    parse_float=parse_json_float,
                )
                if not isinstance(case_loaded, dict):
                    raise InputError("Case JSON root must be an object.")
                case = case_loaded
                case_sha256 = sha256_bytes(case_raw)
            except json.JSONDecodeError as error:
                atomic_write_json(args.output, invalid_result(package, "INVALID_CASE_JSON", str(error)))
                if jsonld_path.exists() and jsonld_path.is_file():
                    jsonld_path.unlink()
                print("invalid: INVALID_CASE_JSON", file=sys.stderr)
                return 2
            except InputError as error:
                atomic_write_json(args.output, invalid_result(package, "INVALID_CASE", str(error)))
                if jsonld_path.exists() and jsonld_path.is_file():
                    jsonld_path.unlink()
                print("invalid: " + str(error), file=sys.stderr)
                return 2

        result, jsonld, exportable = process(package, args.source_text, case, case_sha256)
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
