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


SCHEMA_VERSION = "1.0"  # Graph schema remains readable by v1; CLI workflow version is 2.0.
TOOL_VERSION = "2.0"
MAX_QUOTE_CHARS = 500
EVIDENCE_KEYS = {
    "source_id", "paragraph_id", "quote", "paragraph_sha256",
    "quote_sha256", "attribution", "strength",
}
PATCH_COLLECTIONS = ("nodes", "edges", "alias_merges", "conflicts", "gaps", "change_log")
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
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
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
            "description": "Initialized an empty editable graph; the agent must read both papers and populate source-scoped records with apply.",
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
        unknown_keys = set(item) - EVIDENCE_KEYS
        if unknown_keys:
            errors.append(
                f"{label}: unsupported evidence fields {sorted(unknown_keys)}; "
                "positions are organizer/JATS paragraph_id values, never invented PDF pages."
            )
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


def evidence_source_ids(record: dict[str, Any]) -> set[str]:
    """Derive provenance only from validated evidence, never from labels or ID spelling."""
    evidence = record.get("evidence", [])
    if not isinstance(evidence, list):
        return set()
    return {
        item["source_id"] for item in evidence
        if isinstance(item, dict) and isinstance(item.get("source_id"), str)
    }


def validate_declared_sources(
    record: dict[str, Any], owner: str, actual: set[str], source_ids: set[str], errors: list[str]
) -> None:
    declared = record.get("source_ids")
    if declared is None:
        return
    if (
        not isinstance(declared, list)
        or any(not isinstance(item, str) for item in declared)
        or len(declared) != len(set(declared))
        or any(item not in source_ids for item in declared)
    ):
        errors.append(f"{owner}: source_ids must be a de-duplicated list of indexed source IDs.")
        return
    if set(declared) != actual:
        errors.append(f"{owner}: declared source_ids {sorted(declared)} do not match referenced/evidenced sources {sorted(actual)}.")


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
        graph_source_map = {item.get("source_id"): item for item in graph_sources if isinstance(item, dict) and isinstance(item.get("source_id"), str)}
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
            if not isinstance(allowed, list) or not allowed or any(not isinstance(item, str) or item not in node_types for item in allowed):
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
        if merged_into is not None and (not isinstance(merged_into, str) or merged_into not in nodes):
            errors.append(f"Node {node_id}: merged_into references missing node {merged_into!r}.")
        if merged_into == node_id:
            errors.append(f"Node {node_id}: cannot merge into itself.")
        validate_evidence(node.get("evidence"), f"node {node_id}", lookup, source_ids, errors)
        node_sources = evidence_source_ids(node)
        if len(node_sources) != 1:
            errors.append(f"Node {node_id}: substantive node evidence must have exactly one source scope; found {sorted(node_sources)}.")
        elif "source_id" in node and node.get("source_id") != next(iter(node_sources)):
            errors.append(f"Node {node_id}: declared source_id differs from its evidence source.")
    node_source_map = {
        node_id: next(iter(evidence_source_ids(node)), None) for node_id, node in nodes.items()
    }
    for edge_id, edge in edges.items():
        predicate = edge.get("predicate")
        if not isinstance(predicate, str) or predicate not in predicates:
            errors.append(f"Edge {edge_id}: undeclared predicate {predicate!r}.")
        if edge.get("type") != predicate:
            errors.append(f"Edge {edge_id}: type must equal its declared predicate.")
        subject = edge.get("subject")
        object_id = edge.get("object")
        if not isinstance(subject, str) or subject not in nodes:
            errors.append(f"Edge {edge_id}: missing subject endpoint {subject!r}.")
        if not isinstance(object_id, str) or object_id not in nodes:
            errors.append(f"Edge {edge_id}: missing object endpoint {object_id!r}.")
        if edge.get("direction") != "subject_to_object":
            errors.append(f"Edge {edge_id}: direction must be 'subject_to_object'.")
        if isinstance(predicate, str) and predicate in predicates and isinstance(predicates[predicate], dict):
            declaration = predicates[predicate]
            if declaration.get("direction") != edge.get("direction"):
                errors.append(f"Edge {edge_id}: direction differs from predicate declaration.")
            if isinstance(subject, str) and subject in nodes and nodes[subject].get("type") not in declaration.get("subject_types", []):
                errors.append(f"Edge {edge_id}: subject type is not allowed by predicate {predicate}.")
            if isinstance(object_id, str) and object_id in nodes and nodes[object_id].get("type") not in declaration.get("object_types", []):
                errors.append(f"Edge {edge_id}: object type is not allowed by predicate {predicate}.")
        conditions = edge.get("conditions")
        if not isinstance(conditions, list) or any(not isinstance(condition, str) or condition not in nodes for condition in conditions):
            errors.append(f"Edge {edge_id}: conditions must be a list of existing condition-node IDs (or an empty list).")
        elif any(nodes[condition].get("type") != "condition" for condition in conditions):
            errors.append(f"Edge {edge_id}: every conditions entry must reference a node of type 'condition'.")
        validate_evidence(edge.get("evidence"), f"edge {edge_id}", lookup, source_ids, errors)
        edge_sources = evidence_source_ids(edge)
        if len(edge_sources) != 1:
            errors.append(f"Edge {edge_id}: substantive edge evidence must have exactly one source scope; found {sorted(edge_sources)}.")
            edge_source = None
        else:
            edge_source = next(iter(edge_sources))
            if "source_id" in edge and edge.get("source_id") != edge_source:
                errors.append(f"Edge {edge_id}: declared source_id differs from its evidence source.")
        if edge_source is not None:
            for endpoint_label, endpoint in (("subject", subject), ("object", object_id)):
                if isinstance(endpoint, str) and endpoint in node_source_map and node_source_map[endpoint] != edge_source:
                    errors.append(f"Edge {edge_id}: {endpoint_label} {endpoint} belongs to another paper; use a query/conflict, not a pooled edge.")
            if isinstance(conditions, list):
                for condition in conditions:
                    if isinstance(condition, str) and condition in node_source_map and node_source_map[condition] != edge_source:
                        errors.append(f"Edge {edge_id}: condition {condition} belongs to another paper; cross-paper condition pooling is forbidden.")
    edge_source_map = {
        edge_id: next(iter(evidence_source_ids(edge)), None) for edge_id, edge in edges.items()
    }
    accepted_pairs: set[frozenset[str]] = set()
    for merge_id, merge in merges.items():
        canonical = merge.get("canonical_node_id")
        alias = merge.get("alias_node_id")
        if not isinstance(canonical, str) or not isinstance(alias, str) or canonical not in nodes or alias not in nodes or canonical == alias:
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
        node_sources = {item["source_id"] for node in (nodes[canonical], nodes[alias]) for item in node.get("evidence", []) if isinstance(item, dict) and isinstance(item.get("source_id"), str)}
        merge_sources = {item.get("source_id") for item in merge.get("evidence", []) if isinstance(item, dict) and isinstance(item.get("source_id"), str)}
        validate_declared_sources(merge, f"Alias merge {merge_id}", node_sources, source_ids, errors)
        if not node_sources.issubset(merge_sources):
            errors.append(f"Alias merge {merge_id}: merge evidence must cover every source of both nodes; cross-paper merge evidence cannot be replaced by co-occurrence.")
        if any(
            not isinstance(item, dict) or item.get("strength") != "direct"
            for item in merge.get("evidence", [])
        ):
            errors.append(f"Alias merge {merge_id}: every merge evidence item must have strength='direct'; otherwise record an unresolved conflict/non-merge.")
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
        if not isinstance(node_ids, list) or not isinstance(edge_ids, list):
            errors.append(f"Conflict {conflict_id}: node_ids and edge_ids must be lists.")
            node_ids, edge_ids = [], []
        elif not node_ids and not edge_ids:
            errors.append(f"Conflict {conflict_id}: provide node_ids and/or edge_ids identifying the unresolved objects.")
        elif any(not isinstance(item, str) for item in node_ids + edge_ids):
            errors.append(f"Conflict {conflict_id}: node_ids and edge_ids must contain only string record IDs.")
            node_ids = [item for item in node_ids if isinstance(item, str)]
            edge_ids = [item for item in edge_ids if isinstance(item, str)]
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
        involved_sources = {
            source for source in (
                [node_source_map.get(item) for item in node_ids]
                + [edge_source_map.get(item) for item in edge_ids]
            ) if source is not None
        }
        conflict_sources = evidence_source_ids(conflict)
        validate_declared_sources(conflict, f"Conflict {conflict_id}", involved_sources, source_ids, errors)
        if not involved_sources.issubset(conflict_sources):
            errors.append(f"Conflict {conflict_id}: evidence must cover every involved source; no conflict or non-merge may be one-sided.")
    for gap_id, gap in gaps.items():
        if gap.get("status") not in GAP_STATUSES:
            errors.append(f"Gap {gap_id}: status must be one of {sorted(GAP_STATUSES)}.")
        if not string_value(gap.get("description")):
            errors.append(f"Gap {gap_id}: description is required.")
        gap_sources = gap.get("source_ids")
        if not isinstance(gap_sources, list) or any(not isinstance(source, str) or source not in source_ids for source in gap_sources):
            errors.append(f"Gap {gap_id}: source_ids must contain only indexed sources.")
        validate_evidence(gap.get("evidence", []), f"gap {gap_id}", lookup, source_ids, errors, required=False)
    for change_id, change in changes.items():
        if not string_value(change.get("action")) or not string_value(change.get("description")):
            errors.append(f"Change record {change_id}: action and description are required.")
        targets = change.get("target_ids", [])
        if not isinstance(targets, list) or any(not isinstance(target, str) for target in targets):
            errors.append(f"Change record {change_id}: target_ids must be a list of strings.")
        elif any(target not in all_ids for target in targets):
            errors.append(f"Change record {change_id}: every target_id must reference an existing graph record.")
    if previous_graph is not None:
        if not isinstance(previous_graph, dict):
            errors.append("previous-graph root must be an object; no incremental comparison was guessed.")
        else:
            if graph.get("graph_id") != previous_graph.get("graph_id"):
                errors.append("Incremental update changed graph_id; retain the original graph identity.")
            for key in ("material", "sources"):
                if graph.get(key) != previous_graph.get(key):
                    errors.append(f"Incremental update changed {key}; corpus replacement is not an in-place graph update.")
            for key in ("node_types", "predicates"):
                old_declarations = previous_graph.get(key, {})
                new_declarations = graph.get(key, {})
                if isinstance(old_declarations, dict) and isinstance(new_declarations, dict):
                    for name, declaration in old_declarations.items():
                        if new_declarations.get(name) != declaration:
                            errors.append(f"Incremental update removed or altered prior {key} declaration {name}.")
            old_nodes = {item.get("id"): item for item in previous_graph.get("nodes", []) if isinstance(item, dict)}
            old_edges = {item.get("id"): item for item in previous_graph.get("edges", []) if isinstance(item, dict)}
            new_merge_ids = set(merges) - {
                item.get("id") for item in previous_graph.get("alias_merges", []) if isinstance(item, dict)
            }
            for node_id, old in old_nodes.items():
                new = nodes.get(node_id)
                if new is None:
                    errors.append(f"Incremental update removed prior node {node_id}; retain stable identities.")
                    continue
                if new.get("type") != old.get("type"):
                    errors.append(f"Incremental update changed type of prior node {node_id}; create a new node and conflict record instead.")
                for key in ("label", "aliases", "attributes", "source_id"):
                    if new.get(key) != old.get(key):
                        errors.append(f"Incremental update changed {key} of prior node {node_id}; create a new source-specific node instead.")
                if new.get("merged_into") != old.get("merged_into"):
                    allowed_merge = old.get("merged_into") is None and any(
                        merge_id in new_merge_ids
                        and merge.get("alias_node_id") == node_id
                        and merge.get("canonical_node_id") == new.get("merged_into")
                        for merge_id, merge in merges.items()
                    )
                    if not allowed_merge:
                        errors.append(f"Incremental update changed merged_into of prior node {node_id} without a new accepted merge.")
                old_evidence = [canonical_bytes(item).decode("utf-8") for item in old.get("evidence", [])]
                new_evidence = [canonical_bytes(item).decode("utf-8") for item in new.get("evidence", [])]
                if new_evidence[:len(old_evidence)] != old_evidence:
                    errors.append(f"Incremental update removed, reordered, or altered evidence on prior node {node_id}; evidence is append-only.")
            for edge_id, old in old_edges.items():
                new = edges.get(edge_id)
                if new is None:
                    errors.append(f"Incremental update removed prior edge {edge_id}; retain stable identities.")
                    continue
                if any(new.get(key) != old.get(key) for key in ("type", "predicate", "subject", "object", "direction", "conditions", "source_id")):
                    errors.append(f"Incremental update changed identity/direction/conditions/scope of prior edge {edge_id}; add a new edge and conflict instead.")
                old_evidence = [canonical_bytes(item).decode("utf-8") for item in old.get("evidence", [])]
                new_evidence = [canonical_bytes(item).decode("utf-8") for item in new.get("evidence", [])]
                if new_evidence[:len(old_evidence)] != old_evidence:
                    errors.append(f"Incremental update removed, reordered, or altered evidence on prior edge {edge_id}; evidence is append-only.")
            for collection, current in (("alias_merges", merges), ("conflicts", conflicts), ("gaps", gaps)):
                for old in previous_graph.get(collection, []):
                    if not isinstance(old, dict):
                        continue
                    record_id = old.get("id")
                    if record_id not in current:
                        errors.append(f"Incremental update removed prior {collection} ID {record_id}.")
                    elif canonical_bytes(current[record_id]) != canonical_bytes(old):
                        errors.append(f"Incremental update altered prior {collection} record {record_id}; append a new record instead.")
            old_changes = previous_graph.get("change_log", [])
            current_changes = graph.get("change_log", [])
            if isinstance(old_changes, list) and isinstance(current_changes, list):
                if current_changes[:len(old_changes)] != old_changes:
                    errors.append("Incremental update removed, reordered, or altered prior change_log records.")
                if canonical_bytes(graph) != canonical_bytes(previous_graph) and len(current_changes) == len(old_changes):
                    errors.append("Incremental update must append a change_log record explaining every new state.")
    evidence_sources = {
        item.get("source_id")
        for record in list(nodes.values()) + list(edges.values())
        for item in record.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("source_id"), str)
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
    if not isinstance(source_id, str) or not isinstance(paragraph_id, str):
        raise InputError("source_id and paragraph_id must be strings.")
    paragraph = paragraph_lookup(index).get((source_id, paragraph_id))
    if paragraph is None:
        raise InputError(f"Unknown source_id/paragraph_id pair: {source_id!r}/{paragraph_id!r}.")
    if not isinstance(quote, str) or not quote.strip() or len(quote) > MAX_QUOTE_CHARS or quote not in paragraph["text"]:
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
        "decision_evidence": [],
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
    selected_merges: dict[str, dict[str, Any]] = {}
    selected_conflicts: dict[str, dict[str, Any]] = {}
    # Always include condition nodes referenced by selected edges. Decision records
    # remain complete but do not broaden a source-scoped subgraph or evidence ledger.
    for edge_id in list(edge_ids):
        edge = edges[edge_id]
        node_ids.add(edge["subject"])
        node_ids.add(edge["object"])
        node_ids.update(condition for condition in edge.get("conditions", []) if condition in nodes)
    selected_merges = {
        merge["id"]: merge for merge in graph.get("alias_merges", [])
        if merge.get("canonical_node_id") in node_ids or merge.get("alias_node_id") in node_ids
    }
    selected_conflicts = {
        conflict["id"]: conflict for conflict in graph.get("conflicts", [])
        if set(conflict.get("node_ids", [])) & node_ids or set(conflict.get("edge_ids", [])) & edge_ids
    }
    base["subgraph"] = {
        "nodes": sorted_records(nodes[node_id] for node_id in node_ids),
        "edges": sorted_records(edges[edge_id] for edge_id in edge_ids),
    }
    base["alias_merges"] = sorted_records(selected_merges.values())
    base["conflicts"] = sorted_records(selected_conflicts.values())
    ledger = []
    for owner_kind, records in (
        ("node", base["subgraph"]["nodes"]),
        ("edge", base["subgraph"]["edges"]),
    ):
        for record in records:
            for item in record.get("evidence", []):
                ledger.append({"owner_kind": owner_kind, "owner_id": record["id"], **copy.deepcopy(item)})
    base["evidence"] = sorted(ledger, key=lambda item: (item["owner_kind"], item["owner_id"], item["source_id"], item["paragraph_id"], item["quote"]))
    decision_ledger = []
    for owner_kind, records in (("alias_merge", base["alias_merges"]), ("conflict", base["conflicts"])):
        for record in records:
            for item in record.get("evidence", []):
                decision_ledger.append({"owner_kind": owner_kind, "owner_id": record["id"], **copy.deepcopy(item)})
    base["decision_evidence"] = sorted(decision_ledger, key=lambda item: (item["owner_kind"], item["owner_id"], item["source_id"], item["paragraph_id"], item["quote"]))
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
        if source_filter is not None and not string_value(source_filter):
            raise InputError(f"Query {query['id']}: source_id must be a non-empty string when present.")
        if source_filter is not None and source_filter not in {item["source_id"] for item in graph["sources"]}:
            return selected_result(base, graph, set(), set(), [f"Source {source_filter!r} is absent from the indexed corpus."])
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
        "format": "evidence-graph-export-2.0",
        "tool_version": TOOL_VERSION,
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
    exported_nodes = {item["id"]: item for item in exported["nodes"]}
    exported_edges = {item["id"]: item for item in exported["edges"]}
    for node in exported["nodes"]:
        sources = sorted(evidence_source_ids(node))
        if len(sources) == 1:
            node.setdefault("source_id", sources[0])
    for edge in exported["edges"]:
        sources = sorted(evidence_source_ids(edge))
        if len(sources) == 1:
            edge.setdefault("source_id", sources[0])
    for merge in exported["alias_merges"]:
        involved = {
            exported_nodes[node_id].get("source_id")
            for node_id in (merge.get("canonical_node_id"), merge.get("alias_node_id"))
            if node_id in exported_nodes
        }
        merge.setdefault("source_ids", sorted(source for source in involved if source))
    for conflict in exported["conflicts"]:
        involved = {
            exported_nodes[node_id].get("source_id")
            for node_id in conflict.get("node_ids", []) if node_id in exported_nodes
        }
        involved.update(
            exported_edges[edge_id].get("source_id")
            for edge_id in conflict.get("edge_ids", []) if edge_id in exported_edges
        )
        conflict.setdefault("source_ids", sorted(source for source in involved if source))
    ledger = []
    for owner_kind, records in (("node", exported["nodes"]), ("edge", exported["edges"]), ("alias_merge", exported["alias_merges"]), ("conflict", exported["conflicts"])):
        for record in records:
            for evidence in record.get("evidence", []):
                ledger.append({"owner_kind": owner_kind, "owner_id": record["id"], **copy.deepcopy(evidence)})
    exported["evidence_ledger"] = sorted(ledger, key=lambda item: (item["owner_kind"], item["owner_id"], item["source_id"], item["paragraph_id"], item["quote"]))
    return exported


