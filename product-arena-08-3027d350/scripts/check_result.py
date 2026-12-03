#!/usr/bin/env python3
"""Check case_id, recursively nested original output_contract fields/types, and run metadata.

Usage: python3 scripts/check_result.py --case /input/case.json --result /app/output/result.json
Nested JSON-Schema-like properties/fields and object-array items are checked without
creating, renaming, flattening, or populating any result value.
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


def nested_fields(spec, path):
    """Return declared child fields without interpreting arbitrary prose keys."""
    if not isinstance(spec, dict):
        return {}
    if "fields" in spec:
        return extract_fields(spec["fields"])
    if "properties" in spec:
        properties = spec["properties"]
        if not isinstance(properties, dict):
            raise ValueError(f"nested output_contract field {path!r}: properties must be an object")
        return dict(properties)
    return {}


def child_path(parent, name):
    return f"{parent}.{name}" if parent else name


def validate_value(value, spec, path, errors, checked_types):
    """Validate one present value, then descend only through declared structure."""
    types = expected_types(spec)
    if isinstance(spec, dict) and "type" in spec and not types:
        raise ValueError(f"unsupported declared type for field {path!r}: {spec.get('type')!r}")
    if types:
        checked_types.append(path)
        if not any(matches_type(value, expected) for expected in types):
            errors.append(f"field {path!r} has type {type(value).__name__}; expected one of {types}")
            if value is None and "null" not in types:
                errors.append(f"field {path!r} is null")
            return
    if value is None:
        # A declared null union is valid. With no recognized declared type, retain
        # v1's presence-only behavior rather than manufacturing a nested object.
        return

    children = nested_fields(spec, path)
    if children:
        if not isinstance(value, dict):
            if not types:
                errors.append(f"field {path!r} has type {type(value).__name__}; expected an object for nested output_contract fields")
            return
        for name, child_spec in children.items():
            nested_path = child_path(path, name)
            if name not in value:
                errors.append(f"missing original output_contract field: {nested_path}")
                continue
            validate_value(value[name], child_spec, nested_path, errors, checked_types)

    if isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for index, item in enumerate(value):
            validate_value(item, spec["items"], f"{path}[{index}]", errors, checked_types)


def validate(case, result):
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
        validate_value(result[name], spec, name, errors, checked_types)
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
    return {"valid": not errors, "case_id": case["case_id"], "contract_field_count": len(fields),
            "type_checked_fields": checked_types, "errors": errors, "warnings": warnings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        case = load_json(args.case)
        result = load_json(args.result)
        report = validate(case, result)
    except ValueError as exc:
        print(json.dumps({"valid": False, "errors": [str(exc)],
                          "action": "inspect the actual case/result schema and validate unsupported shapes manually"},
                         ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
