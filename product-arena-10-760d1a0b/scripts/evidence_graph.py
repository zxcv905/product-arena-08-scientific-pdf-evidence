#!/usr/bin/env python3
"""Evidence-bound, agent-populated literature graphs using only the stdlib."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = "1.0"
MAX_QUOTE_CHARS = 500
ID_RE = re.compile(r"^(?:n|e|m|c|g|h):[a-z0-9][a-z0-9._:-]{0,127}$")
QUERY_ID_RE = re.compile(r"^q:[a-z0-9][a-z0-9._:-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PARAGRAPH_ID_KEYS = ("paragraph_id", "jats_paragraph_id")
PARAGRAPH_TEXT_KEYS = ("text", "paragraph_text", "plain_text", "text_content", "content")
PARAGRAPH_CONTAINERS = {"paragraphs", "body_paragraphs", "jats_paragraphs", "paragraph_objects"}
FILE_KEYS = {"path", "file", "file_path", "filename", "material_path", "material_file"}
ATTRIBUTIONS = {"author", "reviewed_report", "uncertain"}
STRENGTHS = {"direct", "indirect", "uncertain"}
CONFLICT_KINDS = {"alias_non_merge", "value_conflict", "claim_conflict", "condition_conflict", "other"}
GAP_STATUSES = {"not_reported", "uncertain", "missing_material", "unreadable_material"}
DEFAULT_NODE_TYPES = {
    "researcher": "A researcher or named research group explicitly reported in a source.",
    "material": "A material or chemical entity explicitly reported in a source.",
    "method": "A method, procedure, or analysis approach explicitly reported in a source.",
    "task": "A research task or evaluation task explicitly reported in a source.",
    "metric": "A measured or reported metric explicitly reported in a source.",
    "conclusion": "An author conclusion or reviewed claim, with attribution in its evidence.",
    "sample": "A specific physical or experimental sample; generic material identity is insufficient.",
    "model": "A specific model or model instance; generic method identity is insufficient.",
    "dataset": "A specific dataset or data split explicitly reported in a source.",
    "condition": "An experimental or computational condition explicitly reported in a source.",
    "result": "A source-specific result or value; never combine values from distinct conditions.",
    "other": "A declared scientific object not covered above; explain it in attributes.note.",
}
DEFAULT_PREDICATES = {
    "uses": "The subject explicitly uses the object under the stated conditions.",
    "compares": "The subject is explicitly compared with the object; orientation follows the text.",
    "outperforms": "The subject is explicitly reported to outperform the object for a stated metric/condition.",
    "supports": "The subject provides explicit support for the object claim or conclusion.",
    "contradicts": "The subject explicitly contradicts the object claim or conclusion.",
    "reports": "The subject source-specific entity explicitly reports the object result or conclusion.",
    "measures": "The subject explicitly measures the object metric or property.",
    "evaluates": "The subject is explicitly evaluated on or with the object.",
    "produces": "The subject explicitly produces the object result or output.",
    "has_condition": "The subject is explicitly qualified by the object condition.",
    "has_metric": "The subject explicitly has the object metric in the stated source-specific context.",
}


class InputError(Exception):
    """An expected material, graph, or query validation problem."""


class ReadWriteError(Exception):
    """A JSON decoding or filesystem problem."""


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise ReadWriteError(f"Cannot read {path}: {exc}") from exc
    return digest.hexdigest()


def read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise ReadWriteError(f"Malformed JSON in {path}: line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc
    except (OSError, UnicodeError) as exc:
        raise ReadWriteError(f"Cannot read UTF-8 JSON {path}: {exc}") from exc


def write_json(path: Path, value: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ReadWriteError(f"Cannot write UTF-8 JSON {path}: {exc}") from exc


def resolved(path_text: str) -> Path:
    try:
        return Path(path_text).expanduser().resolve()
    except OSError as exc:
        raise ReadWriteError(f"Cannot resolve path {path_text}: {exc}") from exc


def string_value(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def normalize_doi(value: Any) -> str | None:
    text = string_value(value)
    if text is None:
        return None
    text = text.lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip()


def json_child(path: str, key: Any) -> str:
    return f"{path}.{key}" if isinstance(key, str) else f"{path}[{key}]"


def paragraph_parts(obj: dict[str, Any], parent_key: str) -> tuple[str, str] | None:
    paragraph_id = next((string_value(obj.get(key)) for key in PARAGRAPH_ID_KEYS if string_value(obj.get(key))), None)
    if paragraph_id is None and parent_key in PARAGRAPH_CONTAINERS:
        paragraph_id = string_value(obj.get("id"))
    if paragraph_id is None:
        return None
    text = next((obj.get(key) for key in PARAGRAPH_TEXT_KEYS if isinstance(obj.get(key), str)), None)
    if text is None or not text.strip():
        return None
    return paragraph_id, text


def role_from_text(value: Any) -> str | None:
    text = string_value(value)
    if text:
        lowered = text.lower().replace("_", "-")
        if "secondary" in lowered:
            return "secondary"
        if "primary" in lowered:
            return "primary"
    return None


def infer_role_from_path(path: Path) -> str | None:
    lowered = path.name.lower()
    if lowered == "secondary-material.json" or lowered.startswith("secondary-"):
        return "secondary"
    if lowered == "primary-material.json" or lowered.startswith("primary-"):
        return "primary"
    return None


def metadata_from(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        return {}
    result: dict[str, Any] = {}
    for key in ("doi", "title", "authors"):
        if key in obj:
            result[key] = copy.deepcopy(obj[key])
    return result


def find_file_references(root: Any, base_dir: Path) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def visit(value: Any, path: str) -> None:
        if isinstance(value, dict):
            descriptor_source = string_value(value.get("source_id"))
            descriptor_role = role_from_text(value.get("role")) or role_from_text(value.get("paper_role"))
            for key, child in value.items():
                child_path = json_child(path, key)
                if isinstance(child, str) and (key in FILE_KEYS or child.endswith("-material.json")):
                    candidate = Path(child).expanduser()
                    if not candidate.is_absolute():
                        candidate = base_dir / candidate
                    try:
                        candidate = candidate.resolve()
                    except OSError:
                        candidate = candidate.absolute()
                    if candidate.suffix.lower() == ".json" and candidate.is_file():
                        marker = (str(candidate), path)
                        if marker not in seen:
                            seen.add(marker)
                            found.append({
                                "path": candidate,
                                "json_path": path,
                                "source_id": descriptor_source,
                                "role": descriptor_role,
                                "metadata": metadata_from(value),
                            })
                visit(child, child_path)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, f"{path}[{index}]")

    visit(root, "$")
    return found


def manifest_records(root: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    def visit(value: Any, path: str) -> None:
        if isinstance(value, dict):
            keys = set(value)
            looks_like_record = bool(keys & {"doi", "source_id"}) and bool(
                keys & {"authors", "license", "licence", "licenses", "path", "file", "sha256", "hashes", "source_hashes"}
            )
            if looks_like_record:
                records.append({"json_path": path, "record": copy.deepcopy(value)})
            for key, child in value.items():
                visit(child, json_child(path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, f"{path}[{index}]")

    visit(root, "$")
    return records


def collect_hashes(value: Any, inherited_path: str | None = None) -> list[dict[str, str]]:
    declarations: list[dict[str, str]] = []
    if isinstance(value, dict):
        local_path = next(
            (string_value(value.get(key)) for key in FILE_KEYS if string_value(value.get(key))),
            inherited_path,
        )
        for key, child in value.items():
            lowered = key.lower()
            if isinstance(child, str) and SHA256_RE.fullmatch(child.strip().lower()):
                if "sha256" in lowered or lowered in {"hash", "source_hash", "file_hash"}:
                    declarations.append({"algorithm": "sha256", "expected": child.strip().lower(), "path": local_path or "", "field": key})
                elif Path(key).suffix.lower() in {".json", ".xml", ".txt", ".md", ".pdf"}:
                    declarations.append({"algorithm": "sha256", "expected": child.strip().lower(), "path": key, "field": key})
            else:
                declarations.extend(collect_hashes(child, local_path))
    elif isinstance(value, list):
        for child in value:
            declarations.extend(collect_hashes(child, inherited_path))
    return declarations


def manifest_license(record: dict[str, Any]) -> Any:
    for key in ("license", "licence", "licenses", "license_id", "license_url", "license_text", "redistribution_license"):
        if key in record:
            return copy.deepcopy(record[key])
    return None


def build_material_index(material_path: Path) -> dict[str, Any]:
    material_path = material_path.resolve()
    root = read_json(material_path)
    base_dir = material_path.parent
    warnings: list[str] = []
    sources: dict[str, dict[str, Any]] = {}
    paragraphs: dict[tuple[str, str], dict[str, Any]] = {}

    def ensure_source(source_id: str, role: str | None, metadata: dict[str, Any], origin: str) -> None:
        record = sources.setdefault(source_id, {
            "source_id": source_id,
            "role": role or "unknown",
            "doi": None,
            "title": None,
            "authors": None,
            "files": [],
            "metadata_origins": [],
            "metadata_conflicts": [],
        })
        if role and record["role"] == "unknown":
            record["role"] = role
        elif role and record["role"] != role:
            record["metadata_conflicts"].append({"field": "role", "existing": record["role"], "new": role, "origin": origin})
        for key, value in metadata.items():
            if record.get(key) is None:
                record[key] = copy.deepcopy(value)
                record["metadata_origins"].append({"field": key, "origin": origin})
            elif record.get(key) != value:
                record["metadata_conflicts"].append({"field": key, "existing": record.get(key), "new": copy.deepcopy(value), "origin": origin})

    def add_paragraph(source_id: str, paragraph_id: str, text: str, file_path: Path, json_path: str) -> None:
        key = (source_id, paragraph_id)
        item = {
            "source_id": source_id,
            "paragraph_id": paragraph_id,
            "text": text,
            "paragraph_sha256": sha256_text(text),
            "file": str(file_path),
            "json_path": json_path,
        }
        previous = paragraphs.get(key)
        if previous is None:
            paragraphs[key] = item
        elif previous["text"] != text:
            raise InputError(
                f"Paragraph {source_id}/{paragraph_id} has conflicting text at "
                f"{previous['file']}{previous['json_path']} and {file_path}{json_path}."
            )

    def walk_paragraphs(
        value: Any,
        file_path: Path,
        json_path: str = "$",
        parent_key: str = "",
        source_context: str | None = None,
        role_context: str | None = None,
    ) -> None:
        if isinstance(value, dict):
            explicit_source = string_value(value.get("source_id"))
            own_role = role_from_text(value.get("role")) or role_from_text(value.get("paper_role")) or role_from_text(parent_key)
            role = own_role or role_context
            if own_role and source_context and not explicit_source:
                source_context = None
            source_id = explicit_source or source_context
            if source_id is None and role:
                source_id = role
            parts = paragraph_parts(value, parent_key)
            if parts:
                if source_id is None:
                    raise InputError(f"Paragraph at {file_path}{json_path} lacks an explicit paper source context.")
                ensure_source(source_id, role, {}, f"{file_path}{json_path}")
                add_paragraph(source_id, parts[0], parts[1], file_path, json_path)
                return
            if source_id and (explicit_source or own_role):
                ensure_source(source_id, role, metadata_from(value), f"{file_path}{json_path}")
            for key, child in value.items():
                child_source = source_id
                child_role = role
                key_role = role_from_text(key)
                if key_role and key_role != role:
                    child_role = key_role
                    if not explicit_source:
                        child_source = None
                walk_paragraphs(child, file_path, json_child(json_path, key), key, child_source, child_role)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk_paragraphs(child, file_path, f"{json_path}[{index}]", parent_key, source_context, role_context)

    references = find_file_references(root, base_dir)
    known = []
    for name in ("primary-material.json", "secondary-material.json"):
        candidate = (base_dir / name).resolve()
        if candidate.is_file() and candidate != material_path:
            known.append({"path": candidate, "json_path": "$sibling", "source_id": None, "role": infer_role_from_path(candidate), "metadata": {}})
    by_path_and_origin = {(str(item["path"]), item["json_path"]): item for item in references + known}
    references = list(by_path_and_origin.values())

    root_source = string_value(root.get("source_id")) if isinstance(root, dict) else None
    root_metadata = metadata_from(root)
    if not references:
        initial_role = infer_role_from_path(material_path) or "primary"
        initial_source = root_source or initial_role
        ensure_source(initial_source, initial_role, root_metadata, f"{material_path}$")
        walk_paragraphs(root, material_path, source_context=initial_source, role_context=initial_role)

    for reference in sorted(references, key=lambda item: (str(item["path"]), item["json_path"])):
        file_path: Path = reference["path"]
        file_root = read_json(file_path)
        role = infer_role_from_path(file_path) or reference.get("role")
        file_source = string_value(file_root.get("source_id")) if isinstance(file_root, dict) else None
        descriptor_source = reference.get("source_id")
        if file_source and descriptor_source and file_source != descriptor_source:
            raise InputError(f"Conflicting source_id values for {file_path}: {file_source!r} versus {descriptor_source!r}.")
        # Root metadata is a primary-paper fallback only. It is never applied to secondary.
        inherited_primary_source = root_source if role == "primary" else None
        source_id = file_source or descriptor_source or inherited_primary_source or role
        if source_id is None:
            raise InputError(f"Cannot determine source_id for {file_path}; add an explicit per-paper source_id in the input index.")
        metadata = metadata_from(file_root)
        for key, value in reference.get("metadata", {}).items():
            metadata.setdefault(key, value)
        if role == "primary":
            for key, value in root_metadata.items():
                metadata.setdefault(key, value)
        ensure_source(source_id, role, metadata, f"{file_path}$")
        if str(file_path) not in sources[source_id]["files"]:
            sources[source_id]["files"].append(str(file_path))
        walk_paragraphs(file_root, file_path, source_context=source_id, role_context=role)

    roles: dict[str, set[str]] = {}
    for source_id, source in sources.items():
        roles.setdefault(source["role"], set()).add(source_id)
    for role, source_ids in roles.items():
        if role in {"primary", "secondary"} and len(source_ids) > 1:
            raise InputError(f"Multiple source IDs were assigned the {role} role: {sorted(source_ids)}.")
    primary_ids = sorted(roles.get("primary", set()))
    secondary_ids = sorted(roles.get("secondary", set()))
    if primary_ids and secondary_ids and set(primary_ids) == set(secondary_ids):
        raise InputError("Primary and secondary paper resolved to the same source_id.")
    if len(sources) != 2:
        raise InputError(f"Expected exactly two independent paper sources; resolved {len(sources)}: {sorted(sources)}.")
    empty_sources = sorted(
        source_id for source_id in sources
        if not any(paragraph_source == source_id for paragraph_source, _ in paragraphs)
    )
    if empty_sources:
        raise InputError(f"Paper sources have no literal paragraph objects: {empty_sources}.")
    doi_owners: dict[str, str] = {}
    for source_id, source in sorted(sources.items()):
        doi = normalize_doi(source.get("doi"))
        if doi and doi in doi_owners:
            raise InputError(f"Sources {doi_owners[doi]} and {source_id} share DOI {doi}; independent papers cannot be inferred from duplicate formats.")
        if doi:
            doi_owners[doi] = source_id

    manifest_path = (base_dir / "corpus-manifest.json").resolve()
    manifest_root: Any = None
    records: list[dict[str, Any]] = []
    if manifest_path.is_file():
        manifest_root = read_json(manifest_path)
        records = manifest_records(manifest_root)
    else:
        warnings.append(f"Optional manifest not found at {manifest_path}; licenses and declared source hashes remain unverified.")

    used_manifest_records: set[int] = set()
    hash_checks: list[dict[str, Any]] = []
    for source_id, source in sorted(sources.items()):
        matches: list[tuple[int, dict[str, Any]]] = []
        for index, item in enumerate(records):
            record = item["record"]
            record_source = string_value(record.get("source_id"))
            record_doi = normalize_doi(record.get("doi"))
            source_doi = normalize_doi(source.get("doi"))
            source_match = record_source == source_id if record_source else False
            doi_match = bool(record_doi and source_doi and record_doi == source_doi)
            path_match = False
            for key in FILE_KEYS:
                value = string_value(record.get(key))
                if value:
                    candidate = Path(value).expanduser()
                    if not candidate.is_absolute():
                        candidate = manifest_path.parent / candidate
                    try:
                        path_match = str(candidate.resolve()) in source["files"]
                    except OSError:
                        path_match = False
                    if path_match:
                        break
            if source_match or doi_match or path_match:
                matches.append((index, item))
        if len(matches) > 1:
            # Identical nested records can occur; ambiguous distinct metadata is not guessed away.
            fingerprints = {hashlib.sha256(canonical_bytes(item["record"])).hexdigest() for _, item in matches}
            if len(fingerprints) > 1:
                raise InputError(f"Multiple distinct corpus-manifest records match source {source_id}; refusing to choose by similarity.")
        if matches:
            match_index, matched = matches[0]
            used_manifest_records.add(match_index)
            record = matched["record"]
            source["manifest_json_path"] = matched["json_path"]
            source["manifest_doi"] = copy.deepcopy(record.get("doi"))
            source["manifest_authors"] = copy.deepcopy(record.get("authors"))
            source["manifest_license"] = manifest_license(record)
            declarations = collect_hashes(record)
            source["manifest_hashes"] = declarations
            missing = []
            if not string_value(record.get("doi")):
                missing.append("doi")
            if not record.get("authors"):
                missing.append("authors")
            if source["manifest_license"] is None:
                missing.append("license")
            if not declarations:
                missing.append("source_hash")
            source["manifest_missing_fields"] = missing
            if missing:
                warnings.append(f"Manifest record for {source_id} lacks recognized fields: {', '.join(missing)}.")
            for declaration in declarations:
                check = {"source_id": source_id, **declaration, "status": "unverified"}
                target_text = declaration.get("path")
                if target_text:
                    target = Path(target_text).expanduser()
                    if not target.is_absolute():
                        target = manifest_path.parent / target
                    if target.is_file():
                        actual = sha256_file(target)
                        check["actual"] = actual
                        check["resolved_path"] = str(target.resolve())
                        check["status"] = "verified" if actual == declaration["expected"] else "mismatch"
                    else:
                        check["reason"] = "Declared hash target is not an existing file relative to corpus-manifest.json."
                else:
                    check["reason"] = "Hash has no explicit file target; no content hash was inferred."
                hash_checks.append(check)
                if check["status"] == "mismatch":
                    raise InputError(f"SHA-256 mismatch for source {source_id}, declared target {target_text}: {declaration['expected']} != {check['actual']}.")
        else:
            source["manifest_json_path"] = None
            source["manifest_doi"] = None
            source["manifest_authors"] = None
            source["manifest_license"] = None
            source["manifest_hashes"] = []
            source["manifest_missing_fields"] = ["record"]
            warnings.append(f"No exact source_id, DOI, or path match in corpus-manifest.json for {source_id}.")

    if not paragraphs:
        raise InputError("No paragraph objects found. Paragraphs require paragraph_id/jats_paragraph_id (or id inside a paragraphs array) and literal text; no text was split or inferred.")
    for source_id, source in sources.items():
        source["paragraph_count"] = sum(1 for source_key, _ in paragraphs if source_key == source_id)
        source["files"] = sorted(set(source["files"]))
        source["manifest_status"] = "matched" if source.get("manifest_json_path") else "unmatched"
    paragraph_list = [paragraphs[key] for key in sorted(paragraphs)]
    fingerprint_payload = [
        {"source_id": item["source_id"], "paragraph_id": item["paragraph_id"], "text": item["text"]}
        for item in paragraph_list
    ]
    index = {
        "schema_version": SCHEMA_VERSION,
        "material_path": str(material_path),
        "material_sha256": sha256_file(material_path),
        "paragraph_index_sha256": sha256_text(canonical_bytes(fingerprint_payload).decode("utf-8")),
        "manifest_path": str(manifest_path) if manifest_root is not None else None,
        "manifest_sha256": sha256_file(manifest_path) if manifest_root is not None else None,
        "sources": [sources[key] for key in sorted(sources)],
        "paragraphs": paragraph_list,
        "hash_checks": sorted(hash_checks, key=lambda item: (item["source_id"], item.get("path", ""), item["field"])),
        "warnings": sorted(warnings),
        "indexing_rules": {
            "paragraphs": "Only literal paragraph objects are indexed; strings are not split and facts are not extracted.",
            "metadata": "Root DOI/title/authors are fallbacks for primary only, never for secondary.",
            "positions": "paragraph_id values are organizer/JATS identifiers, never PDF page numbers.",
            "quotes": "Evidence uses exact UTF-8 substring containment and SHA-256 of the exact quote and paragraph.",
        },
    }
    return index


def source_catalog(index: dict[str, Any]) -> list[dict[str, Any]]:
    return copy.deepcopy(index["sources"])


def predicate_declaration(definition: str) -> dict[str, Any]:
    return {
        "definition": definition,
        "direction": "subject_to_object",
        "subject_types": sorted(DEFAULT_NODE_TYPES),
        "object_types": sorted(DEFAULT_NODE_TYPES),
    }


def empty_graph(index: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "graph_id": "evidence-graph",
        "material": {
            "path": index["material_path"],
            "sha256": index["material_sha256"],
            "paragraph_index_sha256": index["paragraph_index_sha256"],
        },
        "sources": source_catalog(index),
        "node_types": copy.deepcopy(DEFAULT_NODE_TYPES),
        "predicates": {key: predicate_declaration(value) for key, value in DEFAULT_PREDICATES.items()},
        "nodes": [],
        "edges": [],
        "alias_merges": [],
        "conflicts": [],
        "gaps": [],
        "change_log": [{
            "id": "h:init",
            "action": "init",
            "target_ids": [],
            "description": "Initialized an empty editable graph; the agent must read the papers and populate it manually.",
        }],
    }


def paragraph_lookup(index: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(item["source_id"], item["paragraph_id"]): item for item in index["paragraphs"]}


def validate_evidence(
    evidence: Any,
    owner: str,
    lookup: dict[tuple[str, str], dict[str, Any]],
    source_ids: set[str],
    errors: list[str],
    required: bool = True,
) -> None:
    if not isinstance(evidence, list) or (required and not evidence):
        errors.append(f"{owner}: evidence must be a {'non-empty ' if required else ''}list.")
        return
    for position, item in enumerate(evidence):
        label = f"{owner}.evidence[{position}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: must be an object.")
            continue
        source_id = string_value(item.get("source_id"))
        paragraph_id = string_value(item.get("paragraph_id"))
        quote = item.get("quote")
        if source_id not in source_ids:
            errors.append(f"{label}: unknown or missing source_id {source_id!r}.")
        paragraph = lookup.get((source_id, paragraph_id))
        if paragraph is None:
            errors.append(f"{label}: source_id/paragraph_id pair {source_id!r}/{paragraph_id!r} is not in the material index.")
            continue
        if not isinstance(quote, str) or not quote.strip():
            errors.append(f"{label}: quote must be a non-empty exact substring.")
        elif len(quote) > MAX_QUOTE_CHARS:
            errors.append(f"{label}: quote exceeds {MAX_QUOTE_CHARS} characters; select a shorter verbatim passage.")
        elif quote not in paragraph["text"]:
            errors.append(f"{label}: quote is not an exact substring of {source_id}/{paragraph_id}.")
        expected_paragraph_hash = paragraph["paragraph_sha256"]
        if item.get("paragraph_sha256") != expected_paragraph_hash:
            errors.append(f"{label}: paragraph_sha256 does not match the indexed paragraph.")
        if isinstance(quote, str):
            expected_quote_hash = sha256_text(quote)
            if item.get("quote_sha256") != expected_quote_hash:
                errors.append(f"{label}: quote_sha256 does not match SHA-256 of the exact quote.")
        if item.get("attribution") not in ATTRIBUTIONS:
            errors.append(f"{label}: attribution must be one of {sorted(ATTRIBUTIONS)}.")
        if item.get("strength") not in STRENGTHS:
            errors.append(f"{label}: strength must be one of {sorted(STRENGTHS)}.")


def validate_record_ids(records: Any, prefix: str, collection: str, errors: list[str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(records, list):
        errors.append(f"{collection} must be a list.")
        return result
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append(f"{collection}[{index}] must be an object.")
            continue
        record_id = record.get("id")
        if not isinstance(record_id, str) or not ID_RE.fullmatch(record_id) or not record_id.startswith(prefix + ":"):
            errors.append(f"{collection}[{index}]: invalid stable ID {record_id!r}; expected {prefix}: lowercase slug.")
            continue
        if record_id in result:
            errors.append(f"{collection}: duplicate ID {record_id}.")
        else:
            result[record_id] = record
    return result


def validate_graph(graph: Any, index: dict[str, Any], previous_graph: Any = None) -> dict[str, Any]:
    errors: list[str] = []
    warnings = list(index.get("warnings", []))
    if not isinstance(graph, dict):
        return {"valid": False, "errors": ["Graph root must be an object."], "warnings": warnings, "counts": {}}
    if graph.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION!r}.")
    if not string_value(graph.get("graph_id")):
        errors.append("graph_id must be a non-empty string.")
    material = graph.get("material")
    if not isinstance(material, dict):
        errors.append("material must be an object containing source and paragraph-index hashes.")
    else:
        if material.get("sha256") != index["material_sha256"]:
            errors.append("material.sha256 does not match the current material.json; do not silently switch inputs.")
        if material.get("paragraph_index_sha256") != index["paragraph_index_sha256"]:
            errors.append("material.paragraph_index_sha256 does not match current paragraph objects.")
    indexed_sources = {item["source_id"]: item for item in index["sources"]}
    source_ids = set(indexed_sources)
    graph_sources = graph.get("sources")
    if not isinstance(graph_sources, list):
        errors.append("sources must be a list copied from the material index.")
    else:
        graph_source_map = {item.get("source_id"): item for item in graph_sources if isinstance(item, dict)}
        if set(graph_source_map) != source_ids:
            errors.append(f"sources IDs {sorted(graph_source_map)} do not exactly match material sources {sorted(source_ids)}.")
        for source_id in sorted(source_ids & set(graph_source_map)):
            for field in ("role", "doi", "title", "authors"):
                if graph_source_map[source_id].get(field) != indexed_sources[source_id].get(field):
                    errors.append(f"Source {source_id} field {field} differs from its per-paper indexed metadata; root metadata must not leak across papers.")
    node_types = graph.get("node_types")
    if not isinstance(node_types, dict) or not node_types:
        errors.append("node_types must be a non-empty mapping of type names to definitions.")
        node_types = {}
    for type_name, definition in node_types.items():
        if not isinstance(type_name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", type_name) or not string_value(definition):
            errors.append(f"Invalid node type declaration {type_name!r}; names are lowercase snake_case and definitions are non-empty strings.")
    predicates = graph.get("predicates")
    if not isinstance(predicates, dict) or not predicates:
        errors.append("predicates must be a non-empty mapping with explicit direction and endpoint types.")
        predicates = {}
    for name, declaration in predicates.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) or not isinstance(declaration, dict):
            errors.append(f"Invalid predicate declaration {name!r}.")
            continue
        if declaration.get("direction") != "subject_to_object":
            errors.append(f"Predicate {name}: direction must be 'subject_to_object'; reverse the endpoints for the reverse claim.")
        if not string_value(declaration.get("definition")):
            errors.append(f"Predicate {name}: definition is required.")
        for key in ("subject_types", "object_types"):
            allowed = declaration.get(key)
            if not isinstance(allowed, list) or not allowed or any(item not in node_types for item in allowed):
                errors.append(f"Predicate {name}.{key}: must be a non-empty list of declared node types.")
    lookup = paragraph_lookup(index)
    nodes = validate_record_ids(graph.get("nodes"), "n", "nodes", errors)
    edges = validate_record_ids(graph.get("edges"), "e", "edges", errors)
    merges = validate_record_ids(graph.get("alias_merges"), "m", "alias_merges", errors)
    conflicts = validate_record_ids(graph.get("conflicts"), "c", "conflicts", errors)
    gaps = validate_record_ids(graph.get("gaps"), "g", "gaps", errors)
    changes = validate_record_ids(graph.get("change_log"), "h", "change_log", errors)
    all_ids: dict[str, str] = {}
    for collection, records in (("nodes", nodes), ("edges", edges), ("alias_merges", merges), ("conflicts", conflicts), ("gaps", gaps), ("change_log", changes)):
        for record_id in records:
            if record_id in all_ids:
                errors.append(f"ID {record_id} is reused in {all_ids[record_id]} and {collection}.")
            all_ids[record_id] = collection
    for node_id, node in nodes.items():
        if node.get("type") not in node_types:
            errors.append(f"Node {node_id}: undeclared type {node.get('type')!r}.")
        if not string_value(node.get("label")):
            errors.append(f"Node {node_id}: label is required.")
        aliases = node.get("aliases")
        if not isinstance(aliases, list) or any(not string_value(alias) for alias in aliases):
            errors.append(f"Node {node_id}: aliases must be a list of non-empty strings; aliases never trigger automatic merging.")
        if not isinstance(node.get("attributes", {}), dict):
            errors.append(f"Node {node_id}: attributes must be an object when present.")
        merged_into = node.get("merged_into")
        if merged_into is not None and merged_into not in nodes:
            errors.append(f"Node {node_id}: merged_into references missing node {merged_into!r}.")
        if merged_into == node_id:
            errors.append(f"Node {node_id}: cannot merge into itself.")
        validate_evidence(node.get("evidence"), f"node {node_id}", lookup, source_ids, errors)
    for edge_id, edge in edges.items():
        predicate = edge.get("predicate")
        if predicate not in predicates:
            errors.append(f"Edge {edge_id}: undeclared predicate {predicate!r}.")
        if edge.get("type") != predicate:
            errors.append(f"Edge {edge_id}: type must equal its declared predicate.")
        subject = edge.get("subject")
        object_id = edge.get("object")
        if subject not in nodes:
            errors.append(f"Edge {edge_id}: missing subject endpoint {subject!r}.")
        if object_id not in nodes:
            errors.append(f"Edge {edge_id}: missing object endpoint {object_id!r}.")
        if edge.get("direction") != "subject_to_object":
            errors.append(f"Edge {edge_id}: direction must be 'subject_to_object'.")
        if predicate in predicates and isinstance(predicates[predicate], dict):
            declaration = predicates[predicate]
            if declaration.get("direction") != edge.get("direction"):
                errors.append(f"Edge {edge_id}: direction differs from predicate declaration.")
            if subject in nodes and nodes[subject].get("type") not in declaration.get("subject_types", []):
                errors.append(f"Edge {edge_id}: subject type is not allowed by predicate {predicate}.")
            if object_id in nodes and nodes[object_id].get("type") not in declaration.get("object_types", []):
                errors.append(f"Edge {edge_id}: object type is not allowed by predicate {predicate}.")
        conditions = edge.get("conditions")
        if not isinstance(conditions, list) or any(condition not in nodes for condition in conditions):
            errors.append(f"Edge {edge_id}: conditions must be a list of existing condition-node IDs (or an empty list).")
        elif any(nodes[condition].get("type") != "condition" for condition in conditions):
            errors.append(f"Edge {edge_id}: every conditions entry must reference a node of type 'condition'.")
        validate_evidence(edge.get("evidence"), f"edge {edge_id}", lookup, source_ids, errors)
    accepted_pairs: set[frozenset[str]] = set()
    for merge_id, merge in merges.items():
        canonical = merge.get("canonical_node_id")
        alias = merge.get("alias_node_id")
        if canonical not in nodes or alias not in nodes or canonical == alias:
            errors.append(f"Alias merge {merge_id}: canonical_node_id and alias_node_id must be distinct existing nodes.")
            continue
        if nodes[canonical].get("type") != nodes[alias].get("type"):
            errors.append(f"Alias merge {merge_id}: nodes have different declared types.")
        if nodes[alias].get("merged_into") != canonical:
            errors.append(f"Alias merge {merge_id}: alias node must retain its ID and set merged_into to {canonical}.")
        if nodes[canonical].get("merged_into") is not None:
            errors.append(f"Alias merge {merge_id}: canonical node must not itself be merged_into another node; avoid chains.")
        if not string_value(merge.get("rationale")):
            errors.append(f"Alias merge {merge_id}: a human-readable rationale is required.")
        validate_evidence(merge.get("evidence"), f"alias merge {merge_id}", lookup, source_ids, errors)
        node_sources = {item["source_id"] for node in (nodes[canonical], nodes[alias]) for item in node.get("evidence", []) if isinstance(item, dict)}
        merge_sources = {item.get("source_id") for item in merge.get("evidence", []) if isinstance(item, dict)}
        if len(node_sources) > 1 and not node_sources.issubset(merge_sources):
            errors.append(f"Alias merge {merge_id}: cross-paper merge evidence must cover every source of both nodes; co-occurrence is insufficient.")
        accepted_pairs.add(frozenset((canonical, alias)))
    for node_id, node in nodes.items():
        merged_into = node.get("merged_into")
        if merged_into is not None and not any(
            merge.get("alias_node_id") == node_id and merge.get("canonical_node_id") == merged_into
            for merge in merges.values()
        ):
            errors.append(f"Node {node_id}: merged_into lacks a matching alias_merges record with evidence.")
    for conflict_id, conflict in conflicts.items():
        if conflict.get("kind") not in CONFLICT_KINDS:
            errors.append(f"Conflict {conflict_id}: kind must be one of {sorted(CONFLICT_KINDS)}.")
        node_ids = conflict.get("node_ids", [])
        edge_ids = conflict.get("edge_ids", [])
        if not isinstance(node_ids, list) or not isinstance(edge_ids, list) or (not node_ids and not edge_ids):
            errors.append(f"Conflict {conflict_id}: provide node_ids and/or edge_ids identifying the unresolved objects.")
        elif any(item not in nodes for item in node_ids) or any(item not in edges for item in edge_ids):
            errors.append(f"Conflict {conflict_id}: referenced node or edge does not exist.")
        if conflict.get("kind") == "alias_non_merge":
            if len(set(node_ids)) < 2:
                errors.append(f"Conflict {conflict_id}: alias_non_merge requires at least two distinct node IDs.")
            for left in node_ids:
                for right in node_ids:
                    if left < right and frozenset((left, right)) in accepted_pairs:
                        errors.append(f"Conflict {conflict_id}: accepted alias merge contradicts non-merge for {left} and {right}.")
        if not string_value(conflict.get("description")) or not string_value(conflict.get("status")):
            errors.append(f"Conflict {conflict_id}: description and status are required; conflicts are not silently resolved.")
        validate_evidence(conflict.get("evidence"), f"conflict {conflict_id}", lookup, source_ids, errors)
    for gap_id, gap in gaps.items():
        if gap.get("status") not in GAP_STATUSES:
            errors.append(f"Gap {gap_id}: status must be one of {sorted(GAP_STATUSES)}.")
        if not string_value(gap.get("description")):
            errors.append(f"Gap {gap_id}: description is required.")
        gap_sources = gap.get("source_ids")
        if not isinstance(gap_sources, list) or any(source not in source_ids for source in gap_sources):
            errors.append(f"Gap {gap_id}: source_ids must contain only indexed sources.")
        validate_evidence(gap.get("evidence", []), f"gap {gap_id}", lookup, source_ids, errors, required=False)
    for change_id, change in changes.items():
        if not string_value(change.get("action")) or not string_value(change.get("description")):
            errors.append(f"Change record {change_id}: action and description are required.")
        targets = change.get("target_ids", [])
        if not isinstance(targets, list) or any(not isinstance(target, str) for target in targets):
            errors.append(f"Change record {change_id}: target_ids must be a list of strings.")
    if isinstance(previous_graph, dict):
        old_nodes = {item.get("id"): item for item in previous_graph.get("nodes", []) if isinstance(item, dict)}
        old_edges = {item.get("id"): item for item in previous_graph.get("edges", []) if isinstance(item, dict)}
        for node_id, old in old_nodes.items():
            new = nodes.get(node_id)
            if new is None:
                errors.append(f"Incremental update removed prior node {node_id}; retain stable identities.")
            elif new.get("type") != old.get("type"):
                errors.append(f"Incremental update changed type of prior node {node_id}; create a new node and conflict record instead.")
            else:
                old_evidence = [canonical_bytes(item).decode("utf-8") for item in old.get("evidence", [])]
                new_evidence = [canonical_bytes(item).decode("utf-8") for item in new.get("evidence", [])]
                if any(item not in new_evidence for item in old_evidence):
                    errors.append(f"Incremental update removed or altered evidence on prior node {node_id}.")
        for edge_id, old in old_edges.items():
            new = edges.get(edge_id)
            if new is None:
                errors.append(f"Incremental update removed prior edge {edge_id}; retain stable identities.")
            elif any(new.get(key) != old.get(key) for key in ("type", "predicate", "subject", "object", "direction")):
                errors.append(f"Incremental update changed identity/direction of prior edge {edge_id}; add a new edge and conflict instead.")
            else:
                old_evidence = [canonical_bytes(item).decode("utf-8") for item in old.get("evidence", [])]
                new_evidence = [canonical_bytes(item).decode("utf-8") for item in new.get("evidence", [])]
                if any(item not in new_evidence for item in old_evidence):
                    errors.append(f"Incremental update removed or altered evidence on prior edge {edge_id}.")
        for collection, current in (("alias_merges", merges), ("conflicts", conflicts), ("gaps", gaps), ("change_log", changes)):
            old_records = {item.get("id") for item in previous_graph.get(collection, []) if isinstance(item, dict)}
            missing = old_records - set(current)
            if missing:
                errors.append(f"Incremental update removed prior {collection} IDs: {sorted(missing)}.")
    evidence_sources = {
        item.get("source_id")
        for record in list(nodes.values()) + list(edges.values())
        for item in record.get("evidence", [])
        if isinstance(item, dict)
    }
    missing_coverage = sorted(source_ids - evidence_sources)
    if missing_coverage and (nodes or edges):
        warnings.append(f"Populated graph has no substantive node/edge evidence from sources: {missing_coverage}; both papers must remain represented.")
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "sources": len(source_ids),
            "paragraphs": len(index["paragraphs"]),
            "nodes": len(nodes),
            "edges": len(edges),
            "alias_merges": len(merges),
            "conflicts": len(conflicts),
            "gaps": len(gaps),
            "change_records": len(changes),
        },
        "source_coverage": sorted(evidence_sources),
        "missing_source_coverage": missing_coverage,
        "material_sha256": index["material_sha256"],
        "paragraph_index_sha256": index["paragraph_index_sha256"],
    }


def evidence_item(index: dict[str, Any], source_id: str, paragraph_id: str, quote: str, attribution: str, strength: str) -> dict[str, Any]:
    paragraph = paragraph_lookup(index).get((source_id, paragraph_id))
    if paragraph is None:
        raise InputError(f"Unknown source_id/paragraph_id pair: {source_id!r}/{paragraph_id!r}.")
    if not quote.strip() or len(quote) > MAX_QUOTE_CHARS or quote not in paragraph["text"]:
        raise InputError(f"Quote must be a non-empty exact substring of at most {MAX_QUOTE_CHARS} characters from the selected paragraph.")
    if attribution not in ATTRIBUTIONS or strength not in STRENGTHS:
        raise InputError(f"attribution must be one of {sorted(ATTRIBUTIONS)} and strength one of {sorted(STRENGTHS)}.")
    return {
        "source_id": source_id,
        "paragraph_id": paragraph_id,
        "quote": quote,
        "paragraph_sha256": paragraph["paragraph_sha256"],
        "quote_sha256": sha256_text(quote),
        "attribution": attribution,
        "strength": strength,
    }


def sorted_records(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((copy.deepcopy(record) for record in records), key=lambda record: record.get("id", ""))


def query_base(graph: dict[str, Any], query: dict[str, Any], position: int) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "query_number": position,
        "query_id": query["id"],
        "query": copy.deepcopy(query),
        "graph_id": graph["graph_id"],
        "status": "empty",
        "uncertainties": [],
        "subgraph": {"nodes": [], "edges": []},
        "evidence": [],
        "alias_merges": [],
        "conflicts": [],
    }


def selected_result(
    base: dict[str, Any],
    graph: dict[str, Any],
    node_ids: set[str],
    edge_ids: set[str],
    extra_uncertainties: list[str] | None = None,
) -> dict[str, Any]:
    nodes = {item["id"]: item for item in graph["nodes"]}
    edges = {item["id"]: item for item in graph["edges"]}
    node_ids &= set(nodes)
    edge_ids &= set(edges)
    for edge_id in list(edge_ids):
        node_ids.add(edges[edge_id]["subject"])
        node_ids.add(edges[edge_id]["object"])
    base["subgraph"] = {
        "nodes": sorted_records(nodes[node_id] for node_id in node_ids),
        "edges": sorted_records(edges[edge_id] for edge_id in edge_ids),
    }
    ledger = []
    for owner_kind, records in (("node", base["subgraph"]["nodes"]), ("edge", base["subgraph"]["edges"])):
        for record in records:
            for item in record.get("evidence", []):
                ledger.append({"owner_kind": owner_kind, "owner_id": record["id"], **copy.deepcopy(item)})
    base["evidence"] = sorted(ledger, key=lambda item: (item["owner_kind"], item["owner_id"], item["source_id"], item["paragraph_id"], item["quote"]))
    base["alias_merges"] = sorted_records(
        item for item in graph.get("alias_merges", [])
        if item.get("canonical_node_id") in node_ids or item.get("alias_node_id") in node_ids
    )
    base["conflicts"] = sorted_records(
        item for item in graph.get("conflicts", [])
        if set(item.get("node_ids", [])) & node_ids or set(item.get("edge_ids", [])) & edge_ids
    )
    uncertainties = list(extra_uncertainties or [])
    if base["conflicts"]:
        uncertainties.append("The returned subgraph touches an explicit conflict/non-merge record; do not collapse or reconcile it implicitly.")
    if any(item.get("strength") == "uncertain" or item.get("attribution") == "uncertain" for item in base["evidence"]):
        uncertainties.append("Some returned evidence has uncertain strength or attribution.")
    base["uncertainties"] = list(dict.fromkeys(uncertainties))
    if not base["subgraph"]["nodes"] and not base["subgraph"]["edges"]:
        base["status"] = "uncertain" if uncertainties else "empty"
        if not uncertainties:
            base["uncertainties"] = ["No matching evidenced subgraph was found; this is not proof that the papers report no such relation."]
    elif base["uncertainties"]:
        base["status"] = "uncertain"
    else:
        base["status"] = "ok"
    return base


def execute_query(graph: dict[str, Any], query: dict[str, Any], position: int) -> dict[str, Any]:
    base = query_base(graph, query, position)
    nodes = {item["id"]: item for item in graph["nodes"]}
    edges = {item["id"]: item for item in graph["edges"]}
    query_type = query.get("type")
    if query_type == "neighbors":
        node_id = query.get("node_id")
        if not isinstance(node_id, str):
            raise InputError(f"Query {query['id']}: neighbors requires node_id.")
        direction = query.get("direction", "both")
        if direction not in {"outgoing", "incoming", "both"}:
            raise InputError(f"Query {query['id']}: neighbors direction must be outgoing, incoming, or both.")
        allowed_list = query.get("predicates", [])
        if not isinstance(allowed_list, list) or any(not isinstance(item, str) for item in allowed_list):
            raise InputError(f"Query {query['id']}: predicates must be a list of predicate names.")
        allowed = set(allowed_list)
        if node_id not in nodes:
            return selected_result(base, graph, set(), set(), [f"Node {node_id!r} is absent; no identity was guessed from a similar label."])
        matching = []
        for edge_id, edge in edges.items():
            if allowed and edge["predicate"] not in allowed:
                continue
            outgoing = edge["subject"] == node_id
            incoming = edge["object"] == node_id
            if (direction in {"outgoing", "both"} and outgoing) or (direction in {"incoming", "both"} and incoming):
                matching.append(edge_id)
        result = selected_result(base, graph, {node_id}, set(matching))
        if not matching:
            result["status"] = "empty"
            result["uncertainties"].append("The start node exists, but no edge matched; this does not prove absence of an unextracted relation.")
        return result
    if query_type == "paths":
        start = query.get("from_node_id")
        target = query.get("to_node_id")
        if not isinstance(start, str) or not isinstance(target, str):
            raise InputError(f"Query {query['id']}: paths requires from_node_id and to_node_id.")
        max_depth = query.get("max_depth", 4)
        if not isinstance(max_depth, int) or isinstance(max_depth, bool) or not 1 <= max_depth <= 10:
            raise InputError(f"Query {query['id']}: max_depth must be an integer from 1 to 10.")
        direction = query.get("direction", "outgoing")
        if direction not in {"outgoing", "both"}:
            raise InputError(f"Query {query['id']}: paths direction must be outgoing or both; stored edges remain directed.")
        allowed_list = query.get("predicates", [])
        if not isinstance(allowed_list, list) or any(not isinstance(item, str) for item in allowed_list):
            raise InputError(f"Query {query['id']}: predicates must be a list of predicate names.")
        allowed = set(allowed_list)
        if start not in nodes or target not in nodes:
            return selected_result(base, graph, set(), set(), ["A path endpoint is absent; no alias or label similarity was used to invent an endpoint."])
        queue = deque([(start, [start], [])])
        visited = {start}
        found: tuple[list[str], list[str]] | None = None
        while queue and found is None:
            current, node_path, edge_path = queue.popleft()
            if current == target:
                found = (node_path, edge_path)
                break
            if len(edge_path) >= max_depth:
                continue
            candidates = []
            for edge_id, edge in edges.items():
                if allowed and edge["predicate"] not in allowed:
                    continue
                if edge["subject"] == current:
                    candidates.append((edge["object"], edge_id))
                if direction == "both" and edge["object"] == current:
                    candidates.append((edge["subject"], edge_id))
            for next_node, edge_id in sorted(candidates, key=lambda item: (item[0], item[1])):
                if next_node not in visited:
                    visited.add(next_node)
                    queue.append((next_node, node_path + [next_node], edge_path + [edge_id]))
        if found is None:
            result = selected_result(base, graph, {start, target}, set())
            result["status"] = "empty"
            result["uncertainties"].append(f"No evidenced path of depth <= {max_depth} was found; this is not proof of scientific unrelatedness.")
            return result
        result = selected_result(base, graph, set(found[0]), set(found[1]))
        result["path"] = {"node_ids": found[0], "edge_ids": found[1], "selection": "first shortest path in sorted node/edge ID order"}
        return result
    if query_type == "search":
        text = string_value(query.get("text"))
        if text is None:
            raise InputError(f"Query {query['id']}: search requires non-empty text.")
        type_list = query.get("node_types", [])
        if not isinstance(type_list, list) or any(not isinstance(item, str) for item in type_list):
            raise InputError(f"Query {query['id']}: node_types must be a list.")
        source_filter = query.get("source_id")
        if source_filter is not None and not isinstance(source_filter, str):
            raise InputError(f"Query {query['id']}: source_id must be a string when present.")
        needle = text.casefold()
        matches = set()
        for node_id, node in nodes.items():
            haystack = [node_id, node["label"]] + node.get("aliases", [])
            if needle not in "\n".join(haystack).casefold():
                continue
            if type_list and node["type"] not in type_list:
                continue
            if source_filter and not any(item["source_id"] == source_filter for item in node["evidence"]):
                continue
            matches.add(node_id)
        connecting = {edge_id for edge_id, edge in edges.items() if edge["subject"] in matches and edge["object"] in matches}
        result = selected_result(base, graph, matches, connecting)
        result["match_rule"] = "Case-folded literal substring over node ID, label, and aliases only; never an alias merge."
        return result
    if query_type == "evidence":
        source_id = query.get("source_id")
        paragraph_id = query.get("paragraph_id")
        if not isinstance(source_id, str) or (paragraph_id is not None and not isinstance(paragraph_id, str)):
            raise InputError(f"Query {query['id']}: evidence requires source_id and optional paragraph_id.")
        if source_id not in {item["source_id"] for item in graph["sources"]}:
            return selected_result(base, graph, set(), set(), [f"Source {source_id!r} is absent from the indexed corpus."])
        node_matches = {
            node_id for node_id, node in nodes.items()
            if any(item["source_id"] == source_id and (paragraph_id is None or item["paragraph_id"] == paragraph_id) for item in node["evidence"])
        }
        edge_matches = {
            edge_id for edge_id, edge in edges.items()
            if any(item["source_id"] == source_id and (paragraph_id is None or item["paragraph_id"] == paragraph_id) for item in edge["evidence"])
        }
        return selected_result(base, graph, node_matches, edge_matches)
    raise InputError(f"Query {query['id']}: unsupported type {query_type!r}; use neighbors, paths, search, or evidence.")


def execute_query_file(graph: dict[str, Any], query_root: Any) -> list[dict[str, Any]]:
    queries = query_root.get("queries") if isinstance(query_root, dict) else query_root
    if not isinstance(queries, list) or not queries:
        raise InputError("Query file must be a non-empty list or an object with a non-empty queries list.")
    seen: set[str] = set()
    results = []
    for position, query in enumerate(queries, 1):
        if not isinstance(query, dict) or not isinstance(query.get("id"), str) or not QUERY_ID_RE.fullmatch(query["id"]):
            raise InputError(f"Query {position}: id must match q: followed by a lowercase slug.")
        if query["id"] in seen:
            raise InputError(f"Duplicate query ID {query['id']}.")
        seen.add(query["id"])
        results.append(execute_query(graph, query, position))
    return results


def export_graph(graph: dict[str, Any], index: dict[str, Any]) -> dict[str, Any]:
    exported = {
        "format": "evidence-graph-export-1.0",
        "graph_id": graph["graph_id"],
        "material": copy.deepcopy(graph["material"]),
        "sources": sorted(copy.deepcopy(graph["sources"]), key=lambda item: item["source_id"]),
        "node_types": copy.deepcopy(graph["node_types"]),
        "predicates": copy.deepcopy(graph["predicates"]),
        "nodes": sorted_records(graph["nodes"]),
        "edges": sorted_records(graph["edges"]),
        "alias_merges": sorted_records(graph["alias_merges"]),
        "conflicts": sorted_records(graph["conflicts"]),
        "gaps": sorted_records(graph["gaps"]),
        "change_log": sorted_records(graph["change_log"]),
        "limitations": [
            "Evidence positions are organizer/JATS paragraph IDs, not PDF pages.",
            "Accepted alias merges retain both node IDs and do not combine source-specific samples, conditions, attributes, or numbers.",
            "Search is literal matching, not scientific inference; empty results do not prove absence.",
            "No pixel, supplement, or unavailable raw-data claims are exported.",
        ],
    }
    ledger = []
    for owner_kind, records in (("node", exported["nodes"]), ("edge", exported["edges"]), ("alias_merge", exported["alias_merges"]), ("conflict", exported["conflicts"])):
        for record in records:
            for evidence in record.get("evidence", []):
                ledger.append({"owner_kind": owner_kind, "owner_id": record["id"], **copy.deepcopy(evidence)})
    exported["evidence_ledger"] = sorted(ledger, key=lambda item: (item["owner_kind"], item["owner_id"], item["source_id"], item["paragraph_id"], item["quote"]))
    return exported


def case_output_contract(case: Any) -> Any:
    """Return the actual case contract without inferring scientific fields."""
    if not isinstance(case, dict):
        return None
    if "output_contract" in case:
        return case["output_contract"]
    for container in ("task", "case"):
        nested = case.get(container)
        if isinstance(nested, dict) and "output_contract" in nested:
            return nested["output_contract"]
    return None


TYPE_ALIASES = {
    "str": "string", "text": "string", "dict": "object", "list": "array",
    "bool": "boolean", "int": "integer", "float": "number", "*": "any",
}
SCHEMA_ONLY_KEYS = {
    "description", "title", "type", "enum", "items", "required",
    "additionalProperties", "$schema", "default", "format", "nullable",
}
LIMIT_KEYS = {"uncertainty", "uncertainties", "errors", "gaps", "limitations"}


def contract_fields(container: Any) -> list[tuple[str, Any]]:
    """Read field maps/lists and JSON-Schema-like properties or fields."""
    fields = container
    if isinstance(container, dict) and "properties" in container:
        fields = container["properties"]
    elif isinstance(container, dict) and "fields" in container:
        fields = container["fields"]
    items = list(fields.items()) if isinstance(fields, dict) else list(enumerate(fields)) if isinstance(fields, list) else []
    result: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for key, value in items:
        if isinstance(key, int):
            if isinstance(value, str):
                field, spec = value, {"type": "any"}
            elif isinstance(value, dict):
                field = next((value.get(name) for name in ("name", "key", "field") if isinstance(value.get(name), str)), None)
                spec = value.get("schema", {k: v for k, v in value.items() if k not in {"name", "key", "field"}})
            else:
                field, spec = None, None
        else:
            field, spec = key, value
        if not isinstance(field, str) or not field.strip():
            raise InputError("Every output_contract entry needs a non-empty string field name.")
        if field in seen:
            raise InputError(f"Duplicate output_contract field {field!r}.")
        seen.add(field)
        result.append((field, spec))
    return result


def contract_types(spec: Any) -> set[str]:
    if spec is None:
        return {"any"}
    if isinstance(spec, str):
        lowered = spec.strip().lower()
        return {TYPE_ALIASES.get(lowered, lowered)}
    if isinstance(spec, list):
        return {"array"}
    if isinstance(spec, bool):
        return {"boolean"}
    if isinstance(spec, int):
        return {"integer"}
    if isinstance(spec, float):
        return {"number"}
    if not isinstance(spec, dict):
        return {"any"}
    declared = spec.get("type")
    if isinstance(declared, str):
        lowered = declared.strip().lower()
        return {TYPE_ALIASES.get(lowered, lowered)}
    if isinstance(declared, list) and declared and all(isinstance(item, str) for item in declared):
        return {TYPE_ALIASES.get(item.strip().lower(), item.strip().lower()) for item in declared}
    if "properties" in spec or "fields" in spec:
        return {"object"}
    if not spec or set(spec).issubset(SCHEMA_ONLY_KEYS):
        return {"any"}
    return {"object"}


def value_has_type(value: Any, kind: str) -> bool:
    return {
        "any": True,
        "string": isinstance(value, str),
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "boolean": isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "null": value is None,
    }.get(kind, False)


def check_contract_value(value: Any, spec: Any, path: str, errors: list[str]) -> None:
    kinds = contract_types(spec)
    if not any(value_has_type(value, kind) for kind in kinds):
        errors.append(f"{path}: expected {' or '.join(sorted(kinds))}, found {type(value).__name__}.")
        return
    if isinstance(spec, dict) and isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        errors.append(f"{path}: value is not in the contract enum {spec['enum']}.")
    if "object" in kinds and isinstance(value, dict) and isinstance(spec, dict):
        has_children = "properties" in spec or "fields" in spec or (
            "type" not in spec and not set(spec).issubset(SCHEMA_ONLY_KEYS)
        )
        if has_children:
            for key, child_spec in contract_fields(spec):
                child_path = f"{path}.{key}"
                if key not in value:
                    errors.append(f"{child_path}: original output_contract field is missing.")
                else:
                    check_contract_value(value[key], child_spec, child_path, errors)
    if "array" in kinds and isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for position, item in enumerate(value):
            check_contract_value(item, spec["items"], f"{path}[{position}]", errors)


def check_result_contract(result: Any, contract: Any) -> list[str]:
    if not isinstance(result, dict):
        return ["result.json root must be an object."]
    errors: list[str] = []
    fields = contract_fields(contract)
    if not fields:
        return ["The actual case output_contract must declare at least one field."]
    for key, spec in fields:
        path = f"$.{key}"
        if key not in result:
            errors.append(f"{path}: original output_contract field is missing.")
        else:
            check_contract_value(result[key], spec, path, errors)
    return errors


def nonempty_limit_text(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(nonempty_limit_text(item) for item in value)
    if isinstance(value, dict):
        return any(nonempty_limit_text(item) for item in value.values())
    return False


def result_states_partial_limits(value: Any) -> bool:
    """Find actual limit text, including within nested result objects/arrays."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in LIMIT_KEYS and nonempty_limit_text(child):
                return True
            if result_states_partial_limits(child):
                return True
    elif isinstance(value, list):
        return any(result_states_partial_limits(item) for item in value)
    return False