def normalize_patch_evidence(record: dict[str, Any], owner: str, index: dict[str, Any]) -> None:
    if "evidence" not in record:
        return
    evidence = record.get("evidence")
    if not isinstance(evidence, list):
        raise InputError(f"{owner}: evidence must be a list.")
    normalized = []
    for position, item in enumerate(evidence):
        label = f"{owner}.evidence[{position}]"
        if not isinstance(item, dict) or not set(item) <= EVIDENCE_KEYS:
            raise InputError(f"{label}: use only the seven declared evidence fields; PDF page fields are not accepted.")
        for key in ("source_id", "paragraph_id", "quote", "attribution", "strength"):
            if key not in item:
                raise InputError(f"{label}: missing {key}.")
        expected = evidence_item(
            index, item["source_id"], item["paragraph_id"], item["quote"],
            item["attribution"], item["strength"],
        )
        for key in ("paragraph_sha256", "quote_sha256"):
            if key in item and item[key] != expected[key]:
                raise InputError(f"{label}: supplied {key} does not match the exact source text.")
        normalized.append(expected)
    record["evidence"] = normalized


def apply_graph_patch(
    previous: dict[str, Any], patch: Any, previous_sha256: str, index: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(previous, dict) or not isinstance(patch, dict):
        raise InputError("Previous graph and patch must both be JSON objects.")
    allowed_keys = set(PATCH_COLLECTIONS) | {"base_graph_sha256"}
    if set(patch) - allowed_keys:
        raise InputError(f"Patch contains unsupported keys {sorted(set(patch) - allowed_keys)}.")
    if patch.get("base_graph_sha256") != previous_sha256:
        raise InputError("Patch base_graph_sha256 is stale or missing; re-read the previous graph and rebuild the patch.")
    graph = copy.deepcopy(previous)
    added: dict[str, list[str]] = {}
    for collection in PATCH_COLLECTIONS:
        records = patch.get(collection, [])
        if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
            raise InputError(f"Patch {collection} must be a list of objects.")
        existing = {
            item.get("id") for item in graph.get(collection, []) if isinstance(item, dict)
        }
        additions = copy.deepcopy(records)
        for position, record in enumerate(additions):
            owner = f"patch.{collection}[{position}]"
            if not isinstance(record.get("id"), str):
                raise InputError(f"{owner}: a stable string id is required.")
            if record["id"] in existing:
                raise InputError(f"{owner}: ID {record['id']} already exists; updates are append-only.")
            existing.add(record["id"])
            if collection in {"nodes", "edges"} and not string_value(record.get("source_id")):
                raise InputError(f"{owner}: explicit source_id is required for every v2 node/edge.")
            if collection in {"alias_merges", "conflicts"} and "source_ids" not in record:
                raise InputError(f"{owner}: explicit source_ids decision scope is required in v2.")
            if collection != "change_log":
                normalize_patch_evidence(record, owner, index)
        graph.setdefault(collection, []).extend(additions)
        added[collection] = [record["id"] for record in additions]
    substantive_additions = [
        record_id for collection in PATCH_COLLECTIONS if collection != "change_log"
        for record_id in added[collection]
    ]
    if not substantive_additions:
        raise InputError("Patch must add at least one node, edge, merge, conflict, or gap; a change-log-only patch is not a graph update.")
    node_map = {item.get("id"): item for item in graph.get("nodes", []) if isinstance(item, dict)}
    for merge in graph.get("alias_merges", [])[-len(added["alias_merges"]):] if added["alias_merges"] else []:
        alias = node_map.get(merge.get("alias_node_id"))
        canonical_id = merge.get("canonical_node_id")
        if alias is not None:
            if alias.get("merged_into") not in {None, canonical_id}:
                raise InputError(f"Alias merge {merge['id']} conflicts with the alias node's existing merged_into value.")
            alias["merged_into"] = canonical_id
    change_id = "h:apply-" + sha256_text(previous_sha256 + canonical_bytes(patch).decode("utf-8"))[:16]
    if any(item.get("id") == change_id for item in graph.get("change_log", []) if isinstance(item, dict)):
        raise InputError(f"Deterministic apply change ID {change_id} already exists; do not reapply the same patch.")
    graph.setdefault("change_log", []).append({
        "id": change_id,
        "action": "apply_patch",
        "target_ids": sorted(substantive_additions),
        "description": "Applied an append-only source-scoped patch after verifying the exact previous graph hash.",
    })
    return graph, {"added_ids": added, "change_id": change_id}


def apply_command(args: argparse.Namespace, index: dict[str, Any]) -> int:
    previous_path = resolved(args.previous_graph)
    graph_path = resolved(args.graph)
    output_dir = resolved(args.output)
    previous_sha256 = sha256_file(previous_path)
    status: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "previous_graph_path": str(previous_path),
        "previous_graph_sha256": previous_sha256,
        "graph_path": str(graph_path),
        "status": "failed",
        "valid": False,
    }
    if graph_path == previous_path:
        raise InputError("apply requires distinct --graph and --previous-graph paths; the prior snapshot is never overwritten.")
    if graph_path.exists():
        raise InputError(f"Refusing to overwrite apply target {graph_path}; choose a new versioned graph path.")
    previous = read_json(previous_path)
    previous_report = validate_graph(previous, index)
    if not previous_report["valid"]:
        previous_report["errors"] = ["Previous graph is invalid: " + item for item in previous_report["errors"]]
        write_json(output_dir / "validation.json", previous_report)
        status["errors"] = previous_report["errors"]
        write_json(output_dir / "apply-status.json", status)
        return 2
    try:
        graph, details = apply_graph_patch(previous, read_json(resolved(args.patch)), previous_sha256, index)
    except InputError as exc:
        status["errors"] = [str(exc)]
        write_json(output_dir / "apply-status.json", status)
        return 2
    report = validate_graph(graph, index, previous)
    report["prospective_graph_canonical_sha256"] = sha256_text(canonical_bytes(graph).decode("utf-8"))
    write_json(output_dir / "validation.json", report)
    status.update(details)
    if not report["valid"]:
        status["validation"] = report
        status["errors"] = report["errors"]
        write_json(output_dir / "apply-status.json", status)
        return 2
    write_json(graph_path, graph)
    report["graph_sha256"] = sha256_file(graph_path)
    write_json(output_dir / "validation.json", report)
    status["validation"] = report
    status["graph_sha256"] = report["graph_sha256"]
    status["status"] = "applied"
    status["valid"] = True
    status["retained_prior_ids"] = {
        collection: len(previous.get(collection, [])) for collection in PATCH_COLLECTIONS
    }
    write_json(output_dir / "apply-status.json", status)
    write_json(output_dir / "material-index.json", index)
    return 0


