#!/usr/bin/env python3
"""Run a contract-first scientific PDF case and build a task-ready reading pack.

The underlying extractor remains independent. This entry point initializes an honest
result.json before extraction, invokes pdf_extract.py, and organizes its blocks into
front matter, a section tree, tables, figures, formulas, references, and evidence IDs.
All inferred structures remain candidates requiring task-level verification.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from check_result import extract_fields

PACK_SCHEMA = "2.0"
NUMBERED_HEADING = re.compile(r"^((?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)*))(?:\.|\s)\s*(.*)$", re.S)
SPECIAL_HEADINGS = {"abstract", "summary", "keywords", "keyword", "acknowledgements", "acknowledgments"}
REFERENCE_HEADINGS = {"references", "bibliography", "reference"}
FIGURE_START = re.compile(r"^(fig(?:ure)?\.?|图)\s*([A-Z]?\d+)\b", re.I)
FOOTNOTE_START = re.compile(r"^(?:\d{1,2}|[*†‡§])\s+\S")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def compact(text):
    return re.sub(r"\s+", " ", text or "").strip()


def source_ref(block, include_text=True):
    value = {"source_id": block["id"], "page": block["page"], "bbox": block["bbox"]}
    if include_text:
        value["text"] = block["text"]
    return value


def line_role(text):
    value = text.strip()
    if "@" in value or re.search(r"\{[^}]+\}", value):
        return "contact_candidate"
    if re.search(r"\b(?:university|institute|institution|laborator(?:y|ies)|college|department|school|"
                 r"google|openai|deepmind|research|technologies|corp(?:oration)?|inc\.?|ltd\.?)\b", value, re.I):
        return "affiliation_candidate"
    return "author_line_candidate"


def heading_info(block, by_id):
    if "section_heading" not in block.get("candidates", []):
        return None
    group = block.get("section_heading_group")
    if group and group != block["id"]:
        return None
    raw = block["text"].strip()
    number = None
    number_source = block.get("section_number_source_id")
    if number_source and number_source in by_id:
        number = by_id[number_source]["text"].strip().rstrip(".")
    match = NUMBERED_HEADING.match(raw)
    if match and not number:
        number = match.group(1)
        raw = match.group(2).strip()
    title = compact(raw)
    special = title.lower().strip(" :.–—-") if title else ""
    return {
        "number": number,
        "title": title,
        "special": special,
        "source_ids": [value for value in (number_source, block["id"]) if value],
        "page": block["page"],
        "bbox": block["bbox"],
    }


def build_reading_pack(document):
    pages = document["pages"]
    by_id = {block["id"]: block for page in pages for block in page["blocks"]}
    ordered = []
    for page in pages:
        for block_id in page["reading_order"]:
            block = by_id[block_id]
            if block["region"] == "body":
                ordered.append(block)

    abstract_start = next((index for index, block in enumerate(ordered)
                           if (heading_info(block, by_id) or {}).get("special") == "abstract"), None)
    first_numbered = next((index for index, block in enumerate(ordered)
                           if (heading_info(block, by_id) or {}).get("number")), None)
    front_end_candidates = [value for value in (abstract_start, first_numbered) if value is not None]
    front_end = min(front_end_candidates) if front_end_candidates else min(1, len(ordered))
    front_candidates = ordered[:front_end]
    title_block = next((block for block in front_candidates
                        if not block.get("candidates")), None)
    title_index = ordered.index(title_block) if title_block is not None else None
    author_blocks = [] if title_index is None else [
        block for block in ordered[title_index + 1:front_end]
        if "figure_or_table_caption" not in block.get("candidates", []) and "table_cell" not in block.get("candidates", [])
    ]
    front_assigned = {block["id"] for block in ([title_block] if title_block else []) + author_blocks}

    front_matter = {
        "title": source_ref(title_block) if title_block else None,
        "authors": [],
        "affiliations": [],
        "contacts": [],
        "author_affiliation_source_ids": [block["id"] for block in author_blocks],
        "abstract": {"heading_source_id": None, "content": []},
        "keywords": {"heading_source_id": None, "content": []},
        "other_blocks": [],
        "structure_status": "front_matter_roles_are_candidates",
    }
    for block in author_blocks:
        for line in block["lines"]:
            role = line_role(line["text"])
            target = "contacts" if role == "contact_candidate" else "affiliations" if role == "affiliation_candidate" else "authors"
            front_matter[target].append({"source_id": line["id"], "source_block_id": block["id"],
                                         "page": block["page"], "bbox": line["bbox"], "text": line["text"],
                                         "role": role})

    sections = []
    block_section = {}
    stack = []
    mode = "front"
    current = None
    for block in ordered:
        info = heading_info(block, by_id)
        if info:
            special = info["special"]
            if special in ("abstract", "summary"):
                front_matter["abstract"]["heading_source_id"] = block["id"]
                mode = "abstract"
                current = None
                continue
            if special in ("keywords", "keyword"):
                front_matter["keywords"]["heading_source_id"] = block["id"]
                mode = "keywords"
                current = None
                continue
            number = info["number"]
            level = number.count(".") + 1 if number else 1
            node = {
                "id": f"section-{len(sections) + 1:03d}",
                "number": number,
                "title": info["title"],
                "level": level,
                "parent_id": None,
                "children": [],
                "page_start": block["page"],
                "page_end": block["page"],
                "heading_source_ids": info["source_ids"],
                "heading_bbox": info["bbox"],
                "content": [],
                "structure_status": "heading_hierarchy_candidate",
            }
            while stack and stack[-1]["level"] >= level:
                stack.pop()
            if stack:
                node["parent_id"] = stack[-1]["id"]
                stack[-1]["children"].append(node["id"])
            sections.append(node)
            stack.append(node)
            current = node
            mode = "references" if info["title"].lower().strip(" :.–—-") in REFERENCE_HEADINGS else "section"
            continue
        if "section_number" in block.get("candidates", []):
            continue
        item = source_ref(block)
        item["kind"] = ("table_cell" if "table_cell" in block.get("candidates", []) else
                        "caption" if "figure_or_table_caption" in block.get("candidates", []) else
                        "formula" if "formula" in block.get("candidates", []) else "text")
        if mode == "abstract":
            front_matter["abstract"]["content"].append(item)
        elif mode == "keywords":
            front_matter["keywords"]["content"].append(item)
        elif current is not None:
            current["content"].append(item)
            current["page_end"] = block["page"]
            block_section[block["id"]] = current["id"]
            if mode == "references":
                item["kind"] = "reference_block_candidate"
        elif block["id"] not in front_assigned:
            front_matter["other_blocks"].append(item)

    section_by_id = {section["id"]: section for section in sections}
    section_roots = [section["id"] for section in sections if not section["parent_id"]]

    def section_for(source_ids):
        for source_id in source_ids:
            if source_id in block_section:
                return block_section[source_id]
        return None

    tables = []
    figures = []
    display_formulas = []
    embedded_formulas = []
    footnotes = []
    for page in pages:
        for table in page.get("table_candidates", []):
            value = dict(table)
            value["section_id"] = section_for(([table.get("caption_source_id")] if table.get("caption_source_id") else []) +
                                               table.get("source_block_ids", []))
            caption = by_id.get(table.get("caption_source_id"))
            value["caption_text"] = caption["text"] if caption else None
            tables.append(value)
        for formula in page.get("formula_candidates", []):
            value = dict(formula)
            value["display"] = False
            value["section_id"] = section_for([formula["source_block_id"]])
            embedded_formulas.append(value)
        for block in page["blocks"]:
            candidates = block.get("candidates", [])
            if "figure_or_table_caption" in candidates:
                match = FIGURE_START.match(block["text"].strip())
                if match:
                    figures.append({"id": "figure-" + block["id"], "source_id": block["id"],
                                    "caption_source_id": block["id"], "page": block["page"], "bbox": block["bbox"],
                                    "label": compact(match.group(0)), "caption": block["text"],
                                    "section_id": section_for([block["id"]]),
                                    "location_kind": "caption_bbox",
                                    "structure_status": "caption_candidate_requires_visual_verification"})
            if "formula" in candidates:
                equation = re.search(r"(?:\(|（)(\d+(?:[.–-]\d+)*)(?:\)|）)\s*$", block["text"].strip())
                display_formulas.append({"id": "formula-" + block["id"], "source_id": block["id"],
                                         "source_block_id": block["id"], "page": block["page"], "bbox": block["bbox"],
                                         "text": block["text"], "display": True,
                                         "equation_number": equation.group(1) if equation else None,
                                         "section_id": section_for([block["id"]]),
                                         "structure_status": "display_block_candidate_requires_visual_verification"})
            if (block["region"] == "body" and block["bbox"][1] > 0.82 * (page["height"] or 1.0) and
                    "table_cell" not in candidates and "figure_or_table_caption" not in candidates and
                    FOOTNOTE_START.match(block["text"].strip()) and len(block["text"]) < 600 and
                    section_by_id.get(section_for([block["id"]]), {}).get("title", "").lower() not in REFERENCE_HEADINGS):
                footnotes.append({"source_id": block["id"], "page": block["page"], "bbox": block["bbox"],
                                  "text": block["text"], "section_id": section_for([block["id"]]),
                                  "structure_status": "marker_and_bottom_position_candidate"})

    references = []
    for section in sections:
        if section["title"].lower().strip(" :.–—-") in REFERENCE_HEADINGS:
            for item in section["content"]:
                if item["kind"] == "reference_block_candidate":
                    references.append({"id": "reference-" + item["source_id"], **item,
                                       "structure_status": "block_level_reference_candidate_not_entry_split"})

    page_regions = []
    for page in pages:
        page_regions.append({"page": page["page"], "width": page["width"], "height": page["height"],
                             "header_source_ids": [block["id"] for block in page["blocks"] if block["region"] == "header"],
                             "footer_source_ids": [block["id"] for block in page["blocks"] if block["region"] == "footer"],
                             "margin_source_ids": [block["id"] for block in page["blocks"] if block["region"] == "margin"],
                             "body_reading_order": page["body_reading_order"],
                             "layout": page.get("layout", {})})

    pack = {
        "schema_version": PACK_SCHEMA,
        "source": document["source"],
        "extraction_status": document["status"],
        "structure_status": "organized_candidates_require_task_level_verification",
        "front_matter": front_matter,
        "section_tree": section_roots,
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "formulas": display_formulas + embedded_formulas,
        "reference_blocks": references,
        "footnote_candidates": footnotes,
        "page_regions": page_regions,
        "coverage": {
            "page_count": len(pages),
            "block_count": len(by_id),
            "section_count": len(sections),
            "table_count": len(tables),
            "figure_caption_count": len(figures),
            "formula_count": len(display_formulas) + len(embedded_formulas),
            "reference_block_count": len(references),
            "footnote_candidate_count": len(footnotes),
        },
        "usage": "Use content source_id values for evidence; consult document.json for native order and exact word tokens. Verify answer-relevant candidates against rendered pages.",
    }
    return pack


def add_record(records, record_id, kind, page, bbox, text, member_source_ids=None):
    if not record_id:
        return
    value = {"kind": kind, "page": page, "bbox": bbox, "text": text or "",
             "text_sha256": hashlib.sha256((text or "").encode("utf-8")).hexdigest()}
    if member_source_ids:
        value["member_source_ids"] = member_source_ids
    records[record_id] = value


def build_evidence_index(document, pack):
    records = {}
    for page in document["pages"]:
        for block in page["blocks"]:
            add_record(records, block["id"], "block", block["page"], block["bbox"], block["text"])
            for line in block["lines"]:
                add_record(records, line["id"], "line", block["page"], line["bbox"], line["text"])
        for table in page.get("table_candidates", []):
            text = "\n".join("\t".join(cell["text"] for cell in row["cells"]) for row in table["rows"])
            add_record(records, table["id"], "table", table["page"], table["bbox"], text, table.get("source_block_ids"))
        for formula in page.get("formula_candidates", []):
            add_record(records, formula["id"], "embedded_formula", formula["page"], formula["bbox"], formula["text"],
                       [formula["source_block_id"], formula["source_line_id"]])
    for section in pack["sections"]:
        text_parts = [section["title"]] + [item["text"] for item in section["content"]]
        add_record(records, section["id"], "section", section["page_start"], section["heading_bbox"], "\n".join(text_parts),
                   section["heading_source_ids"] + [item["source_id"] for item in section["content"]])
    for figure in pack["figures"]:
        add_record(records, figure["id"], "figure_caption", figure["page"], figure["bbox"], figure["caption"],
                   [figure["caption_source_id"]])
    for formula in pack["formulas"]:
        add_record(records, formula["id"], "display_formula" if formula["display"] else "embedded_formula",
                   formula["page"], formula["bbox"], formula["text"],
                   [formula.get("source_block_id") or formula.get("source_id")])
    for reference in pack["reference_blocks"]:
        add_record(records, reference["id"], "reference_block", reference["page"], reference["bbox"], reference["text"],
                   [reference["source_id"]])
    return {"schema_version": "1.0", "source": document["source"], "record_count": len(records), "records": records}


def write_navigation(path, pack, report):
    coverage = pack["coverage"]
    lines = ["# Scientific PDF case navigation", "",
             f"- Source SHA-256: `{pack['source']['sha256']}`",
             f"- Extraction status: `{pack['extraction_status']}`",
             "- Structure status: organized candidates; verify answer-relevant structures against the PDF.",
             f"- Coverage: {coverage['page_count']} pages, {coverage['block_count']} blocks, "
             f"{coverage['section_count']} sections, {coverage['table_count']} tables, "
             f"{coverage['figure_caption_count']} figure captions, {coverage['formula_count']} formula candidates.", "",
             "Read `reading_pack.json` for the main structured result. Use `document.json` only when native order, exact words, or raw coordinates are needed.", ""]
    title = pack["front_matter"]["title"]
    lines.extend(["## Front matter", "", f"- Title: {compact(title['text']) if title else 'not detected'}",
                  f"- Title source: `{title['source_id'] if title else 'unavailable'}`",
                  f"- Author lines: {len(pack['front_matter']['authors'])}; affiliation lines: {len(pack['front_matter']['affiliations'])}; contact lines: {len(pack['front_matter']['contacts'])}",
                  f"- Abstract content blocks: {len(pack['front_matter']['abstract']['content'])}",
                  f"- Reference blocks: {len(pack['reference_blocks'])}; footnote candidates: {len(pack['footnote_candidates'])}", "",
                  "## Section outline", ""])
    by_id = {section["id"]: section for section in pack["sections"]}

    def emit(section_id, depth=0):
        section = by_id[section_id]
        number = (section["number"] + " ") if section["number"] else ""
        page_range = str(section["page_start"]) if section["page_start"] == section["page_end"] else f"{section['page_start']}–{section['page_end']}"
        lines.append(f"{'  ' * depth}- `{section_id}` {number}{section['title']} — pages {page_range}; heading evidence {', '.join(section['heading_source_ids'])}")
        for child in section["children"]:
            emit(child, depth + 1)

    for root in pack["section_tree"]:
        emit(root)
    if not pack["sections"]:
        lines.append("No section hierarchy passed the detectors; use page and block navigation.")
    lines.extend(["", "## Tables", ""])
    for table in pack["tables"]:
        lines.append(f"- `{table['id']}` page {table['page']}: {table['row_count']} rows, {table['column_count']} columns; "
                     f"ragged rows {table['ragged_row_count']}; scope `{table['detection_scope']}`; caption source `{table.get('caption_source_id')}`. {compact(table.get('caption_text'))[:180]}")
    if not pack["tables"]:
        lines.append("No table candidate passed the detectors.")
    lines.extend(["", "## Figure captions", ""])
    for figure in pack["figures"]:
        lines.append(f"- `{figure['id']}` page {figure['page']}, source `{figure['source_id']}`: {compact(figure['caption'])[:200]}")
    if not pack["figures"]:
        lines.append("No figure caption candidate passed the detectors.")
    lines.extend(["", "## Formulas", ""])
    for formula in pack["formulas"]:
        lines.append(f"- `{formula['id']}` page {formula['page']}; display={formula['display']}; equation={formula.get('equation_number')}; source `{formula.get('source_id') or formula.get('source_line_id')}`.")
    lines.extend(["", "## Quality gates", ""])
    uncertainties = report.get("uncertainties", [])
    warnings = report.get("warnings", [])
    if not uncertainties and not warnings:
        lines.append("No extractor-level uncertainty or warning was reported; scientific and visual verification are still required.")
    for item in uncertainties:
        lines.append(f"- Uncertainty `{item.get('kind', 'unspecified')}`: {compact(json.dumps(item, ensure_ascii=False))[:400]}")
    for item in warnings:
        lines.append(f"- Warning: {item}")
    lines.extend(["", "Before `success`, complete every original output-contract field, check all answer-relevant tables/formulas/pages, and run `check_result.py` with `--document` or `--evidence-index`.", ""])
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def initial_result(case, fields):
    return {
        "case_id": case["case_id"],
        "status": "partial",
        "sources": [],
        "uncertainty": [{"kind": "pending_output_contract", "fields": list(fields),
                         "action": "Complete every original output field from the actual document; do not use placeholder values."}],
        "change_records": [{"operation": "initialize_case", "at": utc_now(),
                            "detail": "Created an honest partial result before extraction; no scientific field was populated."}],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--task", type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--render-pages", default="")
    parser.add_argument("--ocr-pages", default="")
    parser.add_argument("--ocr-lang", default="eng")
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--time-budget", type=float, default=600)
    parser.add_argument("--overwrite", action="store_true", help="Overwrite tool-owned extraction/pack files; preserve result.json")
    args = parser.parse_args(argv)
    source = args.input.expanduser().resolve()
    case_path = args.case.expanduser().resolve()
    work = args.work.expanduser().resolve()
    output = args.output.expanduser().resolve()
    try:
        case = read_json(case_path)
        if not isinstance(case.get("case_id"), (str, int)):
            raise ValueError("case.json requires a top-level case_id")
        fields = extract_fields(case.get("output_contract"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"error: cannot initialize case contract: {exc}", file=sys.stderr)
        return 2
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    result_path = output / "result.json"
    manage_result = not result_path.exists()
    if manage_result:
        write_json(result_path, initial_result(case, fields))
    contract = {"case_id": case["case_id"], "input_pdf": source.name, "output_fields": fields,
                "task_file": str(args.task.expanduser().resolve()) if args.task else None,
                "result_path": str(result_path),
                "note": "Original fields are requirements, not permission to infer unreported values."}
    write_json(work / "case_contract.json", contract)

    extraction = work / "extracted"
    command = [sys.executable, str(Path(__file__).resolve().with_name("pdf_extract.py")),
               "--input", str(source), "--output", str(extraction), "--ocr-lang", args.ocr_lang,
               "--dpi", str(args.dpi), "--time-budget", str(args.time_budget)]
    if args.render_pages:
        command.extend(["--render-pages", args.render_pages])
    if args.ocr_pages:
        command.extend(["--ocr-pages", args.ocr_pages])
    if args.overwrite:
        command.append("--overwrite")
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    (work / "extractor.stdout.txt").write_bytes(completed.stdout)
    (work / "extractor.stderr.txt").write_bytes(completed.stderr)
    if completed.returncode != 0:
        if manage_result:
            result = read_json(result_path)
            result["status"] = "failed"
            result["uncertainty"].append({"kind": "extraction_failed", "input": str(source),
                                          "exit_code": completed.returncode,
                                          "action": "Read extraction_report.json and extractor.stderr.txt; preserve any usable partial artifacts."})
            result["change_records"].append({"operation": "extract", "exit_code": completed.returncode, "at": utc_now()})
            write_json(result_path, result)
        sys.stdout.buffer.write(completed.stdout)
        sys.stderr.buffer.write(completed.stderr)
        return completed.returncode

    try:
        document = read_json(extraction / "document.json")
        report = read_json(extraction / "extraction_report.json")
        pack = build_reading_pack(document)
        evidence = build_evidence_index(document, pack)
        owned_outputs = [output / "reading_pack.json", output / "navigation.md", output / "evidence_index.json"]
        if not args.overwrite:
            occupied = [path.name for path in owned_outputs if path.exists()]
            if occupied:
                raise ValueError("tool-owned pack outputs already exist; use --overwrite or another output directory: " + ", ".join(occupied))
        write_json(output / "reading_pack.json", pack)
        write_json(output / "evidence_index.json", evidence)
        write_navigation(output / "navigation.md", pack, report)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, KeyError) as exc:
        if manage_result:
            result = read_json(result_path)
            result["status"] = "failed"
            result["uncertainty"].append({"kind": "reading_pack_failed", "error": str(exc),
                                          "action": "Inspect document.json and build the task result manually."})
            write_json(result_path, result)
        print(f"error: cannot build reading pack: {exc}", file=sys.stderr)
        return 2

    if manage_result:
        result = read_json(result_path)
        result["sources"] = [{"role": "input_pdf", "file_name": document["source"]["file_name"],
                              "sha256": document["source"]["sha256"]}]
        result["artifacts"] = {"reading_pack": "reading_pack.json", "navigation": "navigation.md",
                               "evidence_index": "evidence_index.json", "result": "result.json"}
        report_uncertainties = [item for item in report.get("uncertainties", [])]
        report_warnings = [{"kind": "extractor_warning", "detail": str(item),
                            "action": "Inspect the corresponding operation and verify affected outputs."}
                           for item in report.get("warnings", [])]
        result["uncertainty"] = result["uncertainty"] + report_uncertainties + report_warnings
        result["status"] = "partial"
        result["change_records"].extend([
            {"operation": "extract", "exit_code": 0, "at": utc_now(),
             "detail": f"Extracted {report.get('page_count')} pages and {report.get('block_count')} blocks."},
            {"operation": "build_reading_pack", "at": utc_now(),
             "detail": "Generated reading_pack.json, navigation.md, and evidence_index.json; structure remains candidate-labelled."},
        ])
        write_json(result_path, result)
    print(json.dumps({"status": "partial" if manage_result else "result_preserved",
                      "case_id": case["case_id"], "pages": pack["coverage"]["page_count"],
                      "sections": pack["coverage"]["section_count"], "tables": pack["coverage"]["table_count"],
                      "output": str(output), "work": str(work)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
