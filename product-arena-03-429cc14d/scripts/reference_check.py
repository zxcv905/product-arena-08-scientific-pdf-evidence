#!/usr/bin/env python3
"""Offline manuscript/reference consistency audit; Python standard library only."""
from __future__ import annotations

import argparse
import bisect
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

SCHEMA_VERSION = "1.0"
TEXT_EXTENSIONS = {".md", ".markdown", ".tex", ".latex", ".txt"}
LIBRARY_EXTENSIONS = {".bib", ".bibtex", ".ris"}
KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_:.#$%&+?<>~/-]*$")
RIS_TAG_RE = re.compile(r"^([A-Z0-9]{2})  - ?(.*)$")
RIS_TYPE_MAP = {"JOUR": "article", "CONF": "inproceedings", "BOOK": "book", "CHAP": "inbook", "THES": "thesis", "RPRT": "techreport", "PREPRINT": "preprint"}


class InputError(Exception):
    pass


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def is_within(child, parent):
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def json_dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def path_id(root, path):
    return path.name if root.is_file() else path.relative_to(root).as_posix()


def validate_layout(manuscript, library, sources, output):
    for label, path in (("manuscript", manuscript), ("library", library), ("sources", sources)):
        if not path.exists():
            raise InputError("%s path does not exist: %s" % (label, path))
        if path.is_symlink():
            raise InputError("%s path may not be a symlink: %s" % (label, path))
        if not path.is_file() and not path.is_dir():
            raise InputError("%s path is not a regular file or directory: %s" % (label, path))
    for label, root in (("manuscript", manuscript), ("library", library), ("sources", sources)):
        if root.is_dir() and (is_within(output, root) or is_within(root, output)):
            raise InputError("output must be separate from the %s tree: %s" % (label, root))
        if root.is_file() and output == root:
            raise InputError("output must not overwrite the %s file" % label)


def source_inventory(root):
    records = []
    paths = [root] if root.is_file() else sorted(root.rglob("*"), key=lambda p: p.as_posix())
    for path in paths:
        if path.is_symlink():
            records.append({"id": path_id(root, path), "path": str(path), "status": "skipped_symlink"})
            continue
        if not path.is_file():
            continue
        record = {"id": path_id(root, path), "path": str(path), "size_bytes": path.stat().st_size}
        try:
            record["sha256"] = hash_file(path)
            record["status"] = "hashed"
        except OSError as exc:
            record["status"] = "unreadable"
            record["error"] = str(exc)
        records.append(record)
    if not records:
        raise InputError("source path contains no files: %s" % root)
    return records


def text_inventory(root, extensions, role):
    records = []
    documents = []
    issues = []
    paths = [root] if root.is_file() else sorted(root.rglob("*"), key=lambda p: p.as_posix())
    if root.is_file() and root.suffix.lower() not in extensions:
        raise InputError("unsupported explicit %s file extension: %s" % (role, root))
    for path in paths:
        if path.is_symlink():
            record = {"id": path_id(root, path), "path": str(path), "status": "skipped_symlink"}
            records.append(record)
            issues.append(issue("input_error", "Symlink input was not followed", path=str(path)))
            continue
        if not path.is_file():
            continue
        record = {"id": path_id(root, path), "path": str(path), "size_bytes": path.stat().st_size}
        records.append(record)
        try:
            raw = path.read_bytes()
            record["sha256"] = sha256_bytes(raw)
        except OSError as exc:
            record.update({"status": "unreadable", "error": str(exc)})
            issues.append(issue("input_error", "Could not read input: %s" % exc, path=str(path)))
            continue
        if path.suffix.lower() not in extensions:
            record["status"] = "unsupported"
            issues.append(issue("unsupported_input", "Unsupported %s file was not parsed: %s" % (role, path.name), path=str(path)))
            continue
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            record.update({"status": "decode_error", "error": str(exc)})
            issues.append(issue("input_error", "Input is not valid UTF-8: %s" % exc, path=str(path)))
            continue
        record["status"] = "parsed"
        record["format"] = "ris" if path.suffix.lower() == ".ris" else "bibtex" if path.suffix.lower() in {".bib", ".bibtex"} else "latex" if path.suffix.lower() in {".tex", ".latex"} else "markdown"
        documents.append(make_document(record, text))
    if not documents and not issues:
        raise InputError("%s path contains no files: %s" % (role, root))
    if not documents:
        raise InputError("%s path has no parseable UTF-8 input" % role)
    return records, documents, issues


def make_document(record, text):
    starts = [0]
    starts.extend(match.end() for match in re.finditer("\n", text))
    return {"id": record["id"], "path": record["path"], "sha256": record["sha256"], "format": record["format"], "text": text, "line_starts": starts}


def line_col(doc, offset):
    index = bisect.bisect_right(doc["line_starts"], offset) - 1
    return index + 1, offset - doc["line_starts"][index] + 1


def location(doc, start, end=None):
    end = start if end is None else end
    line, column = line_col(doc, start)
    end_line, end_column = line_col(doc, end)
    return {"path": doc["path"], "id": doc["id"], "sha256": doc["sha256"], "line": line, "column": column, "offset": start, "end_line": end_line, "end_column": end_column, "end_offset": end}


def issue(kind, message, severity="error", loc=None, path=None):
    value = {"kind": kind, "severity": severity, "message": message}
    if loc is not None:
        value["location"] = loc
    if path is not None:
        value["path"] = path
    return value


def matching_bib_end(text, open_pos):
    opener = text[open_pos]
    closer = "}" if opener == "{" else ")"
    depth = 1
    brace_depth = 0
    quoted = False
    escaped = False
    for pos in range(open_pos + 1, len(text)):
        char = text[pos]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"':
            quoted = not quoted
            continue
        if opener == "(":
            if char == "{" and not quoted:
                brace_depth += 1
            elif char == "}" and not quoted and brace_depth:
                brace_depth -= 1
            elif char == opener and not quoted and not brace_depth:
                depth += 1
            elif char == closer and not quoted and not brace_depth:
                depth -= 1
        else:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
        if depth == 0:
            return pos
    return -1


def split_top_level(text, delimiter=","):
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
        elif char == '"':
            quoted = not quoted
        elif not quoted and char == "{":
            braces += 1
        elif not quoted and char == "}" and braces:
            braces -= 1
        elif not quoted and not braces and char == delimiter:
            parts.append((start, index))
            start = index + 1
    parts.append((start, len(text)))
    return parts