def case_output_contract(case: dict[str, Any]) -> Any:
    if "output_contract" in case:
        return case.get("output_contract")
    for container in ("task", "case"):
        nested = case.get(container)
        if isinstance(nested, dict) and "output_contract" in nested:
            return nested.get("output_contract")
    return None


def contract_type(spec: Any) -> str:
    if isinstance(spec, dict):
        declared = spec.get("type")
        if isinstance(declared, str):
            return declared.lower()
        if "properties" in spec or "fields" in spec:
            return "object"
        return "object"
    if isinstance(spec, list):
        return "array"
    if isinstance(spec, bool):
        return "boolean"
    if isinstance(spec, int):
        return "integer"
    if isinstance(spec, float):
        return "number"
    if spec is None:
        return "null"
    if isinstance(spec, str):
        lowered = spec.strip().lower()
        aliases = {"str": "string", "dict": "object", "list": "array", "bool": "boolean", "int": "integer", "float": "number"}
        return aliases.get(lowered, lowered if lowered in {"string", "object", "array", "boolean", "number", "integer", "null"} else "string")
    return "unknown"


def contract_properties(spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict):
        return {}
    if isinstance(spec.get("properties"), dict):
        return spec["properties"]
    if isinstance(spec.get("fields"), dict):
        return spec["fields"]
    if "type" in spec:
        return {}
    return spec


