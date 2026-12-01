#!/usr/bin/env python3
"""Check contract fields, run metadata, source evidence, and declared artifacts.

Usage: python3 scripts/check_result.py --case /input/case.json --result /app/output/result.json
Optional evidence inputs: --document /app/work/extracted/document.json --evidence-index /app/output/evidence_index.json
Exit 0: checks passed. Exit 1: validation errors. Exit 2: unreadable input or unsupported contract.
This checker supplements, rather than replaces, scientific and visual verification.
"""

import argparse
import json
import sys
from pathlib import Path

STATUSES = {"success", "partial", "unable_to_determine", "refused", "failed"}
TYPE_NAMES = {"string", "number", "integer", "boolean", "array", "object", "null"}


def load_json(path):
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            value = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def extract_fields(contract):
    if contract is None:
        raise ValueError("case.json has no top-level output_contract")
    if isinstance(contract, list):
        fields = {}
        for index, item in enumerate(contract):
            if isinstance(item, str):
                fields[item] = {}
            elif isinstance(item, dict):
                name = next((item[key] for key in ("name", "key", "field", "id") if isinstance(item.get(key), str)), None)
                if not name:
                    raise ValueError(f"unsupported output_contract list item at index {index}: no name/key/field/id")
                fields[name] = item
            else:
                raise ValueError(f"unsupported output_contract list item at index {index}")
        return fields
    if not isinstance(contract, dict):
        raise ValueError("unsupported output_contract: expected an object or list")
    if "fields" in contract:
        return extract_fields(contract["fields"])
    if "properties" in contract:
        properties = contract["properties"]
        if not isinstance(properties, dict):
            raise ValueError("output_contract.properties must be an object")
        return dict(properties)
    if any(key in contract for key in ("type", "required", "$schema")):
        raise ValueError("unsupported JSON Schema wrapper without fields/properties; inspect it manually")
    return dict(contract)


def expected_types(spec):
    value = spec
    if isinstance(spec, dict):
        value = spec.get("type")
    if isinstance(value, str) and value in TYPE_NAMES:
        return [value]
    if isinstance(value, list) and value and all(isinstance(item, str) and item in TYPE_NAMES for item in value):
        return value
    return []


def matches_type(value, expected):
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def normalize_quote(text):
    import re
    return re.sub(r"\s+", " ", text or "").strip()


def document_records(document):
    records = {}
    for page in document.get("pages", []):
        for block in page.get("blocks", []):
            records[block["id"]] = {"kind": "block", "page": block.get("page"), "bbox": block.get("bbox"),
                                    "text": block.get("text", "")}
            for line in block.get("lines", []):
                records[line["id"]] = {"kind": "line", "page": block.get("page"), "bbox": line.get("bbox"),
                                       "text": line.get("text", "")}
        for table in page.get("table_candidates", []):
            text = "\n".join("\t".join(cell.get("text", "") for cell in row.get("cells", []))
                             for row in table.get("rows", []))
            records[table["id"]] = {"kind": "table", "page": table.get("page"), "bbox": table.get("bbox"), "text": text}
        for formula in page.get("formula_candidates", []):
            records[formula["id"]] = {"kind": "embedded_formula", "page": formula.get("page"),
                                      "bbox": formula.get("bbox"), "text": formula.get("text", "")}
    return records


def evidence_errors(value, records, path="$"):
    errors = []
    references = 0
    if isinstance(value, list):
        for index, item in enumerate(value):
            nested_errors, nested_count = evidence_errors(item, records, f"{path}[{index}]")
            errors.extend(nested_errors)
            references += nested_count
        return errors, references
    if not isinstance(value, dict):
        return errors, references
    source_ids = []
    if "source_id" in value:
        if isinstance(value["source_id"], str) and value["source_id"]:
            source_ids.append(value["source_id"])
        else:
            errors.append(f"{path}.source_id must be a nonempty string")
    if "source_ids" in value:
        if isinstance(value["source_ids"], list) and all(isinstance(item, str) and item for item in value["source_ids"]):
            source_ids.extend(value["source_ids"])
        else:
            errors.append(f"{path}.source_ids must be an array of nonempty strings")
    for source_id in dict.fromkeys(source_ids):
        references += 1
        record = records.get(source_id)
        if record is None:
            errors.append(f"{path}: unknown source_id {source_id!r}")
            continue
        if value.get("page") is not None and value.get("page") != record.get("page"):
            errors.append(f"{path}: page {value.get('page')!r} does not match {source_id} page {record.get('page')!r}")
        if value.get("bbox") is not None:
            box = value["bbox"]
            expected = record.get("bbox")
            if (not isinstance(box, list) or len(box) != 4 or not isinstance(expected, list) or len(expected) != 4 or
                    any(not isinstance(item, (int, float)) or isinstance(item, bool) for item in box) or
                    any(abs(float(item) - float(other)) > 0.01 for item, other in zip(box, expected))):
                errors.append(f"{path}: bbox does not match {source_id}")
        if "quote" in value:
            if not isinstance(value["quote"], str) or not normalize_quote(value["quote"]):
                errors.append(f"{path}: quote must be a nonempty string")
            elif normalize_quote(value["quote"]) not in normalize_quote(record.get("text", "")):
                errors.append(f"{path}: quote is not an exact whitespace-normalized substring of {source_id}")
    for key, item in value.items():
        if key in ("source_id", "source_ids", "quote"):
            continue
        nested_errors, nested_count = evidence_errors(item, records, f"{path}.{key}")
        errors.extend(nested_errors)
        references += nested_count
    return errors, references