def strip_one_wrapper(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == "{" and value[-1] == "}":
        if matching_bib_end(value, 0) == len(value) - 1:
            return value[1:-1].strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1].strip()
    return value


def bib_value(value):
    pieces = []
    for start, end in split_top_level(value, "#"):
        piece = value[start:end].strip()
        if not piece:
            continue
        unwrapped = strip_one_wrapper(piece)
        if unwrapped == piece and not (piece.startswith("{") or piece.startswith('"')):
            pieces.append(piece)
        else:
            pieces.append(strip_one_wrapper(unwrapped))
    return re.sub(r"\s+", " ", " ".join(pieces)).strip()


def extract_bib_fields(text, start, end):
    fields = {}
    for part_start, part_end in split_top_level(text[start:end]):
        absolute_start = start + part_start
        segment = text[absolute_start:start + part_end]
        match = re.match(r"\s*([-A-Za-z0-9_]+)\s*=\s*", segment)
        if not match:
            if segment.strip():
                fields.setdefault("_unparsed_segments", []).append(segment.strip())
            continue
        fields[match.group(1).lower()] = bib_value(segment[match.end():])
    return fields


def year_from(fields):
    value = fields.get("year") or fields.get("date") or ""
    match = re.search(r"(?<!\d)([12]\d{3})(?!\d)", value)
    return match.group(1) if match else ""


def normalized_text(value):
    value = value.replace("\\&", " & ").replace("~", " ")
    value = re.sub(r"\\[A-Za-z]+\*?(?:\s*\[[^]]*\])?", " ", value)
    value = value.replace("{", " ").replace("}", " ")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(char for char in value if not unicodedata.combining(char)).casefold()
    return " ".join("".join(char if char.isalnum() else " " for char in value).split())


def normalized_doi(value):
    value = value.strip()
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)", "", value, flags=re.I)
    return value.strip().strip(".,;").casefold()


def first_author(fields):
    authors = fields.get("author") or fields.get("editor") or ""
    if not authors:
        return ""
    first = re.split(r"\s+and\s+", authors, maxsplit=1, flags=re.I)[0].strip()
    if "," in first:
        first = first.split(",", 1)[0]
    else:
        tokens = first.split()
        first = tokens[-1] if tokens else first
    return normalized_text(first)


def entry_public(key, entry_type, fields, doc, start, end, key_start, key_end, synthetic=False):
    return {"key": key, "entry_type": entry_type, "fields": fields, "title": fields.get("title", ""), "normalized_title": normalized_text(fields.get("title", "")), "normalized_doi": normalized_doi(fields.get("doi", "")), "year": year_from(fields), "first_author": first_author(fields), "synthetic_key": synthetic, "location": location(doc, start, end), "key_location": location(doc, key_start, key_end)}


def parse_bibtex(doc):
    entries = []
    issues = []
    text = doc["text"]
    skip_until = -1
    for match in re.finditer(r"@\s*([A-Za-z]+)\s*([({])", text):
        if match.start() < skip_until:
            continue
        entry_type = match.group(1).lower()
        open_pos = match.end() - 1
        close_pos = matching_bib_end(text, open_pos)
        if close_pos < 0:
            issues.append(issue("parse_error", "Unclosed BibTeX entry", loc=location(doc, match.start(), match.end())))
            continue
        skip_until = close_pos + 1
        if entry_type in {"comment", "preamble", "string"}:
            continue
        body_start = open_pos + 1
        comma_parts = split_top_level(text[body_start:close_pos])
        first_start, first_end = comma_parts[0]
        delimiter = body_start + first_end
        if delimiter >= close_pos or text[delimiter] != ",":
            issues.append(issue("parse_error", "BibTeX entry has no key/body delimiter", loc=location(doc, match.start(), close_pos + 1)))
            continue
        key_start = body_start
        key_end = delimiter
        key = text[key_start:key_end].strip()
        key_start += len(text[key_start:key_end]) - len(text[key_start:key_end].lstrip())
        key_end -= len(text[key_start:key_end]) - len(text[key_start:key_end].rstrip())
        if not key or not KEY_RE.match(key):
            issues.append(issue("parse_error", "Missing or unsupported BibTeX citation key", loc=location(doc, match.start(), close_pos + 1)))
            continue
        fields = extract_bib_fields(text, delimiter + 1, close_pos)
        entries.append(entry_public(key, entry_type, fields, doc, match.start(), close_pos + 1, key_start, key_end))
    return entries, issues


def parse_ris(doc):
    entries = []
    issues = []
    text = doc["text"]
    record = None

    def finish(current, end):
        fields = dict(current["fields"])
        canonical_type = RIS_TYPE_MAP.get(current["ris_type"], current["ris_type"].lower())
        if fields.get("t2"):
            if canonical_type == "inproceedings":
                fields.setdefault("booktitle", fields["t2"])
            elif canonical_type == "article":
                fields.setdefault("journal", fields["t2"])
        original_key = fields.get("id", "").strip()
        synthetic = not bool(original_key)
        key = original_key or "_ris_record_%d" % (len(entries) + 1)
        key_start, key_end = current.get("key_span", (current["start"], current["start"]))
        fields.setdefault("entry_type_ris", current["ris_type"])
        entries.append(entry_public(key, canonical_type, fields, doc, current["start"], end, key_start, key_end, synthetic))

    for line_match in re.finditer(r".*(?:\r\n|\n|\r|$)", text):
        line = line_match.group(0)
        if not line:
            continue
        content = line.rstrip("\r\n")
        tag = RIS_TAG_RE.match(content)
        if tag and tag.group(1) == "TY":
            if record is not None:
                issues.append(issue("parse_error", "RIS record was not closed before the next TY tag", loc=location(doc, record["start"], line_match.start())))
                finish(record, line_match.start())
            record = {"start": line_match.start(), "ris_type": tag.group(2).strip(), "fields": {}, "last": None}
            continue
        if record is None:
            if content.strip():
                issues.append(issue("parse_error", "RIS content occurs before TY", loc=location(doc, line_match.start(), line_match.end())))
            continue
        if tag and tag.group(1) == "ER":
            finish(record, line_match.end())
            record = None
            continue
        if tag:
            name = tag.group(1).lower()
            value = tag.group(2).strip()
            if name in {"au", "a1", "a2", "a3", "a4"}:
                target = "author" if name in {"au", "a1"} else name
                fields_value = record["fields"].get(target, "")
                record["fields"][target] = (fields_value + " and " + value) if fields_value else value
            else:
                aliases = {"ti": "title", "t1": "title", "py": "year", "y1": "year", "da": "date", "jo": "journal", "jf": "journal", "do": "doi", "ed": "editor"}
                target = aliases.get(name, name)
                if target not in record["fields"]:
                    record["fields"][target] = value
            if name == "id" and not record.get("key_span"):
                value_start = line_match.start() + tag.start(2)
                value_end = value_start + len(tag.group(2))
                record["key_span"] = (value_start, value_end)
            record["last"] = (name, line_match.end() - len(line) + len(content))
        elif content.strip() and record.get("last"):
            name = record["last"][0]
            aliases = {"ti": "title", "t1": "title", "py": "year", "y1": "year", "da": "date", "jo": "journal", "jf": "journal", "do": "doi", "ed": "editor"}
            target = "author" if name in {"au", "a1"} else aliases.get(name, name)
            record["fields"][target] = record["fields"].get(target, "") + " " + content.strip()
    if record is not None:
        issues.append(issue("parse_error", "Unclosed RIS record at end of file", loc=location(doc, record["start"], len(text))))
        finish(record, len(text))
    return entries, issues