def contract_default(spec: Any) -> Any:
    kind = contract_type(spec)
    if kind == "object":
        return {key: contract_default(value) for key, value in contract_properties(spec).items()}
    if kind == "array":
        return []
    if kind == "boolean":
        return False
    if kind in {"number", "integer"}:
        return None  # No invented zero-valued scientific result; populate before finalization.
    if kind == "null":
        return None
    if isinstance(spec, dict) and isinstance(spec.get("enum"), list) and "partial" in spec["enum"]:
        return "partial"
    return ""


def check_contract_value(value: Any, spec: Any, path: str, errors: list[str]) -> None:
    kind = contract_type(spec)
    valid = {
        "string": isinstance(value, str),
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "boolean": isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "null": value is None,
        "any": True,
        "unknown": False,
    }.get(kind, False)
    if not valid:
        errors.append(f"{path}: expected {kind}, found {type(value).__name__}.")
        return
    if isinstance(spec, dict) and isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        errors.append(f"{path}: value is not in the contract enum {spec['enum']}.")
    if kind == "object":
        for key, child_spec in contract_properties(spec).items():
            child_path = f"{path}.{key}"
            if not isinstance(value, dict) or key not in value:
                errors.append(f"{child_path}: original output_contract field is missing.")
            else:
                check_contract_value(value[key], child_spec, child_path, errors)
    elif kind == "array" and isinstance(spec, dict) and "items" in spec:
        for position, item in enumerate(value):
            check_contract_value(item, spec["items"], f"{path}[{position}]", errors)