def check_saved_query_results(summary_path: Path) -> dict[str, Any]:
    """Only inspect the saved summary and parse its declared files; never rerun queries."""
    report: dict[str, Any] = {
        "performed": True, "summary_path": str(summary_path),
        "query_count": None, "readable_result_count": 0, "errors": [],
    }
    errors: list[str] = report["errors"]
    try:
        summary = read_json(summary_path)
        if not isinstance(summary, dict):
            raise InputError("query-results.json root must be an object.")
        count = summary.get("query_count")
        if not isinstance(count, int) or isinstance(count, bool):
            errors.append("query-results.json query_count must be an integer.")
            count = None
        report["query_count"] = count
        if count is None or count < 3 or summary.get("at_least_three_queries") is not True:
            errors.append("The saved query summary must confirm at least three queries.")
        names = summary.get("result_files")
        if not isinstance(names, list) or len(names) < 3:
            errors.append("query-results.json result_files must declare at least three result files.")
            names = names if isinstance(names, list) else []
        for name in names:
            if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
                errors.append(f"Invalid relative query result filename {name!r}.")
                continue
            try:
                read_json(summary_path.parent / name)
                report["readable_result_count"] += 1
            except ReadWriteError as exc:
                errors.append(str(exc))
    except (InputError, ReadWriteError) as exc:
        errors.append(f"Cannot inspect saved query results: {exc}")
    return report