def mask_range(chars, start, end):
    for index in range(start, end):
        if chars[index] not in "\r\n":
            chars[index] = " "


def masked_text(text):
    chars = list(text)
    patterns = [
        r"(?s)<!--.*?-->",
        r"(?ms)^[ \t]*(?P<fence>```|~~~).*?^[ \t]*(?P=fence)[ \t]*$",
        r"(?s)\\begin\{(verbatim|lstlisting|minted)\*?\}.*?\\end\{\1\*?\}",
        r"(?s)\$\$.*?\$\$",
        r"(?s)\\\[.*?\\\]",
        r"(?s)\\\(.*?\\\)",
        r"(?s)(?P<ticks>`+).*?(?P=ticks)",
        r"(?s)(?<!\\)\$.*?(?<!\\)\$",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, "".join(chars)):
            mask_range(chars, match.start(), match.end())
    for line in re.finditer(r"[^\r\n]*", "".join(chars)):
        value = line.group(0)
        for index, char in enumerate(value):
            if char == "%":
                slashes = 0
                cursor = index - 1
                while cursor >= 0 and value[cursor] == "\\":
                    slashes += 1
                    cursor -= 1
                if slashes % 2 == 0:
                    mask_range(chars, line.start() + index, line.end())
                    break
    return "".join(chars)


def sentence_context(text, start, end):
    left = max(text.rfind(mark, 0, start) for mark in ["\n", "。", "！", "？", "! ", "? "])
    left = start if left < 0 else left + 1
    right_candidates = [text.find(mark, end) for mark in ["\n", "。", "！", "？", ". ", "! ", "? "]]
    right_candidates = [value for value in right_candidates if value >= 0]
    right = len(text) if not right_candidates else min(right_candidates) + 1
    return text[left:right].strip()


def citation_record(doc, kind, raw_key, marker_start, marker_end, key_start, key_end, command=None):
    marker = doc["text"][marker_start:marker_end]
    loc = location(doc, marker_start, marker_end)
    identity = "%s\0%d\0%s\0%s" % (doc["id"], key_start, kind, raw_key)
    return {"citation_id": "cite-" + sha256_bytes(identity.encode("utf-8"))[:16], "kind": kind, "raw_key": raw_key, "command": command, "marker": marker, "location": loc, "key_location": location(doc, key_start, key_end), "claim_context": sentence_context(doc["text"], marker_start, marker_end), "context_basis": "heuristic sentence or line excerpt; not a support judgment"}


def numeric_numbers(content):
    normalized = content.replace("–", "-").replace("—", "-")
    if not re.match(r"^\s*\d+(?:\s*(?:,|-{1,2})\s*\d+)*\s*$", normalized):
        return None
    values = []
    for token in re.split(r"\s*,\s*", normalized.strip()):
        range_match = re.match(r"^(\d+)\s*-{1,2}\s*(\d+)$", token)
        if range_match:
            first, last = int(range_match.group(1)), int(range_match.group(2))
            if last < first or last - first > 255:
                return None
            values.extend(range(first, last + 1))
        else:
            values.append(int(token.strip()))
    return values if all(value > 0 for value in values) else None


def numeric_allowed(text, start, end):
    before = start - 1
    while before >= 0 and text[before] in " \t":
        before -= 1
    if before < 0 or text[before] in "\r\n":
        return False
    previous = text[before]
    had_space = before != start - 1
    is_cjk = "\u3400" <= previous <= "\u9fff"
    if not had_space and not is_cjk:
        return False
    if previous in "=<>_+-/\\([{&":
        return False
    if not (previous.isalnum() or is_cjk or previous in ").!?。！？；;"):
        return False
    after = end
    while after < len(text) and text[after] in " \t":
        after += 1
    if after >= len(text) or text[after] in "\r\n.,;:!?。，；：！？":
        return True
    return False


def scan_citations(doc, numeric_enabled):
    text = doc["text"]
    masked = masked_text(text)
    citations = []
    ignored_numeric = 0
    command_re = re.compile(r"\\(cite[A-Za-z]*|parencite|textcite|autocite|footcite|fullcite|nocite)\s*(?:\[[^]\r\n]*\]\s*){0,2}\{([^{}\r\n]+)\}")
    for match in command_re.finditer(masked):
        command = match.group(1)
        body_start = match.start(2)
        for piece in re.finditer(r"[^,\s][^,]*", match.group(2)):
            raw_key = piece.group(0).strip()
            key_start = body_start + piece.start()
            key_end = body_start + piece.end()
            if raw_key == "*" and command.lower() == "nocite":
                citations.append(citation_record(doc, "nocite_all", "*", match.start(), match.end(), key_start, key_end, command))
            elif KEY_RE.match(raw_key):
                citations.append(citation_record(doc, "latex_nocite" if command.lower() == "nocite" else "latex", raw_key, match.start(), match.end(), key_start, key_end, command))
    if doc["format"] != "latex":
        key_pattern = r"[A-Za-z0-9_](?:[A-Za-z0-9_:.#$%&+?<>~/-]*[A-Za-z0-9_])?"
        for match in re.finditer(r"(?<![\w.+-])@(" + key_pattern + r")", masked):
            if match.start() > 0 and masked[match.start() - 1] == "@":
                continue
            citations.append(citation_record(doc, "pandoc", match.group(1), match.start(), match.end(), match.start(1), match.end(1)))
    if numeric_enabled:
        for match in re.finditer(r"\[\s*\d+(?:\s*(?:,|-{1,2}|–|—)\s*\d+)*\s*\]", masked):
            if not numeric_allowed(masked, match.start(), match.end()):
                ignored_numeric += 1
                continue
            values = numeric_numbers(match.group(0)[1:-1])
            if not values:
                ignored_numeric += 1
                continue
            for value in values:
                citations.append(citation_record(doc, "numeric", str(value), match.start(), match.end(), match.start(), match.end()))
    citations.sort(key=lambda item: (item["location"]["offset"], item["location"]["column"]))
    return citations, ignored_numeric