def check_result_contract(result: Any, contract: Any) -> list[str]:
    errors: list[str] = []
    if isinstance(contract, list) and all(isinstance(item, str) for item in contract):
        contract = {item: {"type": "any"} for item in contract}
    if not isinstance(result, dict):
        return ["result.json root must be an object."]
    if not isinstance(contract, dict):
        return ["case output_contract must be an object (or a list of field names); no field names were inferred."]
    if (isinstance(contract.get("properties"), dict) or isinstance(contract.get("fields"), dict)):
        check_contract_value(result, contract, "$", errors)
    else:
        for key, spec in contract.items():
            if key not in result:
                errors.append(f"$.{key}: original output_contract field is missing.")
            else:
                check_contract_value(result[key], spec, f"$.{key}", errors)
    return errors


def init_result_command(args: argparse.Namespace) -> int:
    case_path = resolved(args.case)
    output_dir = resolved(args.output)
    result_path = output_dir / "result.json"
    if result_path.exists():
        raise InputError(f"Refusing to overwrite existing partial result {result_path}; update it explicitly and preserve its contract fields.")
    case = read_json(case_path)
    initialization_errors: list[str] = []
    if not isinstance(case, dict):
        raise InputError("case.json root must be an object; no result was fabricated.")
    case_id = string_value(case.get("case_id"))
    if case_id is None:
        initialization_errors.append("case.json lacks a non-empty root case_id.")
        case_id = ""
    contract = case_output_contract(case)
    if contract is None:
        initialization_errors.append("case.json lacks output_contract; only the minimal honest partial envelope was created.")
        result: dict[str, Any] = {}
    elif isinstance(contract, list) and all(isinstance(item, str) for item in contract):
        result = {item: "" for item in contract}
    elif isinstance(contract, dict):
        result = contract_default(contract)
    else:
        initialization_errors.append("output_contract is not a supported object/field-list; only the minimal partial envelope was created.")
        result = {}
    result["case_id"] = case_id
    result["status"] = "partial"
    for key in ("sources", "uncertainties", "errors", "change_records"):
        if not isinstance(result.get(key), list):
            result[key] = []
    if not isinstance(result.get("artifacts"), dict):
        result["artifacts"] = {}
    result["uncertainties"].append("Partial result initialized before graph population and executed queries; replace this note with exact remaining limits when finalizing.")
    result["errors"].extend(initialization_errors)
    write_json(result_path, result)
    report = {
        "tool_version": TOOL_VERSION,
        "case_path": str(case_path),
        "result_path": str(result_path),
        "status": "partial",
        "contract_present": contract is not None,
        "initialization_errors": initialization_errors,
        "note": "All recognized original output_contract fields are present with neutral placeholders; numeric values remain null until read from evidence.",
    }
    write_json(output_dir / "contract-report.json", report)
    return 2 if initialization_errors else 0