def artifact_errors(result, result_path):
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, dict):
        return []
    errors = []
    for name, location in artifacts.items():
        if not isinstance(location, str) or not location:
            errors.append(f"artifact {name!r} must have a nonempty path string")
            continue
        path = Path(location)
        if not path.is_absolute():
            path = result_path.parent / path
        if not path.is_file():
            errors.append(f"artifact {name!r} is not a readable file: {location}")
        elif path.suffix.lower() == ".json":
            try:
                with path.open("r", encoding="utf-8-sig") as handle:
                    json.load(handle)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"artifact {name!r} is not readable JSON: {exc}")
    return errors


def validate(case, result, records=None):
    errors = []
    warnings = []
    if "case_id" not in case:
        raise ValueError("case.json has no top-level case_id; inspect the actual input schema manually")
    if result.get("case_id") != case["case_id"]:
        errors.append(f"case_id mismatch: expected {case['case_id']!r}, got {result.get('case_id')!r}")
    fields = extract_fields(case.get("output_contract"))
    checked_types = []
    for name, spec in fields.items():
        if name not in result:
            errors.append(f"missing original output_contract field: {name}")
            continue
        types = expected_types(spec)
        if isinstance(spec, dict) and "type" in spec and not types:
            raise ValueError(f"unsupported declared type for field {name!r}: {spec.get('type')!r}")
        if types and not any(matches_type(result[name], expected) for expected in types):
            errors.append(f"field {name!r} has type {type(result[name]).__name__}; expected one of {types}")
        if types:
            checked_types.append(name)
        if result[name] is None and "null" not in types and types:
            errors.append(f"field {name!r} is null")
    for name in ("status", "sources", "uncertainty", "change_records"):
        if name not in result:
            errors.append(f"missing required runtime metadata field: {name}")
    if "status" in result:
        if not isinstance(result["status"], str) or result["status"] not in STATUSES:
            errors.append(f"status must be one of {sorted(STATUSES)}")
    for name in ("sources", "uncertainty", "change_records"):
        if name in result and not isinstance(result[name], list):
            errors.append(f"{name} must be an array")
    if result.get("status") == "partial" and not result.get("uncertainty"):
        errors.append("partial result must identify its limits in a nonempty uncertainty array")
    if result.get("status") == "success":
        if not result.get("sources"):
            warnings.append("success has an empty sources array; confirm that the task requires no document evidence")
        if result.get("uncertainty"):
            warnings.append("success has nonempty uncertainty; confirm that none is an unresolved requested-output gap")
    report = {"valid": not errors, "case_id": case["case_id"], "contract_field_count": len(fields),
              "type_checked_fields": checked_types, "errors": errors, "warnings": warnings}
    if records is not None:
        evidence_failures, reference_count = evidence_errors(result, records)
        report["errors"].extend(evidence_failures)
        report["evidence_reference_count"] = reference_count
        report["evidence_record_count"] = len(records)
        if result.get("status") == "success" and reference_count == 0:
            report["errors"].append("success with a document requires at least one resolvable source_id/source_ids reference")
        report["valid"] = not report["errors"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    parser.add_argument("--document", type=Path, help="Optional extracted document.json for evidence verification")
    parser.add_argument("--evidence-index", type=Path, help="Optional evidence_index.json, including section/pack IDs")
    args = parser.parse_args(argv)
    try:
        case = load_json(args.case)
        result = load_json(args.result)
        records = None
        if args.document or args.evidence_index:
            records = {}
            if args.document:
                records.update(document_records(load_json(args.document)))
            if args.evidence_index:
                index = load_json(args.evidence_index)
                if not isinstance(index.get("records"), dict):
                    raise ValueError("evidence index must contain an object-valued records field")
                records.update(index["records"])
        report = validate(case, result, records)
        if records is not None:
            report["errors"].extend(artifact_errors(result, args.result))
            report["valid"] = not report["errors"]
    except (ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"valid": False, "errors": [str(exc)],
                          "action": "inspect the actual case/result schema and validate unsupported shapes manually"},
                         ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