def entry_reference(entry):
    return {"key": entry["key"], "title": entry["title"], "year": entry["year"], "first_author": entry["first_author"], "location": entry["location"]}


def candidate_record(kind, entries, evidence):
    identities = sorted("%s@%s:%d" % (entry["key"], entry["location"]["id"], entry["location"]["offset"]) for entry in entries)
    digest = sha256_bytes((kind + "\0" + "\0".join(identities)).encode("utf-8"))[:16]
    return {"candidate_id": kind.replace("_", "-") + "-" + digest, "kind": kind, "keys": sorted({entry["key"] for entry in entries}), "decision_required": True, "auto_merge": False, "version_or_same_author_risk": version_risk(entries), "evidence": dict(evidence, entries=[entry_reference(entry) for entry in entries])}


def version_risk(entries):
    types = {entry["entry_type"] for entry in entries}
    preprint = any("preprint" in entry["entry_type"] or "misc" in entry["entry_type"] or entry["fields"].get("archiveprefix") or entry["fields"].get("eprint") or entry["fields"].get("archive") for entry in entries)
    formal = any(kind in {"article", "inproceedings", "conference", "book"} for kind in types)
    return {"possible_preprint_formal_pair": bool(preprint and formal), "same_first_author": len({entry["first_author"] for entry in entries if entry["first_author"]}) == 1 and any(entry["first_author"] for entry in entries), "warning": "Candidate only. Review version relationship and work identity; never infer a merge from authors or title similarity alone."}


def duplicate_candidates(entries):
    exact_doi = []
    exact_title = []
    for kind, selector, target in (("exact_doi", lambda entry: entry["normalized_doi"], exact_doi), ("exact_normalized_title", lambda entry: entry["normalized_title"], exact_title)):
        groups = {}
        for entry in entries:
            value = selector(entry)
            if value:
                groups.setdefault(value, []).append(entry)
        for value, group in sorted(groups.items()):
            if len(group) > 1:
                evidence = {"normalized_doi": value} if kind == "exact_doi" else {"normalized_title": value}
                target.append(candidate_record(kind, group, evidence))
    near = []
    pairs = set()
    buckets = {}
    for index, entry in enumerate(entries):
        keys = []
        if entry["first_author"]:
            keys.append("author\0" + entry["first_author"])
        if entry["year"]:
            keys.append("year\0" + entry["year"])
        for key in keys:
            for other in buckets.get(key, []):
                pairs.add(tuple(sorted((index, other))))
            buckets.setdefault(key, []).append(index)
    for left, right in sorted(pairs):
        a, b = entries[left], entries[right]
        title_a, title_b = a["normalized_title"], b["normalized_title"]
        if not title_a or not title_b or title_a == title_b or min(len(title_a), len(title_b)) < 12:
            continue
        ratio = difflib.SequenceMatcher(None, title_a, title_b).ratio()
        tokens_a, tokens_b = set(title_a.split()), set(title_b.split())
        union = tokens_a | tokens_b
        jaccard = len(tokens_a & tokens_b) / len(union) if union else 0.0
        if ratio >= 0.90 or jaccard >= 0.75:
            near.append(candidate_record("near_duplicate", [a, b], {"title_similarity": round(ratio, 4), "title_token_jaccard": round(jaccard, 4), "review_reason": "Similar normalized titles; may be versions or distinct papers. CLI plan application never merges this class."}))
    return exact_doi, exact_title, near


def missing_metadata(entries):
    findings = []
    for entry in entries:
        fields = entry["fields"]
        missing = []
        if entry["synthetic_key"]:
            missing.append("citation_key")
        if not entry["title"]:
            missing.append("title")
        if not (fields.get("author") or fields.get("editor")):
            missing.append("author_or_editor")
        if not entry["year"]:
            missing.append("year_or_date")
        kind = entry["entry_type"]
        if kind == "article" and not (fields.get("journal") or fields.get("journaltitle")):
            missing.append("journal_or_journaltitle")
        if kind in {"inproceedings", "conference"} and not fields.get("booktitle"):
            missing.append("booktitle")
        if missing:
            findings.append({"key": entry["key"], "missing": missing, "severity": "warning", "location": entry["location"], "note": "Core bibliographic completeness only; DOI is not universally required and no value has been inferred."})
    return findings


def order_diagnostics(citations, entries, key_index):
    numeric_citations = [item for item in citations if item["kind"] == "numeric"]
    label_index = {}
    for entry in entries:
        value = entry["fields"].get("label") or entry["fields"].get("number") or ""
        if re.match(r"^[1-9]\d*$", value.strip()):
            label_index.setdefault(int(value.strip()), []).append(entry["key"])
    if numeric_citations:
        sequence = [(int(item["raw_key"]), item) for item in numeric_citations]
        basis = "explicit numeric markers"
    elif citations and all(item["kind"] == "nocite_all" for item in citations):
        return {"status": "not_determinable", "reason": "Only nocite-all markers were found."}
    else:
        sequence = []
        for item in citations:
            key = item.get("resolved_key")
            entry = key_index.get(key, [None])[0] if key else None
            if entry:
                value = entry["fields"].get("label") or entry["fields"].get("number") or ""
                if re.match(r"^[1-9]\d*$", value.strip()):
                    sequence.append((int(value.strip()), item))
                    continue
            if item["kind"] != "nocite_all":
                return {"status": "not_determinable", "reason": "Citation commands do not provide a reliable numeric sequence without positive-integer label/number fields."}
        basis = "library label/number fields"
    if not sequence:
        return {"status": "no_numeric_citations", "sequence": []}
    first_seen = []
    violations = []
    seen = set()
    for number, item in sequence:
        if number not in seen:
            expected = len(first_seen) + 1
            if number != expected:
                violations.append({"citation_id": item["citation_id"], "found": number, "expected_first_appearance": expected, "location": item["location"]})
            first_seen.append(number)
            seen.add(number)
    maximum = max(seen)
    missing = [number for number in range(1, maximum + 1) if number not in seen]
    ambiguous_labels = [{"number": number, "keys": sorted(keys)} for number, keys in sorted(label_index.items()) if len(keys) > 1]
    return {"status": "issues" if violations or missing or ambiguous_labels else "consistent", "basis": basis, "sequence": [number for number, _ in sequence], "first_appearance_sequence": first_seen, "first_appearance_violations": violations, "missing_numbers_1_through_max": missing, "ambiguous_numeric_labels": ambiguous_labels, "note": "Numeric order is evaluated only for the explicit/opt-in basis above; bibliographic numbering in external files is not inferred."}