def finalize_command(
    args: argparse.Namespace, index: dict[str, Any], graph: Any, report: dict[str, Any], graph_path: Path
) -> int:
    output_dir = resolved(args.output)
    result_path = resolved(args.result)
    case_path = resolved(args.case)
    errors = list(report["errors"])
    graph_sha256 = sha256_file(graph_path)
    report["graph_sha256"] = graph_sha256
    write_json(output_dir / "validation.json", report)
    write_json(output_dir / "material-index.json", index)
    if isinstance(graph, dict):
        for collection in ("nodes", "edges"):
            for record in graph.get(collection, []):
                if not string_value(record.get("source_id")):
                    errors.append(f"Final v2 {collection} record {record.get('id')!r} lacks explicit source_id; use apply or add the evidenced scope.")
        for collection in ("alias_merges", "conflicts"):
            for record in graph.get(collection, []):
                if "source_ids" not in record:
                    errors.append(f"Final v2 {collection} record {record.get('id')!r} lacks explicit source_ids decision scope.")
        if not graph.get("nodes") or not graph.get("edges"):
            errors.append("Final graph must contain substantive nodes and edges; an initialized empty graph is not a completed case.")
        if set(report.get("source_coverage", [])) != {item["source_id"] for item in index["sources"]}:
            errors.append("Final substantive node/edge evidence must cover both independent papers.")
    else:
        graph = {}
    case = read_json(case_path)
    result = read_json(result_path)
    contract = case_output_contract(case) if isinstance(case, dict) else None
    if contract is None:
        errors.append("The original case output_contract is missing; finalization cannot claim contract compliance.")
    else:
        errors.extend(check_result_contract(result, contract))
    actual_case_id = string_value(case.get("case_id")) if isinstance(case, dict) else None
    if not isinstance(result, dict) or result.get("case_id") != actual_case_id or actual_case_id is None:
        errors.append("result.json case_id must exactly match the non-empty root case_id in case.json.")
    if not isinstance(result, dict) or not string_value(result.get("status")):
        errors.append("result.json must retain an honest non-empty status, including partial when limits remain.")
    if isinstance(result, dict):
        if not isinstance(result.get("artifacts"), dict):
            errors.append("Standard result artifacts must be an object so actual artifact hashes cannot be ambiguous.")
        for key in ("sources", "change_records", "uncertainties"):
            if not isinstance(result.get(key), list):
                errors.append(f"Standard result {key} must be a list; preserve the initialized envelope type.")
    summary_path = resolved(args.query_summary) if getattr(args, "query_summary", None) else output_dir / "query-results.json"
    query_results: list[dict[str, Any]] = []
    try:
        summary = read_json(summary_path)
        if not isinstance(summary, dict):
            raise InputError("query-results.json root must be an object.")
        if summary.get("graph_sha256") != graph_sha256:
            errors.append("Executed queries are not bound to the current graph bytes; rerun query after the last graph edit.")
        if summary.get("material_sha256") != index["material_sha256"]:
            errors.append("Executed queries are not bound to the current material.json.")
        names = summary.get("result_files")
        if not isinstance(names, list) or summary.get("query_count") != len(names):
            errors.append("Query summary count/result_files are inconsistent.")
            names = []
        artifact_hashes = {
            item.get("path"): item.get("sha256")
            for item in summary.get("result_artifacts", []) if isinstance(item, dict)
        } if isinstance(summary.get("result_artifacts", []), list) else {}
        for name in names:
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".json"):
                errors.append(f"Unsafe or invalid query result filename {name!r}.")
                continue
            path = summary_path.parent / name
            item = read_json(path)
            if artifact_hashes.get(name) != sha256_file(path):
                errors.append(f"Query result {name} is missing a matching v2 SHA-256 binding.")
            if not isinstance(item, dict) or item.get("graph_id") != graph.get("graph_id"):
                errors.append(f"Query result {name} is not a valid result for this graph.")
                continue
            if not isinstance(item.get("evidence"), list) or any(not isinstance(evidence, dict) for evidence in item.get("evidence", [])):
                errors.append(f"Query result {name} has malformed evidence; rerun the query instead of editing it.")
                continue
            query_results.append(item)
        substantive_evidence = [
            evidence for item in query_results for evidence in item.get("evidence", [])
            if evidence.get("owner_kind") in {"node", "edge"}
        ]
        query_sources = {item.get("source_id") for item in substantive_evidence if isinstance(item.get("source_id"), str)}
        evidence_query_count = sum(
            any(evidence.get("owner_kind") in {"node", "edge"} for evidence in item.get("evidence", []))
            for item in query_results
        )
        if len(query_results) < 3:
            errors.append("Fewer than three queries actually executed with readable per-query results.")
        if evidence_query_count < 2:
            errors.append("At least two executed queries must return substantive node/edge evidence; one honest negative probe is allowed.")
        if query_sources != {item["source_id"] for item in index["sources"]}:
            errors.append("Executed positive query evidence must cover both independent papers.")
        if not summary.get("case_query_requirements_met"):
            errors.append("query-results.json marks the case query requirements incomplete; add real evidence-bearing queries rather than renaming empty probes.")
    except (ReadWriteError, InputError) as exc:
        summary = {}
        errors.append(f"Cannot verify executed queries: {exc}")
    if report["valid"]:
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
    finalization: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "status": "failed",
        "valid": False,
        "case_id": actual_case_id,
        "result_path": str(result_path),
        "graph_path": str(graph_path),
        "graph_sha256": graph_sha256,
        "query_summary_path": str(summary_path),
        "errors": list(dict.fromkeys(errors)),
    }
    if errors:
        write_json(output_dir / "finalization.json", finalization)
        return 2
    artifacts = copy.deepcopy(result.get("artifacts", {}))
    artifact_paths = {
        "graph": output_dir / "graph.json",
        "graph_export": output_dir / "graph-export.json",
        "material_index": output_dir / "material-index.json",
        "validation": output_dir / "validation.json",
        "query_summary": summary_path,
    }
    artifacts.update({
        key: {"path": str(path), "sha256": sha256_file(path)}
        for key, path in artifact_paths.items()
    })
    artifacts["queries"] = [
        {
            "path": str(summary_path.parent / name),
            "sha256": sha256_file(summary_path.parent / name),
            "query_id": item.get("query_id"),
            "status": item.get("status"),
        }
        for name, item in zip(summary["result_files"], query_results)
    ]
    result["sources"] = source_catalog(index)
    result["artifacts"] = artifacts
    result["change_records"] = copy.deepcopy(graph.get("change_log", []))
    if not isinstance(result.get("uncertainties"), list):
        result["uncertainties"] = []
    limits = list(index.get("warnings", [])) + [
        f"{gap.get('status')}: {gap.get('description')}" for gap in graph.get("gaps", [])
    ]
    result["uncertainties"] = list(dict.fromkeys(result["uncertainties"] + limits))
    post_errors = check_result_contract(result, contract)
    if post_errors:
        finalization["errors"] = post_errors
        finalization["errors"].append("Standard final metadata did not satisfy the original field shapes; populate the contract explicitly and rerun finalize.")
        write_json(output_dir / "finalization.json", finalization)
        return 2
    if result["status"] == "partial" and not result["uncertainties"]:
        finalization["errors"] = ["A partial result must state its exact remaining uncertainty or graph gap."]
        write_json(output_dir / "finalization.json", finalization)
        return 2
    write_json(result_path, result)
    finalization["valid"] = True
    finalization["status"] = "finalized_partial" if result["status"] == "partial" else "finalized"
    finalization["result_sha256"] = sha256_file(result_path)
    finalization["query_count"] = len(query_results)
    finalization["source_coverage"] = sorted(report["source_coverage"])
    write_json(output_dir / "finalization.json", finalization)
    return 0