def check_result_command(args: argparse.Namespace) -> int:
    """Check an agent-authored result without rewriting it or generating an answer."""
    case_path = resolved(args.case)
    result_path = resolved(args.result)
    output_dir = resolved(args.output)
    report_path = output_dir / "result-check.json"
    summary_path = resolved(args.query_summary) if args.query_summary else None
    if report_path in {case_path, result_path, summary_path}:
        raise InputError("result-check.json must be distinct from every input file.")
    errors: list[str] = []
    case = result = None
    for label, path in (("case", case_path), ("result", result_path)):
        try:
            value = read_json(path)
            if label == "case":
                case = value
            else:
                result = value
        except ReadWriteError as exc:
            errors.append(str(exc))
    actual_case_id = string_value(case.get("case_id")) if isinstance(case, dict) else None
    if actual_case_id is None:
        errors.append("case.json requires a non-empty root case_id.")
    if not isinstance(result, dict) or result.get("case_id") != actual_case_id:
        errors.append("result.json case_id must exactly match case.json.")
    contract = case_output_contract(case)
    if contract is None:
        errors.append("The actual case output_contract is missing; compliance cannot be claimed.")
    elif result is not None:
        try:
            errors.extend(check_result_contract(result, contract))
        except InputError as exc:
            errors.append(str(exc))
    result_status = string_value(result.get("status")) if isinstance(result, dict) else None
    if result_status is None:
        errors.append("result.json must contain an honest non-empty status.")
    elif result_status.casefold() == "partial" and not result_states_partial_limits(result):
        errors.append("A partial result must retain non-empty uncertainty/uncertainties/errors/gaps/limitations text describing its remaining limits.")
    query_report: dict[str, Any] = {"performed": False, "query_count": None, "readable_result_count": 0, "errors": []}
    if summary_path is not None:
        query_report = check_saved_query_results(summary_path)
        errors.extend(query_report["errors"])
    errors = list(dict.fromkeys(errors))
    report = {
        "schema_version": SCHEMA_VERSION,
        "status": "result_check_failed",
        "valid": not errors,
        "case_id": actual_case_id,
        "case_path": str(case_path),
        "result_path": str(result_path),
        "result_modified": False,
        "queries_reexecuted": False,
        "hash_bindings_added": False,
        "query_check": query_report,
        "errors": errors,
        "limitation": "Mechanical contract and saved-file checks only; this command does not generate or judge scientific answers, complete reading, or extraction quality.",
    }
    if not errors:
        report["status"] = "checked_partial" if result_status and result_status.casefold() == "partial" else "checked"
    write_json(report_path, report)
    return 0 if report["valid"] else 2