def resolve_citations(citations, entries):
    key_index = {}
    for entry in entries:
        key_index.setdefault(entry["key"], []).append(entry)
    numeric_index = {}
    for entry in entries:
        value = entry["fields"].get("label") or entry["fields"].get("number") or ""
        if re.match(r"^[1-9]\d*$", value.strip()):
            numeric_index.setdefault(value.strip(), []).append(entry["key"])
        if re.match(r"^[1-9]\d*$", entry["key"]):
            numeric_index.setdefault(entry["key"], []).append(entry["key"])
    unknown = []
    used = set()
    nocite_all = any(item["kind"] == "nocite_all" for item in citations)
    for item in citations:
        if item["kind"] == "nocite_all":
            item["resolved_key"] = None
            continue
        raw = item["raw_key"]
        candidates = [raw] if raw in key_index else []
        if item["kind"] == "numeric" and not candidates:
            candidates = sorted(set(numeric_index.get(raw, [])))
        if len(candidates) == 1:
            item["resolved_key"] = candidates[0]
            used.add(candidates[0])
        elif len(candidates) > 1:
            item["resolved_key"] = None
            item["ambiguity"] = "Multiple library records or numeric labels match this marker."
            unknown.append({"key": raw, "citation_id": item["citation_id"], "reason": "ambiguous_numeric_or_key_mapping", "candidates": candidates, "location": item["location"]})
        else:
            item["resolved_key"] = None
            unknown.append({"key": raw, "citation_id": item["citation_id"], "reason": "no_library_key_or_numeric_label", "location": item["location"]})
    unused = []
    if not nocite_all:
        for key in sorted(key_index):
            if key not in used:
                unused.append({"key": key, "entry_locations": [entry["location"] for entry in key_index[key]], "note": "Not cited by scanned markers; manual/reference-list-only uses are outside this check."})
    return unknown, unused, key_index


def closure(manuscript_records, library_records, source_records):
    result = {"algorithm": "sha256", "manuscript": {}, "library": {}, "sources": {}}
    for role, records in (("manuscript", manuscript_records), ("library", library_records), ("sources", source_records)):
        for record in records:
            if record.get("sha256"):
                result[role][record["id"]] = record["sha256"]
    return result


def candidate_template(candidate):
    return {"candidate_id": candidate["candidate_id"], "kind": candidate["kind"], "keys": candidate["keys"], "candidate_evidence": candidate["evidence"], "risk": candidate["version_or_same_author_risk"], "decision": "pending", "survivor_key": None, "metadata_choice": "survivor_only", "rationale": "", "review_evidence": [], "allowed_decisions": ["pending", "distinct", "merge" if candidate["kind"] != "near_duplicate" else "manual_edit_outside_plan"], "auto_merge": False}


def build_citation_review(citations, case_id, source_closure):
    return {"schema_version": SCHEMA_VERSION, "case_id": case_id, "status": "unreviewed", "source_closure": source_closure, "online_verification": {"attempted": False, "claim": "No online existence or metadata verification was performed."}, "reviews": [{"citation_id": item["citation_id"], "raw_key": item["raw_key"], "resolved_key": item.get("resolved_key"), "location": item["location"], "claim_context": item["claim_context"], "placement_status": "unreviewed", "support_status": "unreviewed", "source_path": None, "source_locator": None, "evidence_quote_or_paraphrase": None, "required_edit": None, "uncertainty": "The CLI scanned syntax and context only; a reviewer must inspect the actual source."} for item in citations]}


def output_texts(manuscript_docs, library_docs):
    values = {}
    for role, docs in (("manuscript", manuscript_docs), ("library", library_docs)):
        for doc in docs:
            values[(role, doc["id"])] = doc["text"]
    return values


def evidence_path_valid(evidence, all_records):
    if not isinstance(evidence, dict):
        return False
    path = evidence.get("path")
    if not isinstance(path, str) or not evidence.get("locator") or not evidence.get("note"):
        return False
    for record in all_records:
        if path == record.get("id") or path == record.get("path"):
            return True
        try:
            if record.get("path") and str(Path(path).resolve()) == str(Path(record["path"]).resolve()):
                return True
        except OSError:
            pass
    return False


def apply_replacements(text, replacements):
    ordered = sorted(replacements, key=lambda item: (item[0], item[1]))
    for index in range(1, len(ordered)):
        if ordered[index][0] < ordered[index - 1][1]:
            raise InputError("Overlapping internal edit spans; no edits were applied")
    result = text
    for start, end, replacement in reversed(ordered):
        result = result[:start] + replacement + result[end:]
    return result


