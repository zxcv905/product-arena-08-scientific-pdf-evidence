#!/usr/bin/env python3
"""Evidence-map citation scanner and structural validator (standard library only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath

VERSION = "1.0.0"
SECTIONS = ("background", "related_work", "research_gap", "contributions")
LABELS = ("source_reported", "author_inference", "own_work")
SUPPORT_STATUSES = ("supported", "unsupported", "needs_review")
ROLES = (
    "context",
    "constraint",
    "finding",
    "comparison",
    "limitation",
    "gap",
    "contribution",
    "other",
)
EVIDENCE_KINDS = ("literature", "method", "figure", "result")
MAP_STATUSES = ("partial", "ready", "blocked")
SECTION_STATUSES = ("missing", "partial", "complete")


class CliError(Exception):
    pass


class DuplicateJsonKey(ValueError):
    pass


def absolute_path(value: str, label: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise CliError(f"{label} must be an absolute path: {value}")
    return path.resolve()


def read_text(path: Path, label: str) -> str:
    if not path.is_file():
        raise CliError(f"{label} is not a file: {path}")
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeError) as exc:
        raise CliError(f"cannot read {label} {path}: {exc}") from exc


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKey(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def read_json(path: Path, label: str):
    text = read_text(path, label)
    try:
        return json.loads(text, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, DuplicateJsonKey) as exc:
        raise CliError(f"cannot parse {label} {path}: {exc}") from exc


def write_json(path: Path, value) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise CliError(f"cannot write output {path}: {exc}") from exc


def require_distinct_output(output: Path, inputs) -> None:
    resolved = output.resolve()
    for label, path in inputs:
        if resolved == path.resolve():
            raise CliError(f"output must not overwrite {label}: {path}")


def top_level_spans(text: str, delimiter: str):
    """Split at delimiters outside braces and double quotes; retain no delimiter."""
    parts = []
    start = 0
    braces = 0
    quoted = False
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"' and braces == 0:
            quoted = not quoted
            continue
        if char == "{" and not quoted:
            braces += 1
            continue
        if char == "}" and not quoted:
            braces = max(0, braces - 1)
            continue
        if char == delimiter and braces == 0 and not quoted:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def top_level_position(text: str, delimiter: str) -> int:
    spans = top_level_spans(text, delimiter)
    if len(spans) == 1:
        return -1
    return len(spans[0])


def enclosed_value(value: str) -> str:
    value = value.strip()
    if len(value) < 2:
        return value
    if value[0] == "{":
        depth = 0
        escaped = False
        for index, char in enumerate(value):
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    if index == len(value) - 1:
                        return value[1:-1].strip()
                    return value
    if value[0] == '"':
        escaped = False
        for index in range(1, len(value)):
            char = value[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                if index == len(value) - 1:
                    return value[1:-1].strip()
                return value
    return value


class BibParser:
    """Conservative BibTeX entry parser; it does not emulate TeX expansion."""

    MONTHS = {
        "jan": "January",
        "feb": "February",
        "mar": "March",
        "apr": "April",
        "may": "May",
        "jun": "June",
        "jul": "July",
        "aug": "August",
        "sep": "September",
        "oct": "October",
        "nov": "November",
        "dec": "December",
    }

    def __init__(self, text: str):
        self.text = text
        self.length = len(text)
        self.pos = 0
        self.raw_entries = []
        self.raw_strings = {}
        self.errors = []
        self.warnings = []
        self.entries = {}

    def line(self, position=None) -> int:
        position = self.pos if position is None else position
        return self.text.count("\n", 0, position) + 1

    def skip_space(self):
        while self.pos < self.length:
            if self.text[self.pos].isspace():
                self.pos += 1
            elif self.text[self.pos] == "%":
                end = self.text.find("\n", self.pos)
                self.pos = self.length if end < 0 else end + 1
            else:
                return

    def balanced(self):
        opener = self.text[self.pos]
        closer = "}" if opener == "{" else ")"
        start_line = self.line()
        start = self.pos + 1
        index = start
        brace_depth = 0 if opener == "(" else 1
        quoted = False
        escaped = False
        while index < self.length:
            char = self.text[index]
            if escaped:
                escaped = False
                index += 1
                continue
            if char == "\\":
                escaped = True
                index += 1
                continue
            if opener == "{":
                if char == "{":
                    brace_depth += 1
                elif char == "}":
                    brace_depth -= 1
                    if brace_depth == 0:
                        return self.text[start:index], index + 1
            else:
                if char == '"' and brace_depth == 0:
                    quoted = not quoted
                elif char == "{" and not quoted:
                    brace_depth += 1
                elif char == "}" and not quoted and brace_depth:
                    brace_depth -= 1
                elif char == closer and not quoted and brace_depth == 0:
                    return self.text[start:index], index + 1
            index += 1
        self.errors.append(f"line {start_line}: unterminated @{opener} block")
        return None, self.length

    def parse(self):
        ignored_warning = False
        while self.pos < self.length:
            self.skip_space()
            if self.pos >= self.length:
                break
            if self.text[self.pos] != "@":
                end = self.text.find("@", self.pos + 1)
                end = self.length if end < 0 else end
                if self.text[self.pos:end].strip() and not ignored_warning:
                    self.warnings.append(
                        f"line {self.line()}: ignored text outside BibTeX entries"
                    )
                    ignored_warning = True
                self.pos = end
                continue
            entry_start = self.pos
            self.pos += 1
            match = re.match(r"[A-Za-z]+", self.text[self.pos:])
            if not match:
                self.errors.append(f"line {self.line()}: invalid @ entry")
                self.pos += 1
                continue
            entry_type = match.group(0).lower()
            self.pos += len(match.group(0))
            self.skip_space()
            if self.pos >= self.length or self.text[self.pos] not in "{(":
                self.errors.append(
                    f"line {self.line(entry_start)}: @{entry_type} lacks {{ or ( body"
                )
                continue
            body, self.pos = self.balanced()
            if body is None:
                break
            if entry_type in ("comment", "preamble"):
                continue
            if entry_type == "string":
                equal = top_level_position(body, "=")
                if equal < 0:
                    self.errors.append(
                        f"line {self.line(entry_start)}: malformed @string"
                    )
                    continue
                name = body[:equal].strip().lower()
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
                    self.errors.append(
                        f"line {self.line(entry_start)}: invalid @string name"
                    )
                    continue
                self.raw_strings[name] = body[equal + 1 :].strip()
                continue
            comma = top_level_position(body, ",")
            if comma < 0:
                key = body.strip()
                raw_fields = ""
            else:
                key = body[:comma].strip()
                raw_fields = body[comma + 1 :]
            if not key or re.search(r"\s", key):
                self.errors.append(
                    f"line {self.line(entry_start)}: empty or whitespace-containing citation key"
                )
                continue
            if any(item["key"] == key for item in self.raw_entries):
                self.errors.append(
                    f"line {self.line(entry_start)}: duplicate citation key {key}"
                )
                continue
            self.raw_entries.append(
                {
                    "key": key,
                    "type": entry_type,
                    "raw_fields": raw_fields,
                    "line": self.line(entry_start),
                }
            )
        self.finish()
        return self

    def resolve_value(self, raw, string_stack=None, line=0):
        string_stack = set() if string_stack is None else string_stack
        pieces = []
        for piece in top_level_spans(raw, "#"):
            token = piece.strip()
            if not token:
                continue
            enclosed = enclosed_value(token)
            if enclosed != token or token[0:1] in ("{", '"'):
                pieces.append(enclosed)
            elif re.fullmatch(r"[0-9]+", token):
                pieces.append(token)
            elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", token):
                name = token.lower()
                if name in self.MONTHS:
                    pieces.append(self.MONTHS[name])
                elif name in self.raw_strings:
                    if name in string_stack:
                        self.warnings.append(f"line {line}: cyclic @string {name}")
                        pieces.append(token)
                    else:
                        nested = set(string_stack)
                        nested.add(name)
                        pieces.append(
                            self.resolve_value(
                                self.raw_strings[name], nested, line=line
                            )
                        )
                else:
                    self.warnings.append(
                        f"line {line}: unresolved BibTeX string macro {token}"
                    )
                    pieces.append(token)
            else:
                pieces.append(token)
        return re.sub(r"\s+", " ", "".join(pieces)).strip()

    def finish(self):
        for entry in self.raw_entries:
            fields = {}
            for field_text in top_level_spans(entry["raw_fields"], ","):
                if not field_text.strip():
                    continue
                equal = top_level_position(field_text, "=")
                if equal < 0:
                    self.warnings.append(
                        f"line {entry['line']}: {entry['key']} has an ignored malformed field"
                    )
                    continue
                name = field_text[:equal].strip().lower()
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
                    self.warnings.append(
                        f"line {entry['line']}: {entry['key']} has an invalid field name"
                    )
                    continue
                if name in fields:
                    self.warnings.append(
                        f"line {entry['line']}: {entry['key']} repeats field {name}; last value kept"
                    )
                fields[name] = self.resolve_value(
                    field_text[equal + 1 :], line=entry["line"]
                )
            source = next(
                (
                    fields[name]
                    for name in ("journal", "booktitle", "school", "publisher")
                    if fields.get(name)
                ),
                "",
            )
            self.entries[entry["key"]] = {
                "entry_type": entry["type"],
                "line": entry["line"],
                "author": fields.get("author", ""),
                "year": fields.get("year", ""),
                "title": fields.get("title", ""),
                "source": source,
                "doi": fields.get("doi", ""),
                "fields": fields,
            }


def blank_preserve_newlines(text: str) -> str:
    return "".join(char if char in "\r\n" else " " for char in text)


def mask_draft(text: str, is_latex: bool) -> str:
    chars = list(text)
    if is_latex:
        start = None
        for index, char in enumerate(text):
            if start is not None:
                if char in "\r\n":
                    start = None
                elif char != "\r":
                    chars[index] = " "
                continue
            if char == "%":
                backslashes = 0
                cursor = index - 1
                while cursor >= 0 and text[cursor] == "\\":
                    backslashes += 1
                    cursor -= 1
                if backslashes % 2 == 0:
                    start = index
                    chars[index] = " "
        return "".join(chars)

    lines = text.splitlines(keepends=True)
    fence = None
    offset = 0
    for line in lines:
        match = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = (marker[0], len(marker))
            elif marker[0] == fence[0] and len(marker) >= fence[1]:
                fence = None
            masked = blank_preserve_newlines(line)
            chars[offset : offset + len(line)] = list(masked)
        elif fence is not None:
            masked = blank_preserve_newlines(line)
            chars[offset : offset + len(line)] = list(masked)
        offset += len(line)
    masked_text = "".join(chars)
    for pattern in (r"(?s)<!--.*?-->", r"(?s)(`+).*?\1"):
        for match in re.finditer(pattern, masked_text):
            start, end = match.span()
            replacement = blank_preserve_newlines(masked_text[start:end])
            chars[start:end] = list(replacement)
        masked_text = "".join(chars)
    return "".join(chars)


PANDOC_CITATION = re.compile(
    r"(?<![\w.])@([\w](?:[\w:.#$%&+?<>~/\-]*[\w])?)", re.UNICODE
)
LATEX_CITATION = re.compile(
    r"\\(?:[A-Za-z@]*cite[A-Za-z@]*|nocite)\b"
    r"(?:\s*\[[^\]]*\]){0,2}\s*\{([^{}]+)\}",
    re.IGNORECASE,
)


def scan_citations(path: Path, text: str):
    is_latex = path.suffix.lower() in (".tex", ".latex", ".ltx")
    masked = mask_draft(text, is_latex)
    occurrences = []
    occupied = []
    for match in LATEX_CITATION.finditer(masked):
        for raw_key in match.group(1).split(","):
            key = raw_key.strip()
            if not key or key == "*":
                continue
            occurrences.append(
                {
                    "draft": str(path),
                    "key": key,
                    "line": text.count("\n", 0, match.start(1)) + 1,
                    "style": "latex",
                }
            )
        occupied.append(match.span())
    for match in PANDOC_CITATION.finditer(masked):
        if any(start <= match.start() < end for start, end in occupied):
            continue
        occurrences.append(
            {
                "draft": str(path),
                "key": match.group(1),
                "line": text.count("\n", 0, match.start()) + 1,
                "style": "pandoc",
            }
        )
    occurrences.sort(key=lambda item: (item["draft"], item["line"], item["key"]))
    return occurrences


class Validator:
    def __init__(self, mapping, source_root: Path, bib: BibParser, drafts):
        self.map = mapping
        self.source_root = source_root
        self.bib = bib
        self.drafts = drafts
        self.issues = []
        self.source_cache = {}
        self.evidence_valid = {}
        self.evidence_citations = {}
        self.claim_verified = {}
        self.claim_by_id = {}
        self.evidence_by_id = {}
        self.contribution_by_id = {}
        self.used_evidence = set()
        self.gap_conclusions = set()
        self.linked_contributions = set()
        self.occurrences = []
        for path, text in drafts:
            self.occurrences.extend(scan_citations(path, text))
        self.draft_keys = {item["key"] for item in self.occurrences}
        self.mapped_claim_keys = set()

    def add(self, severity, code, message, path="$"):
        self.issues.append(
            {"severity": severity, "code": code, "path": path, "message": message}
        )

    def required_list(self, container, key, path):
        value = container.get(key) if isinstance(container, dict) else None
        if not isinstance(value, list):
            self.add("error", "invalid_list", f"{key} must be a list", path)
            return []
        return value

    def string_list(self, container, key, path):
        values = self.required_list(container, key, path)
        if not all(isinstance(value, str) and value for value in values):
            self.add(
                "error",
                "invalid_string_list",
                f"{key} must contain only nonempty strings",
                path,
            )
            return [value for value in values if isinstance(value, str) and value]
        if len(set(values)) != len(values):
            self.add("warning", "duplicate_list_item", f"{key} contains duplicates", path)
        return values

    def citation_list(self, container, key, path):
        values = self.string_list(container, key, path)
        for citation in values:
            if citation not in self.bib.entries:
                self.add(
                    "error",
                    "unknown_citation",
                    f"citation key is absent from the supplied BibTeX library: {citation}",
                    path,
                )
        return values

    def collect_ids(self, items, label):
        result = {}
        for index, item in enumerate(items):
            path = f"$.{label}[{index}]"
            if not isinstance(item, dict):
                self.add("error", "invalid_object", "entry must be an object", path)
                continue
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier:
                self.add("error", "missing_id", "id must be a nonempty string", path)
                continue
            if identifier in result:
                self.add(
                    "error", "duplicate_id", f"duplicate {label} id: {identifier}", path
                )
                continue
            result[identifier] = item
        return result

    def load_source(self, relative, path):
        if not isinstance(relative, str) or not relative:
            self.add(
                "error", "invalid_source_path", "source_path must be nonempty", path
            )
            return None
        pure = PurePosixPath(relative)
        valid = (
            "\\" not in relative
            and not pure.is_absolute()
            and pure.as_posix() == relative
            and all(part not in ("", ".", "..") for part in pure.parts)
            and not any(":" in part for part in pure.parts)
        )
        if not valid:
            self.add(
                "error",
                "invalid_source_path",
                "source_path must be an exact normalized relative POSIX path",
                path,
            )
            return None
        if relative in self.source_cache:
            return self.source_cache[relative]
        candidate = self.source_root.joinpath(*pure.parts).resolve()
        try:
            candidate.relative_to(self.source_root)
        except ValueError:
            self.add("error", "invalid_source_path", "source escapes source-root", path)
            self.source_cache[relative] = None
            return None
        if not candidate.is_file():
            self.add(
                "error",
                "missing_source",
                f"exact source file does not exist: {relative}",
                path,
            )
            self.source_cache[relative] = None
            return None
        try:
            with candidate.open("r", encoding="utf-8", newline="") as handle:
                text = handle.read()
        except (OSError, UnicodeError) as exc:
            self.add("error", "source_read_error", str(exc), path)
            self.source_cache[relative] = None
            return None
        self.source_cache[relative] = text
        return text

    def validate_evidence(self, evidence, identifier, path):
        valid = True
        kind = evidence.get("kind")
        if kind not in EVIDENCE_KINDS:
            self.add(
                "error", "invalid_evidence_kind", f"kind must be one of {EVIDENCE_KINDS}", path
            )
            valid = False
        citations = self.citation_list(evidence, "citation_keys", path)
        self.evidence_citations[identifier] = set(citations)
        if kind == "literature" and not citations:
            self.add(
                "error",
                "literature_without_citation",
                "literature evidence requires a citation key",
                path,
            )
            valid = False
        quote = evidence.get("quote")
        if not isinstance(quote, str) or not quote or any(c in quote for c in "\r\n\f"):
            self.add(
                "error",
                "invalid_quote",
                "quote must be a nonempty single line without a form feed",
                path,
            )
            quote = None
            valid = False
        supplied_hash = evidence.get("quote_sha256")
        if not isinstance(supplied_hash, str) or not re.fullmatch(
            r"[0-9a-f]{64}", supplied_hash
        ):
            self.add(
                "error",
                "invalid_quote_hash",
                "quote_sha256 must be 64 lowercase hexadecimal characters",
                path,
            )
            valid = False
        elif quote is not None:
            actual_hash = hashlib.sha256(quote.encode("utf-8")).hexdigest()
            if supplied_hash != actual_hash:
                self.add(
                    "error",
                    "evidence_hash_mismatch",
                    f"quote hash mismatch; hash of supplied quote is {actual_hash}",
                    path,
                )
                valid = False
        line = evidence.get("line")
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            self.add("error", "invalid_line", "line must be a positive integer", path)
            line = None
            valid = False
        text = self.load_source(evidence.get("source_path"), path)
        if text is None:
            valid = False
        elif quote is not None and line is not None:
            lines = text.split("\n")
            if line > len(lines):
                self.add(
                    "error", "evidence_line_out_of_range", "line exceeds source length", path
                )
                valid = False
            else:
                line_text = lines[line - 1]
                if line_text.endswith("\r"):
                    line_text = line_text[:-1]
                quote_index = line_text.find(quote)
                if quote_index < 0:
                    self.add(
                        "error",
                        "evidence_quote_mismatch",
                        "quote is not a verbatim substring of the indicated source line",
                        path,
                    )
                    valid = False
                else:
                    prefix_length = sum(len(item) + 1 for item in lines[: line - 1])
                    quote_offset = prefix_length + quote_index
                    actual_page = text[:quote_offset].count("\f") + 1
                    page = evidence.get("page")
                    if page is not None:
                        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                            self.add(
                                "error",
                                "invalid_page",
                                "page must be a positive integer when supplied",
                                path,
                            )
                            valid = False
                        elif page != actual_page:
                            self.add(
                                "error",
                                "evidence_page_mismatch",
                                f"form-feed page is {actual_page}, not {page}",
                                path,
                            )
                            valid = False
        self.evidence_valid[identifier] = valid

    def validate_claim(self, claim, identifier, path):
        section = claim.get("section")
        if section not in SECTIONS:
            self.add("error", "invalid_claim_section", "unknown claim section", path)
        text = claim.get("text")
        if not isinstance(text, str) or not text.strip():
            self.add("error", "empty_claim", "claim text must be nonempty", path)
        role = claim.get("role")
        if role not in ROLES:
            self.add("error", "invalid_claim_role", f"role must be one of {ROLES}", path)
        label = claim.get("label")
        if label not in LABELS:
            self.add("error", "invalid_claim_label", f"label must be one of {LABELS}", path)
        status = claim.get("support_status")
        if status not in SUPPORT_STATUSES:
            self.add(
                "error",
                "invalid_support_status",
                f"support_status must be one of {SUPPORT_STATUSES}",
                path,
            )
        citations = self.citation_list(claim, "citation_keys", path)
        evidence_ids = self.string_list(claim, "evidence_ids", path)
        self.mapped_claim_keys.update(citations)
        anchor = claim.get("draft_anchor")
        if not isinstance(anchor, str) or not anchor:
            self.add(
                "incomplete",
                "missing_draft_anchor",
                "claim has no exact draft_anchor",
                path,
            )
        elif not any(anchor in draft_text for _, draft_text in self.drafts):
            self.add(
                "error",
                "stale_draft_anchor",
                "draft_anchor is not an exact substring of any supplied draft",
                path,
            )
        for citation in citations:
            if citation not in self.draft_keys:
                self.add(
                    "error",
                    "stale_claim_citation",
                    f"claim citation is absent from every supplied draft: {citation}",
                    path,
                )

        verified = status == "supported" and label in LABELS
        if status == "unsupported":
            self.add(
                "error", "unsupported_assertion", "claim is explicitly unsupported", path
            )
        elif status == "needs_review":
            self.add(
                "incomplete", "claim_needs_review", "claim requires human review", path
            )
        linked = []
        for evidence_id in evidence_ids:
            self.used_evidence.add(evidence_id)
            if evidence_id not in self.evidence_by_id:
                self.add(
                    "error",
                    "dangling_evidence_mapping",
                    f"unknown evidence id: {evidence_id}",
                    path,
                )
                verified = False
            else:
                linked.append(evidence_id)
        if label == "source_reported":
            if status == "supported" and not citations:
                self.add(
                    "error",
                    "unsupported_assertion",
                    "supported source_reported claim needs citation_keys",
                    path,
                )
                verified = False
            if status == "supported" and not evidence_ids:
                self.add(
                    "error",
                    "unsupported_assertion",
                    "supported source_reported claim needs evidence_ids",
                    path,
                )
                verified = False
            covered_citations = set()
            for evidence_id in linked:
                kind = self.evidence_by_id[evidence_id].get("kind")
                if kind != "literature":
                    self.add(
                        "error",
                        "wrong_evidence_kind",
                        f"source_reported claim links {kind}, not literature",
                        path,
                    )
                    verified = False
                if not self.evidence_valid.get(evidence_id, False):
                    verified = False
                evidence_citations = self.evidence_citations.get(evidence_id, set())
                covered_citations.update(evidence_citations)
                if not evidence_citations.intersection(citations):
                    self.add(
                        "error",
                        "citation_evidence_mismatch",
                        f"evidence {evidence_id} does not share a citation with the claim",
                        path,
                    )
                    verified = False
            if status == "supported":
                for citation in citations:
                    if citation not in covered_citations:
                        self.add(
                            "error",
                            "citation_without_verified_quote",
                            f"no linked evidence quote is tagged {citation}",
                            path,
                        )
                        verified = False
        elif label == "own_work":
            if status == "supported" and not evidence_ids:
                self.add(
                    "error",
                    "unsupported_assertion",
                    "supported own_work claim needs method/figure/result evidence",
                    path,
                )
                verified = False
            for evidence_id in linked:
                kind = self.evidence_by_id[evidence_id].get("kind")
                if kind not in ("method", "figure", "result"):
                    self.add(
                        "error",
                        "wrong_evidence_kind",
                        f"own_work claim links non-own-work evidence: {kind}",
                        path,
                    )
                    verified = False
                if not self.evidence_valid.get(evidence_id, False):
                    verified = False
        elif label == "author_inference" and citations:
            self.add(
                "warning",
                "inference_has_direct_citations",
                "author_inference should normally derive citations through gap premises",
                path,
            )
        if isinstance(text, str) and re.search(
            r"\b(first|novel|best|state[- ]of[- ]the[- ]art)\b|首次|首创|最优|最佳",
            text,
            re.IGNORECASE,
        ):
            if label == "author_inference":
                self.add(
                    "error",
                    "unsupported_priority_claim",
                    "gap inference alone cannot establish novelty, priority, or best performance",
                    path,
                )
                verified = False
            else:
                self.add(
                    "warning",
                    "priority_claim_requires_review",
                    "novelty/first/best wording requires direct, scoped evidence; structure alone cannot establish it",
                    path,
                )
        self.claim_verified[identifier] = verified

    def validate_route(self, route, path):
        if not isinstance(route.get("name"), str) or not route.get("name").strip():
            self.add("error", "empty_route_name", "route name must be nonempty", path)
        members = self.citation_list(route, "citation_keys", path)
        if len(set(members)) < 2:
            self.add(
                "incomplete",
                "route_too_small",
                "a complete comparison route needs at least two citation keys",
                path,
            )
        dimensions = self.required_list(route, "comparison_dimensions", path)
        if len(dimensions) < 2:
            self.add(
                "incomplete",
                "missing_comparison_dimensions",
                "a complete route needs at least two comparison dimensions",
                path,
            )
        for index, dimension in enumerate(dimensions):
            dim_path = f"{path}.comparison_dimensions[{index}]"
            if not isinstance(dimension, dict):
                self.add("error", "invalid_object", "dimension must be an object", dim_path)
                continue
            if not isinstance(dimension.get("name"), str) or not dimension.get("name").strip():
                self.add("error", "empty_dimension_name", "dimension needs a name", dim_path)
            claim_ids = self.string_list(dimension, "claim_ids", dim_path)
            if not claim_ids:
                self.add(
                    "incomplete", "empty_comparison_dimension", "dimension needs claims", dim_path
                )
            covered = set()
            for claim_id in claim_ids:
                claim = self.claim_by_id.get(claim_id)
                if claim is None:
                    self.add(
                        "error", "dangling_claim_mapping", f"unknown claim id: {claim_id}", dim_path
                    )
                elif claim.get("section") != "related_work":
                    self.add(
                        "error",
                        "wrong_route_claim_section",
                        f"route comparison claim is not related_work: {claim_id}",
                        dim_path,
                    )
                else:
                    values = claim.get("citation_keys", [])
                    if isinstance(values, list):
                        covered.update(value for value in values if isinstance(value, str))
            if len(covered.intersection(members)) < 2:
                self.add(
                    "incomplete",
                    "dimension_not_comparative",
                    "dimension claims must cover at least two works in this route",
                    dim_path,
                )
        limitations = self.string_list(route, "limitation_claim_ids", path)
        if not limitations:
            self.add(
                "incomplete", "missing_cited_limitations", "route needs cited limitations", path
            )
        for claim_id in limitations:
            claim = self.claim_by_id.get(claim_id)
            if claim is None:
                self.add(
                    "error", "dangling_claim_mapping", f"unknown limitation claim: {claim_id}", path
                )
            elif claim.get("section") != "related_work" or claim.get("role") != "limitation":
                self.add(
                    "error",
                    "invalid_limitation_claim",
                    f"limitation id must reference a related_work claim with role=limitation: {claim_id}",
                    path,
                )
        return set(members)

    def validate_contribution(self, contribution, identifier, path):
        claim_id = contribution.get("claim_id")
        claim = self.claim_by_id.get(claim_id)
        if claim is None:
            self.add(
                "error", "dangling_claim_mapping", f"unknown contribution claim: {claim_id}", path
            )
        elif (
            claim.get("section") != "contributions"
            or claim.get("label") != "own_work"
            or claim.get("role") != "contribution"
        ):
            self.add(
                "error",
                "invalid_contribution_claim",
                "contribution claim must be contributions/own_work/contribution",
                path,
            )
            self.claim_verified[claim_id] = False
        anchors = {}
        all_anchors = []
        for kind in ("method", "figure", "result"):
            key = f"{kind}_evidence_ids"
            values = self.string_list(contribution, key, path)
            anchors[kind] = values
            all_anchors.extend(values)
            for evidence_id in values:
                self.used_evidence.add(evidence_id)
                evidence = self.evidence_by_id.get(evidence_id)
                if evidence is None:
                    self.add(
                        "error",
                        "dangling_evidence_mapping",
                        f"unknown contribution evidence id: {evidence_id}",
                        path,
                    )
                    if claim_id in self.claim_verified:
                        self.claim_verified[claim_id] = False
                elif evidence.get("kind") != kind:
                    self.add(
                        "error",
                        "wrong_contribution_anchor_kind",
                        f"{key} references {evidence.get('kind')} evidence {evidence_id}",
                        path,
                    )
                    if claim_id in self.claim_verified:
                        self.claim_verified[claim_id] = False
                elif not self.evidence_valid.get(evidence_id, False) and claim_id in self.claim_verified:
                    self.claim_verified[claim_id] = False
        if not anchors["method"]:
            self.add(
                "incomplete",
                "missing_method_anchor",
                "contribution needs method evidence",
                path,
            )
            if claim_id in self.claim_verified:
                self.claim_verified[claim_id] = False
        if not anchors["figure"] and not anchors["result"]:
            self.add(
                "incomplete",
                "missing_figure_or_result_anchor",
                "contribution needs figure or result evidence",
                path,
            )
            if claim_id in self.claim_verified:
                self.claim_verified[claim_id] = False
        if claim is not None:
            claim_anchors = claim.get("evidence_ids", [])
            claim_anchor_set = set(claim_anchors) if isinstance(claim_anchors, list) else set()
            supplied_set = set(all_anchors)
            if claim_anchor_set != supplied_set:
                self.add(
                    "error",
                    "contribution_claim_anchor_mismatch",
                    "contribution claim evidence_ids must equal its method/figure/result anchor union",
                    path,
                )
                self.claim_verified[claim_id] = False

    def validate_gap(self, gap, path):
        premises = self.string_list(gap, "premise_claim_ids", path)
        if not premises:
            self.add("incomplete", "missing_gap_premises", "gap needs source premises", path)
        conclusion_id = gap.get("conclusion_claim_id")
        conclusion = self.claim_by_id.get(conclusion_id)
        conclusion_valid = True
        if conclusion is None:
            self.add(
                "error", "dangling_claim_mapping", f"unknown gap conclusion: {conclusion_id}", path
            )
            conclusion_valid = False
        else:
            self.gap_conclusions.add(conclusion_id)
            if (
                conclusion.get("section") != "research_gap"
                or conclusion.get("label") != "author_inference"
                or conclusion.get("role") != "gap"
            ):
                self.add(
                    "error",
                    "invalid_gap_conclusion",
                    "gap conclusion must be research_gap/author_inference/gap",
                    path,
                )
                conclusion_valid = False
        premises_valid = bool(premises)
        for claim_id in premises:
            claim = self.claim_by_id.get(claim_id)
            if claim is None:
                self.add(
                    "error", "dangling_claim_mapping", f"unknown gap premise: {claim_id}", path
                )
                premises_valid = False
                continue
            if claim.get("label") != "source_reported":
                self.add(
                    "error",
                    "gap_premise_not_sourced",
                    f"gap premise must be source_reported: {claim_id}",
                    path,
                )
                premises_valid = False
            if not self.claim_verified.get(claim_id, False):
                self.add(
                    "error",
                    "unsupported_gap_premise",
                    f"gap premise is not verified and supported: {claim_id}",
                    path,
                )
                premises_valid = False
        contribution_ids = self.string_list(gap, "contribution_ids", path)
        if not contribution_ids:
            self.add(
                "incomplete",
                "gap_without_contribution",
                "gap needs at least one addressing contribution",
                path,
            )
            conclusion_valid = False
        for contribution_id in contribution_ids:
            self.linked_contributions.add(contribution_id)
            contribution = self.contribution_by_id.get(contribution_id)
            if contribution is None:
                self.add(
                    "error",
                    "dangling_contribution_mapping",
                    f"unknown contribution id: {contribution_id}",
                    path,
                )
                conclusion_valid = False
            else:
                claim_id = contribution.get("claim_id")
                if not self.claim_verified.get(claim_id, False):
                    self.add(
                        "error",
                        "gap_without_verified_contribution",
                        f"addressing contribution is not verified: {contribution_id}",
                        path,
                    )
                    conclusion_valid = False
        if conclusion_id in self.claim_verified:
            self.claim_verified[conclusion_id] = (
                self.claim_verified[conclusion_id] and premises_valid and conclusion_valid
            )
            if conclusion.get("support_status") == "supported" and not (
                premises_valid and conclusion_valid
            ):
                self.add(
                    "error",
                    "unsupported_gap_inference",
                    "supported gap inference lacks verified premises or contribution alignment",
                    path,
                )

    def run(self):
        if not isinstance(self.map, dict):
            self.add("error", "invalid_map", "argument map root must be an object")
            return self.report()
        if self.map.get("schema_version") != "1.0":
            self.add("error", "unsupported_schema", "schema_version must be '1.0'")
        case_id = self.map.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            self.add("error", "missing_case_id", "case_id must be a nonempty string")
        map_status = self.map.get("status")
        if map_status not in MAP_STATUSES:
            self.add("error", "invalid_map_status", f"status must be one of {MAP_STATUSES}")

        claim_items = self.required_list(self.map, "claims", "$.claims")
        evidence_items = self.required_list(self.map, "evidence", "$.evidence")
        route_items = self.required_list(self.map, "routes", "$.routes")
        gap_items = self.required_list(self.map, "gaps", "$.gaps")
        contribution_items = self.required_list(self.map, "contributions", "$.contributions")
        self.claim_by_id = self.collect_ids(claim_items, "claims")
        self.evidence_by_id = self.collect_ids(evidence_items, "evidence")
        self.contribution_by_id = self.collect_ids(contribution_items, "contributions")
        self.collect_ids(gap_items, "gaps")
        self.collect_ids(route_items, "routes")

        for problem in self.bib.errors:
            self.add("error", "bib_parse_error", problem, "$.bib")
        for problem in self.bib.warnings:
            self.add("warning", "bib_parse_warning", problem, "$.bib")
        for citation in sorted(self.draft_keys - set(self.bib.entries)):
            self.add(
                "error",
                "unknown_citation",
                f"draft citation is absent from BibTeX: {citation}",
                "$.draft",
            )

        for identifier, evidence in self.evidence_by_id.items():
            self.validate_evidence(evidence, identifier, f"$.evidence[{identifier}]")
        for identifier, claim in self.claim_by_id.items():
            self.validate_claim(claim, identifier, f"$.claims[{identifier}]")

        for citation in sorted(self.draft_keys - self.mapped_claim_keys):
            self.add(
                "error",
                "unmapped_draft_citation",
                f"draft citation has no claim mapping: {citation}",
                "$.draft",
            )

        sections = self.map.get("sections")
        if not isinstance(sections, dict):
            self.add("error", "invalid_sections", "sections must be an object", "$.sections")
            sections = {}
        for section in SECTIONS:
            path = f"$.sections.{section}"
            value = sections.get(section)
            if not isinstance(value, dict) or value.get("status") not in SECTION_STATUSES:
                self.add(
                    "error",
                    "invalid_section_status",
                    "section status must be missing, partial, or complete",
                    path,
                )
                continue
            if value.get("status") != "complete":
                self.add("incomplete", "incomplete_section", f"{section} is not complete", path)
            section_claims = [
                claim for claim in self.claim_by_id.values() if claim.get("section") == section
            ]
            if not section_claims:
                self.add("incomplete", "empty_section", f"{section} has no claims", path)
            if section in ("background", "related_work") and not any(
                claim.get("label") == "source_reported" for claim in section_claims
            ):
                self.add(
                    "incomplete",
                    "section_without_source_claim",
                    f"{section} needs a source_reported claim",
                    path,
                )

        all_route_members = set()
        if not route_items:
            self.add("incomplete", "missing_routes", "no method-route groups supplied", "$.routes")
        for index, route in enumerate(route_items):
            if isinstance(route, dict):
                all_route_members.update(
                    self.validate_route(route, f"$.routes[{index}]")
                )
        for identifier, claim in self.claim_by_id.items():
            if claim.get("section") == "related_work" and claim.get("label") == "source_reported":
                citations = claim.get("citation_keys", [])
                if isinstance(citations, list):
                    for citation in citations:
                        if citation not in all_route_members:
                            self.add(
                                "incomplete",
                                "unrouted_related_work_citation",
                                f"related_work citation has no route: {citation}",
                                f"$.claims[{identifier}]",
                            )
        related_citations = set()
        for claim in self.claim_by_id.values():
            if claim.get("section") == "related_work":
                values = claim.get("citation_keys", [])
                if isinstance(values, list):
                    related_citations.update(v for v in values if isinstance(v, str))
        for citation in sorted(all_route_members - related_citations):
            self.add(
                "error",
                "stale_route_member",
                f"route member is not used by a related_work claim: {citation}",
                "$.routes",
            )

        if not contribution_items:
            self.add(
                "incomplete", "missing_contributions", "no contributions supplied", "$.contributions"
            )
        for identifier, contribution in self.contribution_by_id.items():
            self.validate_contribution(
                contribution, identifier, f"$.contributions[{identifier}]"
            )
        if not gap_items:
            self.add("incomplete", "missing_gaps", "no research-gap inference supplied", "$.gaps")
        for index, gap in enumerate(gap_items):
            if isinstance(gap, dict):
                self.validate_gap(gap, f"$.gaps[{index}]")
        for identifier, claim in self.claim_by_id.items():
            if claim.get("label") == "author_inference" and identifier not in self.gap_conclusions:
                self.add(
                    "error",
                    "unbound_author_inference",
                    "author_inference claim must be a gap conclusion",
                    f"$.claims[{identifier}]",
                )
                self.claim_verified[identifier] = False
        for contribution_id in self.contribution_by_id:
            if contribution_id not in self.linked_contributions:
                self.add(
                    "incomplete",
                    "contribution_not_linked_to_gap",
                    f"contribution is not linked from a gap: {contribution_id}",
                    f"$.contributions[{contribution_id}]",
                )
                claim_id = self.contribution_by_id[contribution_id].get("claim_id")
                if claim_id in self.claim_verified:
                    self.claim_verified[claim_id] = False

        for evidence_id in self.evidence_by_id:
            if evidence_id not in self.used_evidence:
                self.add(
                    "warning",
                    "orphan_evidence",
                    f"evidence is not linked by a claim or contribution: {evidence_id}",
                    f"$.evidence[{evidence_id}]",
                )
        if map_status == "partial":
            self.add("incomplete", "map_partial", "argument map status is partial", "$.status")
        elif map_status == "blocked":
            self.add("incomplete", "map_blocked", "argument map status is blocked", "$.status")
        return self.report()

    def report(self):
        errors = sum(issue["severity"] == "error" for issue in self.issues)
        incomplete = sum(issue["severity"] == "incomplete" for issue in self.issues)
        warnings = sum(issue["severity"] == "warning" for issue in self.issues)
        status = "fail" if errors else ("incomplete" if incomplete else "pass")
        return {
            "tool_version": VERSION,
            "status": status,
            "scientific_truth_checked": False,
            "summary": {
                "errors": errors,
                "incomplete": incomplete,
                "warnings": warnings,
                "claims": len(self.claim_by_id),
                "evidence": len(self.evidence_by_id),
                "draft_citation_occurrences": len(self.occurrences),
            },
            "issues": self.issues,
            "citation_scan": {
                "draft_keys": sorted(self.draft_keys),
                "bib_keys": sorted(self.bib.entries),
                "unknown_keys": sorted(self.draft_keys - set(self.bib.entries)),
                "occurrences": self.occurrences,
            },
        }


def template(case_id: str):
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "status": "partial",
        "sections": {section: {"status": "missing"} for section in SECTIONS},
        "claims": [],
        "evidence": [],
        "routes": [],
        "gaps": [],
        "contributions": [],
    }


def load_bib(path: Path):
    return BibParser(read_text(path, "BibTeX library")).parse()


def load_drafts(paths):
    return [(path, read_text(path, "draft")) for path in paths]


def cmd_init(args):
    output = absolute_path(args.output, "output")
    if output.exists():
        raise CliError(f"refusing to overwrite existing file: {output}")
    write_json(output, template(args.case_id))
    print(json.dumps({"status": "initialized", "output": str(output)}))
    return 0


def cmd_scan(args):
    draft_paths = [absolute_path(value, "draft") for value in args.draft]
    bib_path = absolute_path(args.bib, "bib")
    output = absolute_path(args.output, "output")
    require_distinct_output(output, [("bib", bib_path)] + list(zip(["draft"] * len(draft_paths), draft_paths)))
    bib = load_bib(bib_path)
    drafts = load_drafts(draft_paths)
    occurrences = []
    for path, text in drafts:
        occurrences.extend(scan_citations(path, text))
    draft_keys = {item["key"] for item in occurrences}
    unknown = sorted(draft_keys - set(bib.entries))
    report = {
        "tool_version": VERSION,
        "status": "attention" if unknown or bib.errors or bib.warnings else "ok",
        "scientific_truth_checked": False,
        "draft_keys": sorted(draft_keys),
        "unknown_keys": unknown,
        "occurrences": occurrences,
        "bib_entries": bib.entries,
        "bib_errors": bib.errors,
        "bib_warnings": bib.warnings,
    }
    write_json(output, report)
    print(json.dumps({"status": report["status"], "output": str(output), "unknown_keys": unknown}))
    return 0


def cmd_validate(args):
    map_path = absolute_path(args.map, "map")
    source_root = absolute_path(args.source_root, "source-root")
    bib_path = absolute_path(args.bib, "bib")
    draft_paths = [absolute_path(value, "draft") for value in args.draft]
    output = absolute_path(args.output, "output")
    if not source_root.is_dir():
        raise CliError(f"source-root is not a directory: {source_root}")
    require_distinct_output(
        output,
        [("map", map_path), ("bib", bib_path)]
        + list(zip(["draft"] * len(draft_paths), draft_paths)),
    )
    mapping = read_json(map_path, "argument map")
    if args.expect_case_id is not None and isinstance(mapping, dict):
        actual = mapping.get("case_id")
        if actual != args.expect_case_id:
            raise CliError(
                f"case_id mismatch: expected {args.expect_case_id!r}, found {actual!r}"
            )
    bib = load_bib(bib_path)
    drafts = load_drafts(draft_paths)
    validator = Validator(mapping, source_root, bib, drafts)
    report = validator.run()
    report.update(
        {
            "map_path": str(map_path),
            "source_root": str(source_root),
            "bib_path": str(bib_path),
            "draft_paths": [str(path) for path in draft_paths],
            "case_id": mapping.get("case_id") if isinstance(mapping, dict) else None,
        }
    )
    write_json(output, report)
    print(
        json.dumps(
            {
                "status": report["status"],
                "output": str(output),
                "summary": report["summary"],
            }
        )
    )
    return 0 if report["status"] == "pass" else 2


def build_parser():
    parser = argparse.ArgumentParser(
        description="Scan draft citations and validate an editable introduction/related-work argument map."
    )
    parser.add_argument("--version", action="version", version=VERSION)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="write an empty, non-answer map template")
    init_parser.add_argument("--output", required=True, help="absolute new JSON path")
    init_parser.add_argument("--case-id", default="", help="case id copied from actual case.json")
    init_parser.set_defaults(func=cmd_init)

    scan_parser = subparsers.add_parser("scan", help="scan Markdown/LaTeX keys against BibTeX")
    scan_parser.add_argument("--draft", required=True, action="append", help="absolute draft path; repeatable")
    scan_parser.add_argument("--bib", required=True, help="absolute BibTeX path")
    scan_parser.add_argument("--output", required=True, help="absolute report JSON path")
    scan_parser.set_defaults(func=cmd_scan)

    validate_parser = subparsers.add_parser("validate", help="validate map, sources, citations, and draft anchors")
    validate_parser.add_argument("--map", required=True, help="absolute argument-map JSON path")
    validate_parser.add_argument("--source-root", required=True, help="absolute root for exact relative source_path values")
    validate_parser.add_argument("--bib", required=True, help="absolute BibTeX path")
    validate_parser.add_argument("--draft", required=True, action="append", help="absolute draft path; repeatable")
    validate_parser.add_argument("--output", required=True, help="absolute report JSON path")
    validate_parser.add_argument("--expect-case-id", help="fail unless map case_id exactly matches")
    validate_parser.set_defaults(func=cmd_validate)
    return parser


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
        return args.func(args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