def add_common_material_graph(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--material", required=True, help="Path to material.json (or a supported material JSON).")
    parser.add_argument("--graph", required=True, help="Path to the editable graph JSON.")
    parser.add_argument("--output", required=True, help="Directory for machine-readable command outputs.")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent-populated literature graphs with exact paragraph evidence.")
    parser.add_argument("--version", action="version", version="evidence-graph 1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)
    result_check_parser = subparsers.add_parser("check-result", help="Check the original result contract and honest partial limits without rewriting the result.")
    result_check_parser.add_argument("--case", required=True, help="Path to the actual case.json containing case_id and output_contract.")
    result_check_parser.add_argument("--result", required=True, help="Agent-authored result.json; read but never modified.")
    result_check_parser.add_argument("--output", required=True, help="Directory for the result-check.json report.")
    result_check_parser.add_argument("--query-summary", help="Optional existing query-results.json; only its count and declared readable files are checked.")
    init_parser = subparsers.add_parser("init", help="Index literal paragraphs and create a new empty graph.")
    add_common_material_graph(init_parser)
    validate_parser = subparsers.add_parser("validate", help="Validate a graph and optionally check incremental identity preservation.")
    add_common_material_graph(validate_parser)
    validate_parser.add_argument("--previous-graph", help="Optional prior graph; existing identities and evidence must be preserved.")
    query_parser = subparsers.add_parser("query", help="Execute a JSON query list and write one evidence-bearing result per query.")
    add_common_material_graph(query_parser)
    query_parser.add_argument("--query", required=True, help="Path to the JSON query list.")
    export_parser = subparsers.add_parser("export", help="Validate and export readable deterministic JSON.")
    add_common_material_graph(export_parser)
    evidence_parser = subparsers.add_parser("evidence", help="Create one exact evidence object with required hashes.")
    evidence_parser.add_argument("--material", required=True)
    evidence_parser.add_argument("--output", required=True, help="Directory for evidence-item.json.")
    evidence_parser.add_argument("--source-id", required=True)
    evidence_parser.add_argument("--paragraph-id", required=True)
    evidence_parser.add_argument("--quote", required=True)
    evidence_parser.add_argument("--attribution", required=True, choices=sorted(ATTRIBUTIONS))
    evidence_parser.add_argument("--strength", required=True, choices=sorted(STRENGTHS))
    return parser


def run_command(args: argparse.Namespace) -> int:
    if args.command == "check-result":
        return check_result_command(args)
    material_path = resolved(args.material)
    output_dir = resolved(args.output)
    index = build_material_index(material_path)
    if args.command == "evidence":
        item = evidence_item(index, args.source_id, args.paragraph_id, args.quote, args.attribution, args.strength)
        write_json(output_dir / "evidence-item.json", item)
        return 0
    graph_path = resolved(args.graph)
    if args.command == "init":
        if graph_path.exists():
            raise InputError(f"Refusing to overwrite existing graph {graph_path}; edit it incrementally and use validate --previous-graph.")
        graph = empty_graph(index)
        write_json(graph_path, graph)
        write_json(output_dir / "material-index.json", index)
        write_json(output_dir / "init-status.json", {
            "status": "initialized_empty_graph",
            "graph_path": str(graph_path),
            "material_index_path": str(output_dir / "material-index.json"),
            "sources": [item["source_id"] for item in index["sources"]],
            "paragraph_count": len(index["paragraphs"]),
            "warnings": index["warnings"],
            "next_step": "Read every paragraph, then have the agent populate nodes/edges/evidence; no facts were auto-extracted.",
        })
        return 0
    graph = read_json(graph_path)
    previous = read_json(resolved(args.previous_graph)) if getattr(args, "previous_graph", None) else None
    report = validate_graph(graph, index, previous)
    if args.command == "validate":
        write_json(output_dir / "validation.json", report)
        return 0 if report["valid"] else 2
    if not report["valid"]:
        write_json(output_dir / "validation.json", report)
        raise InputError("Graph validation failed; see validation.json: " + " | ".join(report["errors"]))
    if args.command == "query":
        query_path = resolved(args.query)
        query_root = read_json(query_path)
        results = execute_query_file(graph, query_root)
        for position, result in enumerate(results, 1):
            write_json(output_dir / f"query-{position:02d}.json", result)
        summary = {
            "schema_version": SCHEMA_VERSION,
            "status": "completed",
            "graph_path": str(graph_path),
            "query_path": str(query_path),
            "query_sha256": sha256_file(query_path),
            "query_count": len(results),
            "at_least_three_queries": len(results) >= 3,
            "result_files": [f"query-{position:02d}.json" for position in range(1, len(results) + 1)],
            "statuses": {result["query_id"]: result["status"] for result in results},
            "empty_or_uncertain_queries": [result["query_id"] for result in results if result["status"] in {"empty", "uncertain"}],
            "note": "Every per-query file contains a subgraph and exact evidence; empty/uncertain results are successful honest query outcomes.",
        }
        write_json(output_dir / "query-results.json", summary)
        return 0
    if args.command == "export":
        exported = export_graph(graph, index)
        write_json(output_dir / "graph.json", graph)
        write_json(output_dir / "graph-export.json", exported)
        write_json(output_dir / "export-status.json", {
            "status": "exported",
            "path": str(output_dir / "graph-export.json"),
            "editable_graph_path": str(output_dir / "graph.json"),
            "node_count": len(exported["nodes"]),
            "edge_count": len(exported["edges"]),
            "evidence_count": len(exported["evidence_ledger"]),
            "graphml": "not implemented; readable JSON is the supported lossless export",
        })
        return 0
    raise InputError(f"Unknown command {args.command}.")


def main(argv: list[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        return run_command(args)
    except InputError as exc:
        print(f"INPUT/VALIDATION ERROR: {exc}", file=sys.stderr)
        return 2
    except ReadWriteError as exc:
        print(f"I/O OR JSON ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