def validate_and_apply_plan(plan, source_closure, exact_candidates, near_candidates, entries, citations, manuscript_docs, library_docs, duplicate_keys, all_records, editable_text):
    errors = []
    warnings = []
    changes = []
    if not isinstance(plan, dict):
        return ["Plan root must be a JSON object"], warnings, changes, {}, editable_text
    if plan.get("source_closure") != source_closure:
        errors.append("Source closure mismatch: manuscript, library, and source IDs and SHA-256 hashes must exactly match the generated plan template.")
    if duplicate_keys:
        errors.append("Plan application is blocked while duplicate citation-key definitions exist; resolve their identity manually first.")
    candidates = {item["candidate_id"]: item for item in exact_candidates + near_candidates}
    decisions = plan.get("decisions", [])
    renames = plan.get("key_renames", [])
    if not isinstance(decisions, list) or not isinstance(renames, list):
        errors.append("decisions and key_renames must be arrays")
        return errors, warnings, changes, {}, editable_text
    key_index = {}
    for entry in entries:
        key_index.setdefault(entry["key"], []).append(entry)
    removed_to_survivor = {}
    removed = set()
    seen_decisions = set()
    for decision in decisions:
        if not isinstance(decision, dict):
            errors.append("Each duplicate decision must be an object")
            continue
        candidate_id = decision.get("candidate_id")
        if candidate_id in seen_decisions:
            errors.append("Duplicate decision for candidate %s" % candidate_id)
        seen_decisions.add(candidate_id)
        candidate = candidates.get(candidate_id)
        if not candidate:
            errors.append("Unknown or non-current candidate_id: %s" % candidate_id)
            continue
        action = decision.get("decision", "pending")
        if action in {"pending", "distinct", "manual_edit_outside_plan"}:
            continue
        if action != "merge":
            errors.append("Unsupported decision %r for %s" % (action, candidate_id))
            continue
        if candidate["kind"] == "near_duplicate":
            errors.append("Near-duplicate candidate %s cannot be merged by the CLI; inspect sources and make a manual, ledgered edit if identity is confirmed." % candidate_id)
            continue
        keys = set(candidate["keys"])
        if any(key_index[key][0]["synthetic_key"] for key in keys):
            errors.append("Merge %s involves a RIS record without a real ID; repair and review its citation key manually first" % candidate_id)
        survivor = decision.get("survivor_key")
        if survivor not in keys:
            errors.append("Survivor must be one candidate key for %s" % candidate_id)
            continue
        if not str(decision.get("rationale", "")).strip():
            errors.append("Merge %s requires a non-empty rationale" % candidate_id)
        evidence = decision.get("review_evidence")
        if not isinstance(evidence, list) or not evidence or not all(evidence_path_valid(item, all_records) for item in evidence):
            errors.append("Merge %s requires review_evidence objects with an input/source path, locator, and note" % candidate_id)
        if decision.get("metadata_choice", "survivor_only") != "survivor_only":
            errors.append("Only survivor_only metadata retention is supported for %s" % candidate_id)
        for key in keys - {survivor}:
            if key in removed_to_survivor and removed_to_survivor[key] != survivor:
                errors.append("Conflicting survivors for key %s" % key)
            removed_to_survivor[key] = survivor
            removed.add(key)
        changes.append({"action": "merge_records", "candidate_id": candidate_id, "before_keys": sorted(keys), "after_key": survivor, "metadata_choice": "survivor_only", "rationale": decision.get("rationale"), "review_evidence": evidence, "evidence": candidate["evidence"], "status": "validated_not_yet_applied"})
        if candidate["version_or_same_author_risk"].get("possible_preprint_formal_pair"):
            warnings.append("Candidate %s has preprint/formal-version risk; it is eligible only with the explicit merge decision and validated review evidence, never automatically." % candidate_id)
    for removed_key, survivor in removed_to_survivor.items():
        if survivor in removed:
            errors.append("Overlapping merge decisions remove survivor %s or form a merge cycle" % survivor)
    rename_map = {}
    rename_targets = {}
    for rename in renames:
        if not isinstance(rename, dict):
            errors.append("Each key rename must be an object")
            continue
        old, new = rename.get("from"), rename.get("to")
        if old not in key_index:
            errors.append("Rename source key does not exist: %s" % old)
            continue
        if old in removed:
            errors.append("Cannot rename removed key %s; rename its survivor instead" % old)
        if key_index[old][0]["synthetic_key"]:
            errors.append("Cannot rename parser-only key %s; add and review a real RIS ID manually" % old)
        if not isinstance(new, str) or not KEY_RE.match(new) or new == "*":
            errors.append("Unsafe or unsupported target key: %s" % new)
            continue
        if old == new:
            errors.append("Rename must change the key: %s" % old)
        if old in rename_map:
            errors.append("Duplicate rename source: %s" % old)
        if new in rename_targets:
            errors.append("Multiple rename sources target %s" % new)
        rename_map[old] = new
        rename_targets[new] = old
        if not str(rename.get("rationale", "")).strip():
            errors.append("Rename %s requires a non-empty rationale" % old)
        changes.append({"action": "rename_key", "before_key": old, "after_key": new, "rationale": rename.get("rationale"), "status": "validated_not_yet_applied"})
    for old, new in rename_map.items():
        if new in rename_map:
            errors.append("Chained/cyclic key renames are not supported: %s -> %s" % (old, new))
        if new in key_index and new not in removed:
            errors.append("Rename target %s would collide with an existing or surviving key" % new)
    final_mapping = {}
    for key in key_index:
        intermediate = removed_to_survivor.get(key, key)
        final_mapping[key] = rename_map.get(intermediate, intermediate)
    surviving_final = [final_mapping[key] for key in key_index if key not in removed]
    if len(surviving_final) != len(set(surviving_final)):
        errors.append("Before/after mapping collapses surviving keys beyond approved merges")
    numeric_rewrite_needed = any(item["kind"] == "numeric" and item.get("resolved_key") and final_mapping.get(item["resolved_key"], item["resolved_key"]) != item["resolved_key"] for item in citations)
    if numeric_rewrite_needed and not errors:
        errors.append("A proposed mapping changes numeric citation markers. The CLI will not rewrite numeric brackets; make synchronized numeric edits manually and re-audit.")
    if errors:
        return errors, warnings, [], final_mapping, editable_text
    manuscript_edits = {doc["id"]: [] for doc in manuscript_docs}
    library_edits = {doc["id"]: [] for doc in library_docs}
    for item in citations:
        old = item.get("resolved_key")
        new = final_mapping.get(old, old) if old else old
        if old and new != old:
            if item["kind"] == "numeric":
                continue
            loc = item["key_location"]
            manuscript_edits[item["location"]["id"]].append((loc["offset"], loc["end_offset"], new))
    for entry in entries:
        key = entry["key"]
        doc_id = entry["location"]["id"]
        if key in removed:
            library_edits[doc_id].append((entry["location"]["offset"], entry["location"]["end_offset"], ""))
        elif final_mapping.get(key, key) != key:
            loc = entry["key_location"]
            library_edits[doc_id].append((loc["offset"], loc["end_offset"], final_mapping[key]))
    try:
        for doc in manuscript_docs:
            editable_text[("manuscript", doc["id"])] = apply_replacements(editable_text[("manuscript", doc["id"])], manuscript_edits[doc["id"]])
        for doc in library_docs:
            editable_text[("library", doc["id"])] = apply_replacements(editable_text[("library", doc["id"])], library_edits[doc["id"]])
    except InputError as exc:
        return [str(exc)], warnings, [], final_mapping, output_texts(manuscript_docs, library_docs)
    for change in changes:
        change["status"] = "applied"
        if change["action"] == "merge_records":
            before_keys = set(change["before_keys"])
            affected = [item for item in citations if item.get("resolved_key") in before_keys and final_mapping.get(item["resolved_key"]) != item.get("resolved_key")]
            change["affected_citation_ids"] = [item["citation_id"] for item in affected]
            change["affected_citation_locations"] = [item["location"] for item in affected]
        elif change["action"] == "rename_key":
            old_key = change["before_key"]
            affected = [item for item in citations if (item.get("resolved_key") == old_key or removed_to_survivor.get(item.get("resolved_key")) == old_key) and final_mapping.get(item.get("resolved_key")) != item.get("resolved_key")]
            change["affected_citation_ids"] = [item["citation_id"] for item in affected]
            change["affected_citation_locations"] = [item["location"] for item in affected]
            change["library_key_location"] = key_index[old_key][0]["key_location"]
    if not changes:
        warnings.append("Plan validated but requested no merge or rename changes.")
    return [], warnings, changes, final_mapping, editable_text