def add_common_material_graph(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--material", required=True, help="Path to material.json (or a supported material JSON).")
    parser.add_argument("--graph", required=True, help="Path to the editable graph JSON.")
    parser.add_argument("--output", required=True, help="Directory for machine-readable command outputs.")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent-populated literature graphs with exact paragraph evidence.")
    parser.add_argument("--version", action="version", version=f"evidence-graph {TOOL_VERSION}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    result_init_parser = subparsers.add_parser("init-result", help="Create an honest partial result containing every original output_contract field.")
    result_init_parser.add_argument("--case", required=True, help="Path to the actual case.json.")
    result_init_parser.add_argument("--output", required=True, help="Output directory; result.json must not already exist.")
    init_parser = subparsers.add_parser("init", help="Index literal paragraphs and create a new empty graph.")
    add_common_material_graph(init_parser)
    validate_parser = subparsers.add_parser("validate", help="Validate a graph and optionally check incremental identity preservation.")
    add_common_material_graph(validate_parser)
    validate_parser.add_argument("--previous-graph", help="Optional prior graph; existing identities and evidence must be preserved.")
    apply_parser = subparsers.add_parser("apply", help="Transactionally append a source-scoped patch to a hash-bound prior graph.")
    add_common_material_graph(apply_parser)
    apply_parser.add_argument("--previous-graph", required=True, help="Prior graph snapshot; never overwritten.")
    apply_parser.add_argument("--patch", required=True, help="JSON patch with base_graph_sha256 and record additions.")
    query_parser = subparsers.add_parser("query", help="Execute a JSON query list and write one evidence-bearing result per query.")
    add_common_material_graph(query_parser)
    query_parser.add_argument("--query", required=True, help="Path to the JSON query list.")
    export_parser = subparsers.add_parser("export", help="Validate and export readable deterministic JSON.")
    add_common_material_graph(export_parser)
    finalize_parser = subparsers.add_parser("finalize", help="Verify original result fields, graph-bound queries, and both-paper coverage; export final artifacts.")
    add_common_material_graph(finalize_parser)
    finalize_parser.add_argument("--case", required=True, help="Path to the actual case.json with case_id/output_contract.")
    finalize_parser.add_argument("--result", required=True, help="Agent-updated result.json; never replaces the original contract.")
    finalize_parser.add_argument("--query-summary", help="Defaults to OUTPUT/query-results.json.")
    finalize_parser.add_argument("--previous-graph", help="Optional prior snapshot for the final append-only increment check.")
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
    if args.command == "init-result":
        return init_result_command(args)
    material_path = resolved(args.material)
    output_dir = resolved(args.output)
    index = build_material_index(material_path)
    if args.command == "apply":
        return apply_command(args, index)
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
            "tool_version": TOOL_VERSION,
            "graph_path": str(graph_path),
            "graph_sha256": sha256_file(graph_path),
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
    report["graph_sha256"] = sha256_file(graph_path)
    if args.command == "finalize":
        return finalize_command(args, index, graph, report, graph_path)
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
        substantive_evidence = [
            evidence for result in results for evidence in result.get("evidence", [])
            if evidence.get("owner_kind") in {"node", "edge"}
        ]
        query_sources = {item.get("source_id") for item in substantive_evidence if isinstance(item.get("source_id"), str)}
        required_sources = {item["source_id"] for item in index["sources"]}
        evidence_query_count = sum(
            any(evidence.get("owner_kind") in {"node", "edge"} for evidence in result.get("evidence", []))
            for result in results
        )
        requirements = {
            "at_least_three_executed": len(results) >= 3,
            "at_least_two_with_substantive_evidence": evidence_query_count >= 2,
            "both_papers_in_substantive_query_evidence": query_sources == required_sources,
        }
        result_files = [f"query-{position:02d}.json" for position in range(1, len(results) + 1)]
        summary = {
            "schema_version": SCHEMA_VERSION,
            "tool_version": TOOL_VERSION,
            "status": "completed" if all(requirements.values()) else "incomplete_case_query_set",
            "graph_path": str(graph_path),
            "graph_sha256": sha256_file(graph_path),
            "material_sha256": index["material_sha256"],
            "paragraph_index_sha256": index["paragraph_index_sha256"],
            "query_path": str(query_path),
            "query_sha256": sha256_file(query_path),
            "query_count": len(results),
            "at_least_three_queries": len(results) >= 3,
            "evidence_bearing_query_count": evidence_query_count,
            "query_source_coverage": sorted(source for source in query_sources if source),
            "missing_query_source_coverage": sorted(required_sources - query_sources),
            "case_query_requirements": requirements,
            "case_query_requirements_met": all(requirements.values()),
            "result_files": result_files,
            "result_artifacts": [
                {"path": name, "sha256": sha256_file(output_dir / name)} for name in result_files
            ],
            "statuses": {result["query_id"]: result["status"] for result in results},
            "empty_or_uncertain_queries": [result["query_id"] for result in results if result["status"] in {"empty", "uncertain"}],
            "note": "Every per-query file contains a subgraph and exact evidence; empty/uncertain results are honest outcomes, but finalize rejects an incomplete case query set.",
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
