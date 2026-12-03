#!/usr/bin/env python3
"""Check case_id, original output_contract fields/types, and required run metadata.

Usage: python3 scripts/check_result.py --case /input/case.json --result /app/output/result.json
Optional evidence input: --document /app/work/extracted/document.json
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
    return " ".join(text.split()) if isinstance(text, str) else ""


def add_evidence_record(records, item, fallback_page, text=None):
    if not isinstance(item, dict):
        raise ValueError("document evidence entries must be objects")
    identifier = item.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("document evidence entry has no nonempty string id")
    if identifier in records:
        raise ValueError(f"duplicate document evidence id: {identifier!r}")
    records[identifier] = {
        "page": item.get("page", fallback_page),
        "bbox": item.get("bbox"),
        "text": item.get("text", "") if text is None else text,
    }


def document_records(document):
    pages = document.get("pages")
    if not isinstance(pages, list):
        raise ValueError("document.json must contain an array-valued pages field")
    records = {}
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError("document pages must be objects")
        page_number = page.get("page")
        for block in page.get("blocks", []):
            add_evidence_record(records, block, page_number)
            for line in block.get("lines", []):
                add_evidence_record(records, line, block.get("page", page_number))
        for table in page.get("table_candidates", []):
            if not isinstance(table, dict):
                raise ValueError("document table candidates must be objects")
            text = "\n".join(
                "\t".join(cell.get("text", "") for cell in row.get("cells", []) if isinstance(cell, dict))
                for row in table.get("rows", []) if isinstance(row, dict))
            add_evidence_record(records, table, page_number, text)
        for formula in page.get("formula_candidates", []):
            add_evidence_record(records, formula, page_number)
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
        if (isinstance(value["source_ids"], list) and value["source_ids"] and
                all(isinstance(item, str) and item for item in value["source_ids"])):
            source_ids.extend(value["source_ids"])
        else:
            errors.append(f"{path}.source_ids must be a nonempty array of nonempty strings")
    source_ids = list(dict.fromkeys(source_ids))
    references = len(source_ids)
    for source_id in source_ids:
        record = records.get(source_id)
        if record is None:
            errors.append(f"{path}: unknown source_id {source_id!r}")
            continue
        if len(source_ids) == 1 and "page" in value and value["page"] != record.get("page"):
            errors.append(f"{path}: page {value['page']!r} does not match {source_id} page {record.get('page')!r}")
        if len(source_ids) == 1 and "bbox" in value:
            box = value["bbox"]
            expected = record.get("bbox")
            valid_box = (isinstance(box, list) and len(box) == 4 and
                         all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in box))
            valid_expected = (isinstance(expected, list) and len(expected) == 4 and
                              all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in expected))
            if (not valid_box or not valid_expected or
                    any(abs(float(item) - float(other)) > 0.01 for item, other in zip(box, expected))):
                errors.append(f"{path}: bbox does not match {source_id}")
    if "quote" in value:
        quote = normalize_quote(value["quote"])
        if not quote:
            errors.append(f"{path}.quote must be a nonempty string")
        elif source_ids and not any(quote in normalize_quote(records[source_id].get("text", ""))
                                    for source_id in source_ids if source_id in records):
            errors.append(f"{path}: quote is not an exact whitespace-normalized substring of the referenced source")
    for key, item in value.items():
        if key in ("source_id", "source_ids", "quote"):
            continue
        nested_errors, nested_count = evidence_errors(item, records, f"{path}.{key}")
        errors.extend(nested_errors)
        references += nested_count
    return errors, references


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
        errors.extend(evidence_failures)
        report["evidence_reference_count"] = reference_count
        report["evidence_record_count"] = len(records)
        if result.get("status") == "success" and reference_count == 0:
            errors.append("success with a document requires at least one source_id/source_ids reference")
        report["valid"] = not errors
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    parser.add_argument("--document", type=Path, help="Optional extracted document.json for evidence verification")
    args = parser.parse_args(argv)
    try:
        case = load_json(args.case)
        result = load_json(args.result)
        records = document_records(load_json(args.document)) if args.document else None
        report = validate(case, result, records)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        print(json.dumps({"valid": False, "errors": [str(exc)],
                          "action": "inspect the actual case/result schema and validate unsupported shapes manually"},
                         ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