def artifact_record(role, file_id, output_root, text, input_hash):
    relative = Path("editable") / role / Path(file_id)
    path = output_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return {"role": role, "input_id": file_id, "path": str(path), "input_sha256": input_hash, "output_sha256": sha256_bytes(text.encode("utf-8"))}


def make_report(audit, plan_validation):
    findings = audit["findings"]
    lines = ["# Manuscript–reference consistency audit", "", "- Case: `%s`" % audit["case_id"], "- Status: **%s**" % audit["status"], "- Citation evidence review: **%s**" % audit["citation_review_status"], "- Numeric brackets: **%s**" % audit["options"]["numeric_citations"], "- Online verification: **not performed**; local hashes and parsing do not prove existence, metadata accuracy, or claim support.", "", "## Coverage", "", "| Role | Files inventoried | Parsed | SHA-256 coverage |", "|---|---:|---:|---|"]
    for role in ("manuscript", "library", "sources"):
        coverage = audit["coverage"][role]
        lines.append("| %s | %d | %d | %d hashed |" % (role, coverage["files"], coverage["parsed_or_hashed"], coverage["hashed"]))
    lines.extend(["", "## Finding counts", "", "| Finding | Count |", "|---|---:|"])
    for key in ("unknown_keys", "unused_entries", "duplicate_key_definitions", "exact_doi_duplicates", "exact_normalized_title_duplicates", "near_duplicate_candidates", "missing_essential_metadata", "parse_issues"):
        value = findings[key]
        lines.append("| %s | %d |" % (key, len(value)))
    lines.extend(["", "Citation order status: **%s**." % findings["citation_order"]["status"], "", "## Locations requiring attention", ""])
    attention = findings["unknown_keys"] + findings["duplicate_key_definitions"] + findings["parse_issues"]
    if not attention:
        lines.append("No unknown-key, duplicate-definition, or parse-error location was found. Duplicate candidates and metadata warnings may still require review.")
    for item in attention:
        loc = item.get("location", {})
        lines.append("- `%s`: %s — %s" % (item.get("key", item.get("kind", "input")), item.get("reason", item.get("message", "review")), ("%s:%s:%s" % (loc.get("path", item.get("path", "?")), loc.get("line", "?"), loc.get("column", "?")))))
    lines.extend(["", "## Duplicate-review policy", "", "All candidate decisions start as `pending`. Exact DOI/title agreement is not automatic authority to merge. Near duplicates, preprint/formal versions, and same-author records require source review; near duplicates are never merged by plan application. Merges retain the survivor unchanged and remap key-based citations.", "", "## Plan validation", "", "```json", json.dumps(plan_validation, ensure_ascii=False, indent=2), "```", "", "## Limitations", "", "Only UTF-8 Markdown/text, LaTeX, BibTeX, and RIS are parsed. Other manuscript/library files are inventoried and flagged. Sources are hashed but their scientific content is not verified. Numeric brackets are ignored unless explicitly enabled and then accepted only in conservative prose-before-punctuation contexts. Offsets are Unicode character offsets after optional UTF-8 BOM removal. Review `citation-review.json` against actual sources; the CLI does not judge claim support.", ""])
    return "\n".join(lines)


