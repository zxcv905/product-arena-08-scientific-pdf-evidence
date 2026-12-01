#!/usr/bin/env python3
"""Query reading_pack.json by section or literal text without loading raw word arrays."""

import argparse
import json
from pathlib import Path
import sys


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def compact(text):
    return " ".join((text or "").split())


def add_match(items, value, section=None):
    if not isinstance(value, dict):
        return
    text = value.get("text") or value.get("caption") or value.get("caption_text") or value.get("title")
    if not isinstance(text, str):
        return
    item = dict(value)
    item["match_text"] = text
    if section:
        item.setdefault("section_id", section["id"])
        item["section_title"] = section["title"]
    items.append(item)


def searchable_items(pack):
    items = []
    front = pack.get("front_matter", {})
    add_match(items, front.get("title"))
    for key in ("authors", "affiliations", "contacts", "other_blocks"):
        for value in front.get(key, []):
            add_match(items, value)
    for key in ("abstract", "keywords"):
        for value in front.get(key, {}).get("content", []):
            add_match(items, value)
    for section in pack.get("sections", []):
        add_match(items, {"source_id": section.get("heading_source_ids", [None])[-1],
                          "page": section["page_start"], "bbox": section["heading_bbox"],
                          "text": ((section.get("number") + " ") if section.get("number") else "") + section["title"],
                          "kind": "section_heading"}, section)
        for value in section.get("content", []):
            add_match(items, value, section)
    for key in ("tables", "figures", "formulas"):
        for value in pack.get(key, []):
            if "source_id" not in value:
                value = dict(value)
                value["source_id"] = value.get("id")
            add_match(items, value)
    return items


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--section", help="Section ID, exact number, or case-insensitive title substring")
    group.add_argument("--search", help="Literal case-insensitive text; no regular expression is applied")
    parser.add_argument("--max-results", type=int, default=20)
    parser.add_argument("--output", type=Path, help="Optional UTF-8 JSON result file")
    args = parser.parse_args(argv)
    if not 1 <= args.max_results <= 100:
        print("error: max-results must be between 1 and 100", file=sys.stderr)
        return 2
    try:
        pack = read_json(args.pack)
        if not isinstance(pack, dict) or not isinstance(pack.get("sections"), list):
            raise ValueError("reading pack must be an object with a sections array")
        if args.section is not None:
            needle = args.section.casefold()
            matches = [section for section in pack["sections"]
                       if args.section == section.get("id") or args.section == str(section.get("number") or "")
                       or needle in section.get("title", "").casefold()]
            result = {"query": {"section": args.section}, "match_count": len(matches), "sections": matches,
                      "note": "Section results include exact content blocks with source IDs."}
        else:
            needle = args.search.casefold()
            matches = [item for item in searchable_items(pack) if needle in item["match_text"].casefold()]
            limited = matches[:args.max_results]
            for item in limited:
                item.pop("match_text", None)
            result = {"query": {"literal_search": args.search}, "match_count": len(matches),
                      "returned_count": len(limited), "truncated": len(matches) > len(limited), "matches": limited,
                      "note": "Use source_id with evidence_index.json; inspect the original page before consequential use."}
        encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(encoded, encoding="utf-8", newline="\n")
            print(json.dumps({"match_count": result["match_count"], "output": str(args.output)}, ensure_ascii=False))
        else:
            print(encoded, end="")
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"error: cannot query reading pack: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