def run(args):
    manuscript = Path(args.manuscript).resolve()
    library = Path(args.library).resolve()
    sources = Path(args.sources).resolve()
    output = Path(args.output).resolve()
    validate_layout(manuscript, library, sources, output)
    manuscript_records, manuscript_docs, manuscript_issues = text_inventory(manuscript, TEXT_EXTENSIONS, "manuscript")
    library_records, library_docs, library_issues = text_inventory(library, LIBRARY_EXTENSIONS, "library")
    source_records = source_inventory(sources)
    source_issues = [issue("input_error", "Source file was not hashed: %s" % record["id"], path=record.get("path")) for record in source_records if record.get("status") != "hashed"]
    entries = []
    parse_issues = manuscript_issues + library_issues + source_issues
    for doc in library_docs:
        parsed, issues = parse_ris(doc) if doc["format"] == "ris" else parse_bibtex(doc)
        entries.extend(parsed)
        parse_issues.extend(issues)
    citations = []
    ignored_numeric = 0
    for doc in manuscript_docs:
        found, ignored = scan_citations(doc, args.numeric_citations)
        citations.extend(found)
        ignored_numeric += ignored
    unknown, unused, key_index = resolve_citations(citations, entries)
    duplicate_keys = []
    for key, group in sorted(key_index.items()):
        if len(group) > 1:
            duplicate_keys.append({"key": key, "reason": "duplicate_key_definitions", "locations": [entry["location"] for entry in group]})
    exact_doi, exact_title, near = duplicate_candidates(entries)
    missing = missing_metadata(entries)
    ordering = order_diagnostics(citations, entries, key_index)
    ordering["file_order"] = [doc["id"] for doc in manuscript_docs]
    if len(manuscript_docs) > 1:
        ordering["cross_file_order_requires_confirmation"] = True
        ordering["cross_file_order_basis"] = "Lexical relative file ID order, then source offset; confirm against the actual project inclusion order."
    all_candidates = exact_doi + exact_title + near
    source_closure = closure(manuscript_records, library_records, source_records)
    all_records = manuscript_records + library_records + source_records
    merge_plan = {"schema_version": SCHEMA_VERSION, "case_id": args.case_id, "status": "pending_review", "source_closure": source_closure, "policy": {"auto_merge": False, "metadata_choice": "survivor_only", "review_evidence_required": True, "near_duplicate_plan_merge": False, "note": "Do not merge versions or same-author different papers without actual source review; no metadata is inferred or filled."}, "decisions": [candidate_template(candidate) for candidate in all_candidates], "key_renames": []}
    editable_text = output_texts(manuscript_docs, library_docs)
    merge_plan_output = merge_plan
    plan_validation = {"plan_supplied": bool(args.plan), "source_closure_valid": None, "key_mapping_safe": None, "applied": False, "errors": [], "warnings": [], "changes": [], "changed_key_mapping": {}}
    if args.plan:
        try:
            plan = json.loads(Path(args.plan).resolve().read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise InputError("Could not read plan as UTF-8 JSON: %s" % exc)
        errors, warnings, changes, final_mapping, editable_text = validate_and_apply_plan(plan, source_closure, exact_doi + exact_title, near, entries, citations, manuscript_docs, library_docs, duplicate_keys, all_records, editable_text)
        plan_validation.update({"source_closure_valid": plan.get("source_closure") == source_closure if isinstance(plan, dict) else False, "key_mapping_safe": bool(isinstance(plan, dict) and plan.get("source_closure") == source_closure) and not any("key" in error.lower() or "mapping" in error.lower() or "rename" in error.lower() for error in errors), "applied": not errors and bool(changes), "errors": errors, "warnings": warnings, "changes": changes, "changed_key_mapping": {key: value for key, value in final_mapping.items() if key != value}})
        if isinstance(plan, dict):
            plan["validation_status"] = "validation_failed" if errors else "validated"
            merge_plan_output = plan
    artifacts = []
    for role, records in (("manuscript", manuscript_records), ("library", library_records)):
        for record in records:
            key = (role, record["id"])
            if key in editable_text:
                artifacts.append(artifact_record(role, record["id"], output, editable_text[key], record["sha256"]))
    coverage = {}
    for role, records, parsed_count in (("manuscript", manuscript_records, len(manuscript_docs)), ("library", library_records, len(library_docs)), ("sources", source_records, sum(1 for item in source_records if item.get("sha256")))):
        coverage[role] = {"files": len(records), "parsed_or_hashed": parsed_count, "hashed": sum(1 for item in records if item.get("sha256")), "unsupported_or_unreadable": [item["id"] for item in records if item.get("status") not in {"parsed", "hashed"}]}
    blocking = bool(unknown or duplicate_keys or ordering.get("first_appearance_violations") or ordering.get("missing_numbers_1_through_max") or ordering.get("ambiguous_numeric_labels"))
    has_review = bool(citations or exact_doi or exact_title or near or missing or unused or ordering.get("cross_file_order_requires_confirmation"))
    status = "partial" if parse_issues else "attention" if blocking or plan_validation["errors"] else "review_required" if has_review else "complete"
    audit = {"schema_version": SCHEMA_VERSION, "case_id": args.case_id, "status": status, "citation_review_status": "unreviewed", "audit_basis": "Findings and citation locations describe the original input snapshot; editable_artifacts include any validated plan edits and must be re-audited.", "scope": "Offline manuscript/library syntax and consistency audit; claim support requires source review.", "online_verification": {"attempted": False, "performed": False, "note": "No network requests, DOI resolution, existence claims, or metadata verification."}, "options": {"numeric_citations": args.numeric_citations, "numeric_rule": "Opt-in; prose-adjacent bracketed positive integers before punctuation/end only."}, "input_inventory": {"manuscript": manuscript_records, "library": library_records, "sources": source_records}, "source_closure": source_closure, "coverage": coverage, "entries": entries, "citations": citations, "ignored_numeric_bracket_count": ignored_numeric, "findings": {"unknown_keys": unknown, "unused_entries": unused, "duplicate_key_definitions": duplicate_keys, "exact_doi_duplicates": exact_doi, "exact_normalized_title_duplicates": exact_title, "near_duplicate_candidates": near, "missing_essential_metadata": missing, "citation_order": ordering, "parse_issues": parse_issues}, "editable_artifacts": artifacts, "limitations": ["No source-content or online verification is performed.", "Unsupported/unreadable files reduce coverage and require other tools.", "Parsers are conservative and do not expand BibTeX string macros or render LaTeX.", "Claim contexts are heuristic excerpts, not support judgments.", "Near-duplicate similarity is a review signal, not identity proof."]}
    output.mkdir(parents=True, exist_ok=True)
    json_dump(output / "audit.json", audit)
    json_dump(output / "merge-review.json", merge_plan_output)
    citation_review = build_citation_review(citations, args.case_id, source_closure)
    json_dump(output / "citation-review.json", citation_review)
    ledger = {"schema_version": SCHEMA_VERSION, "case_id": args.case_id, "status": "validation_failed" if plan_validation["errors"] else "applied" if plan_validation["applied"] else "audit_only", "source_closure": source_closure, "validation": plan_validation, "changes": plan_validation["changes"], "claim_evidence_review_file": "citation-review.json", "claim_evidence_review_status": audit["citation_review_status"], "editable_artifacts": artifacts, "uncertainty": "No scientific claim or online metadata verification is implied. Re-audit edited outputs before final delivery."}
    json_dump(output / "change-ledger.json", ledger)
    json_dump(output / "plan-validation.json", plan_validation)
    (output / "report.md").write_text(make_report(audit, plan_validation), encoding="utf-8")
    if parse_issues or plan_validation["errors"]:
        return 2
    if blocking:
        return 1
    return 0


def parser():
    value = argparse.ArgumentParser(description="Audit manuscript citations against BibTeX/RIS without network access or third-party packages.")
    value.add_argument("--manuscript", required=True, help="UTF-8 Markdown/LaTeX/text file or directory")
    value.add_argument("--library", required=True, help="BibTeX/RIS file or directory")
    value.add_argument("--sources", required=True, help="Evidence source file or directory; all regular files are hashed")
    value.add_argument("--output", required=True, help="Separate output directory")
    value.add_argument("--plan", help="Edited merge-review.json to validate and optionally apply")
    value.add_argument("--numeric-citations", action="store_true", help="Opt in to conservative [1]-style numeric marker scanning")
    value.add_argument("--case-id", default="unassigned", help="Input identifier copied into outputs; no case is inferred")
    value.add_argument("--version", action="version", version="reference-consistency 1.0")
    return value


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return run(args)
    except InputError as exc:
        print("reference-consistency: %s" % exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("reference-consistency: output or file operation failed: %s" % exc, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
