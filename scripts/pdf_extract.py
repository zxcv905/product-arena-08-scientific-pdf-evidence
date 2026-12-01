#!/usr/bin/env python3
"""Extract scientific PDF text with stable provenance and inspectable structure candidates.

Required: Python 3 standard library and Poppler pdftotext.
Optional: Poppler pdftoppm for page previews; Tesseract for explicitly requested OCR.
This program does not infer scientific meaning or claim that inferred tables/formulas are exact.
"""

import argparse
import csv
import hashlib
import html
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

SCHEMA_VERSION = "1.0"
LOW_TEXT_CHARS = 20


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def run_process(args, timeout=180, deadline=None):
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(args[0], 0, stderr="cumulative extraction time budget exhausted")
        timeout = min(timeout, remaining)
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)


def decode(data):
    return data.decode("utf-8", errors="replace")


def decode_checked(data):
    try:
        return data.decode("utf-8"), False
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), True


def first_version_line(executable, deadline=None):
    if not executable:
        return None
    try:
        completed = run_process([executable, "-v"], timeout=15, deadline=deadline)
        text = (decode(completed.stderr) + decode(completed.stdout)).strip()
        return text.splitlines()[0] if text else "version output unavailable"
    except (OSError, subprocess.SubprocessError):
        return "version query failed"


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def descendants(element, name):
    return [node for node in element.iter() if local_name(node.tag) == name]


def number(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def element_bbox(element):
    return [number(element.get(key)) for key in ("xMin", "yMin", "xMax", "yMax")]


def union_bbox(items):
    boxes = [item["bbox"] for item in items if item.get("bbox")]
    if not boxes:
        return [0.0, 0.0, 0.0, 0.0]
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def is_cjk(char):
    return bool(char) and ("一" <= char <= "鿿" or "぀" <= char <= "ヿ")


def join_words(words):
    if not words:
        return ""
    closing = ".,;:!?)]}％%，。；：！？、）】》’”"
    opening = "([{（【《‘“"
    pieces = [words[0]["text"]]
    for previous, current in zip(words, words[1:]):
        left = previous["text"][-1:] if previous["text"] else ""
        right = current["text"][:1] if current["text"] else ""
        gap = current["bbox"][0] - previous["bbox"][2]
        touching = gap <= 0.2
        no_space = (not left or not right or is_cjk(left) or is_cjk(right) or
                    right in closing or left in opening or touching)
        pieces.append(("" if no_space else " ") + current["text"])
    return "".join(pieces)


def parse_bbox_xml(xml_bytes):
    root = ET.fromstring(xml_bytes)
    pages = []
    for page_index, page_node in enumerate(descendants(root, "page"), start=1):
        page = {
            "page": page_index,
            "width": number(page_node.get("width")),
            "height": number(page_node.get("height")),
            "blocks": [],
            "source_order": [],
            "reading_order": [],
            "body_reading_order": [],
        }
        for block_index, block_node in enumerate(descendants(page_node, "block"), start=1):
            block = {
                "id": f"p{page_index:04d}-b{block_index:04d}",
                "page": page_index,
                "source_index": block_index,
                "bbox": element_bbox(block_node),
                "method": "pdf_text_layer",
                "region": "body",
                "candidates": [],
                "lines": [],
            }
            for line_index, line_node in enumerate(descendants(block_node, "line"), start=1):
                words = []
                for word_node in descendants(line_node, "word"):
                    text = "".join(word_node.itertext())
                    if text:
                        words.append({"text": text, "bbox": element_bbox(word_node)})
                if not words:
                    continue
                words.sort(key=lambda item: (item["bbox"][0], item["bbox"][1]))
                line_box = element_bbox(line_node)
                if line_box == [0.0, 0.0, 0.0, 0.0]:
                    line_box = union_bbox(words)
                block["lines"].append({
                    "id": f"{block['id']}-l{line_index:02d}",
                    "bbox": line_box,
                    "text": join_words(words),
                    "words": words,
                })
            if not block["lines"]:
                continue
            if block["bbox"] == [0.0, 0.0, 0.0, 0.0]:
                block["bbox"] = union_bbox(block["lines"])
            block["text"] = "\n".join(line["text"] for line in block["lines"])
            page["blocks"].append(block)
        page["source_order"] = [block["id"] for block in page["blocks"]]
        pages.append(page)
    return pages


def normalize_edge_text(text):
    value = re.sub(r"\s+", " ", text.strip().lower())
    return re.sub(r"\d+", "<n>", value)


def mark_headers_and_footers(pages):
    edge_occurrences = {}
    for page in pages:
        height = page["height"] or 1.0
        for block in page["blocks"]:
            top = block["bbox"][1] < 0.10 * height
            bottom = block["bbox"][3] > 0.90 * height
            if top or bottom:
                key = ("header" if top else "footer", normalize_edge_text(block["text"]))
                if key[1]:
                    center = (block["bbox"][0] + block["bbox"][2]) / (2.0 * (page["width"] or 1.0))
                    edge_occurrences.setdefault(key, []).append((page["page"], center))
    for page in pages:
        height = page["height"] or 1.0
        for block in page["blocks"]:
            top = block["bbox"][1] < 0.10 * height
            bottom = block["bbox"][3] > 0.90 * height
            kind = "header" if top else "footer" if bottom else None
            if not kind:
                continue
            key = (kind, normalize_edge_text(block["text"]))
            occurrences = edge_occurrences.get(key, [])
            repeated = any(first_page != second_page and abs(first_center - second_center) <= 0.03
                           for index, (first_page, first_center) in enumerate(occurrences)
                           for second_page, second_center in occurrences[index + 1:])
            page_number = bool(re.fullmatch(r"(?:page\s*)?[-–—\s]*\d+[-–—\s]*", block["text"].strip(), re.I))
            if repeated or page_number:
                block["region"] = kind
                block["region_basis"] = "repeated_edge_text" if repeated else "page_number_pattern"


def mark_margin_notes(pages):
    for page in pages:
        width = page["width"] or 1.0
        height = page["height"] or 1.0
        for block in page["blocks"]:
            if block["region"] != "body":
                continue
            box = block["bbox"]
            narrow = box[2] - box[0] < 0.12 * width
            tall = box[3] - box[1] > 0.25 * height
            side = box[2] < 0.12 * width or box[0] > 0.88 * width
            if narrow and tall and side:
                block["region"] = "margin"
                block["region_basis"] = "narrow_tall_side_margin"
                block["candidates"].append("margin_note")


def is_spanning(block, width):
    box = block["bbox"]
    block_width = box[2] - box[0]
    return block_width >= 0.60 * width or (box[0] <= 0.20 * width and box[2] >= 0.80 * width)


def detect_column_count(blocks, width):
    narrow = [block for block in blocks if block["bbox"][2] - block["bbox"][0] < 0.52 * width]
    if len(narrow) < 2:
        return 1
    rich = [block for block in narrow if len(re.sub(r"\s+", "", block["text"])) >= 20]
    dense = [block for block in narrow if len(re.sub(r"\s+", "", block["text"])) >= 40 and len(block["lines"]) >= 2]
    population = dense if len(dense) >= 2 else (rich if len(rich) >= 2 else narrow)
    centers = [((block["bbox"][0] + block["bbox"][2]) / 2.0) / width for block in population]
    three = [sum(center < 0.34 for center in centers),
             sum(0.34 <= center <= 0.66 and block["bbox"][0] < 0.48 * width
                 for block, center in zip(population, centers)),
             sum(center > 0.66 for center in centers)]
    if len(population) >= 6 and min(three) >= 2:
        return 3
    left = sum(center < 0.43 for center in centers)
    right = sum(center > 0.57 for center in centers)
    return 2 if left >= 1 and right >= 1 else 1


def column_sort(blocks, width, column_count):
    if column_count == 1:
        return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    groups = [[] for _ in range(column_count)]
    for block in blocks:
        center = ((block["bbox"][0] + block["bbox"][2]) / 2.0) / width
        index = min(column_count - 1, max(0, int(center * column_count)))
        groups[index].append(block)
    ordered = []
    for group in groups:
        ordered.extend(sorted(group, key=lambda block: (block["bbox"][1], block["bbox"][0])))
    return ordered


def structural_overlap_reason(page, first, second):
    first_group = first.get("section_heading_group")
    if first_group and first_group == second.get("section_heading_group"):
        return "split_section_heading_group"
    if page["page"] == 1:
        heading_tops = [block["bbox"][1] for block in page["blocks"]
                        if "section_heading" in block.get("candidates", [])]
        if heading_tops:
            first_heading = min(heading_tops)
            pair = (first, second)
            if (all(block["bbox"][3] <= first_heading for block in pair) and
                    all(not block.get("candidates") for block in pair)):
                return "front_matter_blocks_before_first_heading"
    return None


def geometry_reading_order(page):
    width = page["width"] or 1.0
    by_id = {block["id"]: block for block in page["blocks"]}
    table_groups = []
    consumed = set()
    for table in page.get("table_candidates", []):
        if table.get("detection_scope") != "full-page" or table["bbox"][2] - table["bbox"][0] < 0.60 * width:
            continue
        member_ids = ([table["caption_source_id"]] if table.get("caption_source_id") else []) + table["source_block_ids"]
        members = [by_id[source_id] for source_id in dict.fromkeys(member_ids) if source_id in by_id]
        if not members:
            continue
        members.sort(key=lambda block: (block["bbox"][1], block["bbox"][0]))
        table_groups.append({"bbox": union_bbox(members), "members": members})
        consumed.update(block["id"] for block in members)
    body = [block for block in page["blocks"] if block["region"] == "body" and block["id"] not in consumed]
    spanning = [block for block in body if is_spanning(block, width)]
    regular = [block for block in body if block not in spanning]
    outer = [block for block in regular
             if abs((block["bbox"][0] + block["bbox"][2]) / (2.0 * width) - 0.5) > 0.16]
    centered = []
    for block in regular:
        center = (block["bbox"][0] + block["bbox"][2]) / (2.0 * width)
        if abs(center - 0.5) > 0.06 or not outer:
            continue
        overlaps_outer = any(min(block["bbox"][3], other["bbox"][3]) -
                             max(block["bbox"][1], other["bbox"][1]) > 2.0 for other in outer)
        structural = any(candidate in block["candidates"] for candidate in ("section_heading", "figure_or_table_caption"))
        if not overlaps_outer or structural:
            centered.append(block)
    spanning = sorted(spanning + centered, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    regular = [block for block in regular if block not in centered]
    columns = detect_column_count(regular, width)
    events = sorted([{"bbox": block["bbox"], "members": [block]} for block in spanning] + table_groups,
                    key=lambda event: (event["bbox"][1], event["bbox"][0]))
    bands = [[] for _ in range(len(events) + 1)]
    for block in regular:
        center = (block["bbox"][1] + block["bbox"][3]) / 2.0
        band = len(events)
        for index, event in enumerate(events):
            event_center = (event["bbox"][1] + event["bbox"][3]) / 2.0
            if center < event_center:
                band = index
                break
        bands[band].append(block)
    ordered = []
    for index, band in enumerate(bands):
        ordered.extend(column_sort(band, width, columns))
        if index < len(events):
            ordered.extend(events[index]["members"])
    headers = sorted([block for block in page["blocks"] if block["region"] == "header"],
                     key=lambda block: block["bbox"][1])
    footers = sorted([block for block in page["blocks"] if block["region"] == "footer"],
                     key=lambda block: block["bbox"][1])
    margins = sorted([block for block in page["blocks"] if block["region"] == "margin"],
                     key=lambda block: (block["bbox"][1], block["bbox"][0]))
    page["layout"] = {"column_count_candidate": columns, "spanning_block_count": len(spanning),
                      "table_group_count": len(table_groups), "margin_note_count": len(margins),
                      "reading_order_method": "geometry_band_column_v3"}
    page["body_reading_order"] = [block["id"] for block in ordered]
    page["reading_order"] = ([block["id"] for block in headers] +
                             [block["id"] for block in ordered] +
                             [block["id"] for block in margins] +
                             [block["id"] for block in footers])
    crossings = []
    explained_overlaps = []
    for narrow in regular:
        for wide in spanning:
            if min(narrow["bbox"][3], wide["bbox"][3]) - max(narrow["bbox"][1], wide["bbox"][1]) > 2.0:
                reason = structural_overlap_reason(page, narrow, wide)
                if reason:
                    explained_overlaps.append({"block_pair": [narrow["id"], wide["id"]], "reason": reason})
                else:
                    crossings.append([narrow["id"], wide["id"]])
    page["layout"]["structural_overlap_exclusions"] = explained_overlaps
    return crossings


SECTION_RE = re.compile(
    r"^(?:abstract|summary|keywords?|references|bibliography|acknowledg(?:e)?ments?|appendix|"
    r"\d+(?:\.\d+)*\.?\s+[^\W\d_]\S*|(?-i:[A-Z])(?:\.\d+)+\.?\s+[^\W\d_]\S*|"
    r"(?-i:[A-Z])\s+(?=(?-i:[A-Z][a-z]))[^\W\d_]\S*|[一二三四五六七八九十]+[、.]\s*\S+)", re.I)
CAPTION_RE = re.compile(r"^(?P<kind>fig(?:ure)?\.?|table|图|表)\s*[A-Z]?\d+(?P<tail>.*)$", re.I | re.S)
CAPTION_REFERENCE_VERBS = {
    "presents", "present", "shows", "show", "illustrates", "illustrate", "summarizes", "summarize",
    "reports", "report", "gives", "give", "provides", "provide", "depicts", "depict", "demonstrates",
    "demonstrate", "compares", "compare", "contains", "contain", "displays", "display", "is", "are", "was", "were",
}


def caption_kind(text):
    """Return figure/table for caption-like starts, rejecting common in-text references."""
    match = CAPTION_RE.match((text or "").strip())
    if not match:
        return None
    kind = "figure" if match.group("kind").lower().startswith(("fig", "图")) else "table"
    tail = match.group("tail") or ""
    if not tail.strip() or re.match(r"^\s*[:：.．]\s*", tail):
        return kind
    next_word = re.match(r"^\s*([A-Za-z]+)", tail)
    if next_word and next_word.group(1).lower() in CAPTION_REFERENCE_VERBS:
        return None
    if re.match(r"^\s*(?:展示|给出|显示|呈现|报告|比较|总结|描述|说明|列出)", tail):
        return None
    return kind
FORMULA_NUMBER_RE = re.compile(r"(?:\(|（)\d+(?:[.–-]\d+)*(?:\)|）)\s*$")


def split_word_groups(words, page_width, column_width=None):
    words = sorted(words, key=lambda word: word["bbox"][0])
    if not words:
        return []
    if len(words) < 2:
        return [words]
    reference_width = column_width or page_width
    threshold = max(8.0 if column_width else 12.0, 0.018 * reference_width)
    groups = [[words[0]]]
    for previous, current in zip(words, words[1:]):
        gap = current["bbox"][0] - previous["bbox"][2]
        if gap >= threshold:
            groups.append([current])
        else:
            groups[-1].append(current)
    return groups


def aligned_page_rows(page, blocks=None, column_width=None):
    entries = []
    word_sources = {}
    selected_blocks = page["blocks"] if blocks is None else blocks
    for block in selected_blocks:
        if block["region"] != "body" or any(candidate in block["candidates"] for candidate in
                                            ("figure_or_table_caption", "section_heading", "section_number")):
            continue
        for line in block["lines"]:
            entries.append({"line": line, "block_id": block["id"],
                            "center": (line["bbox"][1] + line["bbox"][3]) / 2.0})
            for word in line["words"]:
                word_sources[id(word)] = block["id"]
    entries.sort(key=lambda entry: (entry["center"], entry["line"]["bbox"][0]))
    if not entries:
        return []
    heights = sorted(entry["line"]["bbox"][3] - entry["line"]["bbox"][1] for entry in entries)
    tolerance = max(2.0, heights[len(heights) // 2] * 0.20)
    groups = []
    for entry in entries:
        if not groups or abs(entry["center"] - groups[-1]["center"]) > tolerance:
            groups.append({"center": entry["center"], "entries": [entry]})
        else:
            groups[-1]["entries"].append(entry)
            groups[-1]["center"] = sum(item["center"] for item in groups[-1]["entries"]) / len(groups[-1]["entries"])
    rows = []
    for group in groups:
        ordered_entries = sorted(group["entries"], key=lambda entry: entry["line"]["bbox"][0])
        words = [word for entry in ordered_entries for word in entry["line"]["words"]]
        cells = []
        for word_group in split_word_groups(words, page["width"] or 1.0, column_width):
            sources = list(dict.fromkeys(word_sources[id(word)] for word in word_group))
            cells.append({"text": join_words(word_group), "bbox": union_bbox(word_group),
                          "source_block_ids": sources})
        line_ids = list(dict.fromkeys(entry["line"]["id"] for entry in ordered_entries))
        rows.append({"source_line_ids": line_ids,
                     "source_block_ids": list(dict.fromkeys(source for cell in cells for source in cell["source_block_ids"])),
                     "bbox": union_bbox([entry["line"] for entry in ordered_entries]), "cells": cells})
    return rows


def nearby_table_caption(page, rows):
    if not rows:
        return None
    table_top = rows[0]["bbox"][1]
    table_bottom = rows[-1]["bbox"][3]
    table_center = (table_top + table_bottom) / 2.0
    table_left = min(row["bbox"][0] for row in rows)
    table_right = max(row["bbox"][2] for row in rows)
    candidates = []
    for block in page["blocks"]:
        if block["region"] != "body" or "figure_or_table_caption" not in block["candidates"]:
            continue
        if caption_kind(block["lines"][0]["text"]) != "table":
            continue
        horizontal_overlap = min(table_right, block["bbox"][2]) - max(table_left, block["bbox"][0])
        if horizontal_overlap <= 0:
            continue
        vertical_gap = max(block["bbox"][1] - table_bottom, table_top - block["bbox"][3], 0.0)
        if vertical_gap <= 80.0:
            caption_center = (block["bbox"][1] + block["bbox"][3]) / 2.0
            candidates.append((abs(caption_center - table_center), vertical_gap, block["id"]))
    return min(candidates)[2] if candidates else None


def table_from_rows(page, rows, scope):
    if len(rows) < 3:
        return None
    counts = [len(row["cells"]) for row in rows]
    column_count = max(set(counts), key=lambda count: (counts.count(count), count))
    mode_frequency = counts.count(column_count)
    data_rows = rows[1:]
    numeric_eligible_rows = [row for row in data_rows if len(row["cells"]) >= 2]
    numeric_rows = sum(any(re.search(r"\d", cell["text"]) for cell in row["cells"]) for row in numeric_eligible_rows)
    numeric_outside_first = any(re.search(r"\d", cell["text"]) for row in data_rows for cell in row["cells"][1:])
    caption_id = nearby_table_caption(page, rows)
    if not numeric_outside_first or numeric_rows * 4 < len(numeric_eligible_rows) * 3:
        return None
    if column_count < 3 and not caption_id:
        return None
    if not caption_id and (column_count < 3 or mode_frequency * 2 < len(rows)):
        return None
    return {
        "page": page["page"],
        "structure_status": "geometry_inferred_requires_visual_verification",
        "bbox": [min(row["bbox"][0] for row in rows), min(row["bbox"][1] for row in rows),
                 max(row["bbox"][2] for row in rows), max(row["bbox"][3] for row in rows)],
        "caption_source_id": caption_id,
        "source_block_ids": list(dict.fromkeys(source for row in rows for source in row["source_block_ids"])),
        "row_count": len(rows),
        "column_count": column_count,
        "ragged_row_count": sum(len(row["cells"]) != column_count for row in rows),
        "merged_cells": "not_inferred",
        "rows": rows,
        "detection_scope": scope,
    }


def tables_from_aligned_rows(page, rows, scope):
    groups = []
    current = []
    caption_ids = {block["id"] for block in page["blocks"] if "figure_or_table_caption" in block["candidates"]}
    for index, row in enumerate(rows):
        count = len(row["cells"])
        if count >= 2:
            if current:
                vertical_gap = row["bbox"][1] - current[-1]["bbox"][3]
                previous_height = current[-1]["bbox"][3] - current[-1]["bbox"][1]
                if vertical_gap > max(6.0, previous_height * 1.2):
                    groups.append(current)
                    current = []
            current.append(row)
            continue
        next_count = len(rows[index + 1]["cells"]) if index + 1 < len(rows) else 0
        is_caption = any(source in caption_ids for source in row["source_block_ids"])
        terminal_numeric = (count == 1 and len(current) >= 3 and
                            len(re.findall(r"\d+(?:\.\d+)?", row["cells"][0]["text"])) >= 2)
        if current and count == 1 and (next_count >= 2 or terminal_numeric) and not is_caption:
            vertical_gap = row["bbox"][1] - current[-1]["bbox"][3]
            previous_height = current[-1]["bbox"][3] - current[-1]["bbox"][1]
            following_gap = rows[index + 1]["bbox"][1] - row["bbox"][3] if next_count >= 2 else 0.0
            close_next = next_count >= 2 and following_gap <= max(6.0, previous_height * 1.2)
            if vertical_gap <= max(6.0, previous_height * 1.2) and (close_next or terminal_numeric):
                current.append(row)
                continue
        if current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return [table for group in groups if (table := table_from_rows(page, group, scope))]


def table_line_ids(table):
    return {line_id for row in table["rows"] for line_id in row["source_line_ids"]}


def cross_column_row_fraction(table, width, column_count):
    if column_count <= 1 or not table["rows"]:
        return 1.0
    crossing = 0
    for row in table["rows"]:
        occupied = set()
        for cell in row["cells"]:
            center = ((cell["bbox"][0] + cell["bbox"][2]) / 2.0) / width
            occupied.add(min(column_count - 1, max(0, int(center * column_count))))
        if len(occupied) >= 2:
            crossing += 1
    return crossing / len(table["rows"])


def detect_page_tables(page):
    width = page["width"] or 1.0
    body = [block for block in page["blocks"] if block["region"] == "body"]
    regular = [block for block in body if not is_spanning(block, width)]
    column_count = detect_column_count(regular, width)
    column_candidates = []
    if column_count > 1:
        for column in range(column_count):
            selected = []
            for block in regular:
                center = ((block["bbox"][0] + block["bbox"][2]) / 2.0) / width
                if min(column_count - 1, max(0, int(center * column_count))) == column:
                    selected.append(block)
            rows = aligned_page_rows(page, selected, width / column_count)
            column_candidates.extend(tables_from_aligned_rows(page, rows, f"column-{column + 1}"))
    full_candidates = tables_from_aligned_rows(page, aligned_page_rows(page), "full-page")

    tables = list(column_candidates)
    for full in full_candidates:
        full_lines = table_line_ids(full)
        overlapping = []
        for existing in tables:
            existing_lines = table_line_ids(existing)
            if full_lines and existing_lines and len(full_lines & existing_lines) / min(len(full_lines), len(existing_lines)) >= 0.60:
                overlapping.append(existing)
        captions = {table.get("caption_source_id") for table in overlapping if table.get("caption_source_id")}
        full_width = full["bbox"][2] - full["bbox"][0]
        cross_fraction = cross_column_row_fraction(full, width, column_count)
        if column_count > 1 and cross_fraction < 0.60:
            continue
        if len(overlapping) >= 2 and (len(captions) != 1 or any(not table.get("caption_source_id") for table in overlapping)):
            continue
        if full_width >= 0.60 * width:
            tables = [table for table in tables if table not in overlapping]
            tables.append(full)
        elif not overlapping:
            tables.append(full)

    tables.sort(key=lambda table: (table["bbox"][1], table["bbox"][0], -table["row_count"]))
    by_id = {block["id"]: block for block in page["blocks"]}
    for index, table in enumerate(tables, start=1):
        table["id"] = f"p{page['page']:04d}-table-{index:03d}"
        for source_id in table["source_block_ids"]:
            block = by_id[source_id]
            if "table_cell" not in block["candidates"]:
                block["candidates"].append("table_cell")
            block.setdefault("table_ids", []).append(table["id"])
    return tables


def display_formula_lines(block):
    selected = []
    for line in block["lines"]:
        text = line["text"].strip()
        if not text or len(text) > 160 or not re.search(r"[=∑∫√±×÷≤≥≈]", text):
            continue
        prose_words = re.findall(r"(?<![A-Za-z])[A-Za-z]{2,}(?![A-Za-z])", text)
        if len(prose_words) > 8:
            continue
        numbered = bool(FORMULA_NUMBER_RE.search(text))
        if len(text) > 110 and len(prose_words) > 5 and not numbered:
            continue
        selected.append(line["id"])
    return selected


def mark_split_section_headings(page):
    body = [block for block in page["blocks"] if block["region"] == "body"]
    for number_block in body:
        if len(number_block["lines"]) != 1:
            continue
        number_text = number_block["text"].strip()
        if not re.fullmatch(r"(?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)\.?", number_text):
            continue
        for title_block in body:
            if title_block is number_block or len(title_block["lines"]) > 2 or len(title_block["text"]) > 180:
                continue
            title = title_block["text"].strip()
            if not re.match(r"^[^\W\d_]", title, re.U) or caption_kind(title):
                continue
            if re.fullmatch(r"[A-Z](?:\.\d+)*\.?", number_text) and len(re.findall(r"[A-Za-z]{2,}", title)) < 2:
                continue
            vertical_overlap = min(number_block["bbox"][3], title_block["bbox"][3]) - max(number_block["bbox"][1], title_block["bbox"][1])
            horizontal_gap = title_block["bbox"][0] - number_block["bbox"][2]
            if vertical_overlap <= 2.0 or not 0.0 <= horizontal_gap <= 36.0:
                continue
            if "section_number" not in number_block["candidates"]:
                number_block["candidates"].append("section_number")
            if "section_heading" not in title_block["candidates"]:
                title_block["candidates"].append("section_heading")
            group_id = title_block["id"]
            number_block["section_heading_group"] = group_id
            title_block["section_heading_group"] = group_id
            title_block["section_number_source_id"] = number_block["id"]
            break


def classify_structures(page):
    page["formula_candidates"] = []
    for block in page["blocks"]:
        if block["region"] != "body":
            continue
        first_line = block["lines"][0]["text"].strip()
        appendix_title = (len(block["lines"]) <= 4 and len(block["text"]) <= 220 and
                          bool(re.match(r"^appendix\b", first_line, re.I)))
        if (len(block["lines"]) <= 2 and len(block["text"]) <= 180 and SECTION_RE.match(first_line)) or appendix_title:
            block["candidates"].append("section_heading")
        is_caption = caption_kind(first_line) is not None
        if is_caption:
            block["candidates"].append("figure_or_table_caption")
        formula_lines = [] if is_caption else display_formula_lines(block)
        if formula_lines:
            block["formula_candidate_line_ids"] = formula_lines
            display_block = len(block["lines"]) <= 4 or len(formula_lines) * 2 >= len(block["lines"])
            if display_block:
                block["candidates"].append("formula")
            else:
                by_line_id = {line["id"]: line for line in block["lines"]}
                for line_id in formula_lines:
                    line = by_line_id[line_id]
                    page["formula_candidates"].append({
                        "id": f"{line_id}-formula", "page": page["page"],
                        "source_line_id": line_id, "source_block_id": block["id"],
                        "bbox": line["bbox"], "text": line["text"],
                        "structure_status": "embedded_line_candidate_requires_visual_verification",
                    })
    mark_split_section_headings(page)
    page["table_candidates"] = detect_page_tables(page)
    table_block_ids = {block["id"] for block in page["blocks"] if block.get("table_ids")}
    pruned_groups = {block["section_heading_group"] for block in page["blocks"]
                     if block["id"] in table_block_ids and block.get("section_heading_group")}
    for block in page["blocks"]:
        if block["id"] not in table_block_ids and block.get("section_heading_group") not in pruned_groups:
            continue
        block["candidates"] = [candidate for candidate in block["candidates"]
                               if candidate not in ("section_heading", "section_number")]
        block.pop("section_heading_group", None)
        block.pop("section_number_source_id", None)


def parse_page_selection(value):
    if not value:
        return []
    pages = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not match:
            raise ValueError(f"invalid page selection: {part!r}; use forms such as 1,3-5")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < start:
            raise ValueError(f"invalid page range: {part!r}")
        pages.update(range(start, end + 1))
    return sorted(pages)


def png_dimensions(path):
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG rendered page: {path}")
    return struct.unpack(">II", header[16:24])


def render_page(pdftoppm, source, output_dir, page_number, dpi, deadline=None):
    output_dir.mkdir(parents=True, exist_ok=True)
    completed = run_process([pdftoppm, "-f", str(page_number), "-l", str(page_number),
                             "-r", str(dpi), "-png", "-singlefile", str(source)], timeout=180, deadline=deadline)
    image = output_dir / f"page-{page_number:04d}.png"
    if completed.returncode != 0 or not completed.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError(decode(completed.stderr).strip() or f"pdftoppm failed for page {page_number}")
    image.write_bytes(completed.stdout)
    return image


def ocr_blocks_from_tsv(tsv_text, page, pixel_width, pixel_height, language):
    scale_x = (page["width"] or pixel_width) / pixel_width
    scale_y = (page["height"] or pixel_height) / pixel_height
    reader = csv.DictReader(io.StringIO(tsv_text), delimiter="\t")
    line_groups = {}
    confidences = {}
    for row in reader:
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        key = tuple(int(row.get(name) or 0) for name in ("block_num", "par_num", "line_num"))
        left, top = number(row.get("left")), number(row.get("top"))
        width, height = number(row.get("width")), number(row.get("height"))
        try:
            confidence = float(row.get("conf", "-1"))
        except ValueError:
            confidence = -1
        stored_confidence = confidence if confidence >= 0 else None
        word = {"text": row["text"], "bbox": [left * scale_x, top * scale_y,
                (left + width) * scale_x, (top + height) * scale_y],
                "ocr_confidence": stored_confidence}
        line_groups.setdefault(key, []).append(word)
        if stored_confidence is not None:
            confidences.setdefault(key[:2], []).append(stored_confidence)
    paragraph_lines = {}
    for key, words in line_groups.items():
        paragraph_lines.setdefault(key[:2], []).append((key, words))
    new_blocks = []
    start_index = max((block.get("source_index", 0) for block in page["blocks"]), default=0)
    for offset, (paragraph_key, grouped_lines) in enumerate(sorted(paragraph_lines.items()), start=1):
        block = {"id": f"p{page['page']:04d}-b{start_index + offset:04d}", "page": page["page"],
                 "source_index": start_index + offset, "method": "tesseract_ocr", "region": "body",
                 "candidates": [], "lines": [], "ocr_language": language}
        values = confidences.get(paragraph_key, [])
        block["ocr_mean_word_confidence"] = round(sum(values) / len(values), 3) if values else None
        block["ocr_low_confidence_word_count"] = sum(
            word["ocr_confidence"] is not None and word["ocr_confidence"] < 60.0
            for _, words in grouped_lines for word in words)
        block["ocr_missing_confidence_word_count"] = sum(
            word["ocr_confidence"] is None for _, words in grouped_lines for word in words)
        for line_offset, (key, words) in enumerate(sorted(grouped_lines), start=1):
            words.sort(key=lambda word: word["bbox"][0])
            block["lines"].append({"id": f"{block['id']}-l{line_offset:02d}", "bbox": union_bbox(words),
                                   "text": join_words(words), "words": words})
        block["bbox"] = union_bbox(block["lines"])
        block["text"] = "\n".join(line["text"] for line in block["lines"])
        new_blocks.append(block)
    return new_blocks


def has_ocr_confidence_issue(block):
    return (block.get("method") == "tesseract_ocr" and
            (block.get("ocr_mean_word_confidence") is None or block["ocr_mean_word_confidence"] < 80.0 or
             block.get("ocr_low_confidence_word_count", 0) > 0 or
             block.get("ocr_missing_confidence_word_count", 0) > 0))


def ocr_page(tesseract, image, page, language, deadline=None):
    completed = run_process([tesseract, str(image), "stdout", "-l", language, "tsv"], timeout=240, deadline=deadline)
    if completed.returncode != 0:
        raise RuntimeError(decode(completed.stderr).strip() or f"tesseract failed for page {page['page']}")
    tsv_text = completed.stdout.decode("utf-8")
    pixel_width, pixel_height = png_dimensions(image)
    new_blocks = ocr_blocks_from_tsv(tsv_text, page, pixel_width, pixel_height, language)
    page["blocks"].extend(new_blocks)
    page["source_order"].extend(block["id"] for block in new_blocks)
    return len(new_blocks)


def block_text(block):
    return block["text"]


def write_document_markdown(path, document):
    lines = ["# PDF extraction with source anchors", "",
             "Blocks below follow the geometry-inferred reading-order candidate. `document.json` also retains native source order, exact word tokens, coordinates, headers, footers, and margin notes. Verify consequential reading order and structures against the rendered PDF.", ""]
    for page in document["pages"]:
        lines.extend([f"## Page {page['page']}", ""])
        by_id = {block["id"]: block for block in page["blocks"]}
        for region, title in (("header", "Header candidate"), ("body", "Body"),
                              ("margin", "Margin note candidate"), ("footer", "Footer candidate")):
            region_blocks = [by_id[block_id] for block_id in page["reading_order"] if by_id[block_id]["region"] == region]
            if not region_blocks:
                continue
            lines.extend([f"### {title}", ""])
            for block in region_blocks:
                box = ",".join(f"{value:.2f}" for value in block["bbox"])
                candidates = ",".join(block["candidates"]) or "none"
                lines.extend([f"<!-- source_id={block['id']} bbox=[{box}] method={block['method']} candidates={candidates} -->",
                              block_text(block), ""])
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def write_structure_markdown(path, document):
    lines = ["# Structural candidates", "",
             "These are geometry- and pattern-based candidates, not verified scientific interpretations. Table rows below use HTML so the first row is not implicitly promoted to a header. Merged cells and cross-page continuation remain unresolved unless separately verified.", ""]
    candidate_count = 0
    for page in document["pages"]:
        for table in page.get("table_candidates", []):
            candidate_count += 1
            lines.extend([f"## {table['id']}", "", f"- Page: {page['page']}",
                          "- Candidates: table", f"- Bounding box: {table['bbox']}",
                          f"- Detection scope: {table.get('detection_scope', 'unknown')}",
                          f"- Caption source: {table.get('caption_source_id')}",
                          f"- Ragged rows requiring review: {table.get('ragged_row_count', 0)}",
                          f"- Structure status: {table['structure_status']}", "",
                          "### Inferred table rows", "", "<table>"])
            for row in table["rows"]:
                cells = []
                for cell in row["cells"]:
                    sources = html.escape(",".join(cell["source_block_ids"]), quote=True)
                    cells.append(f"<td data-source=\"{sources}\">{html.escape(cell['text'])}</td>")
                lines.append("<tr>" + "".join(cells) + "</tr>")
            lines.extend(["</table>", ""])
        for formula in page.get("formula_candidates", []):
            candidate_count += 1
            lines.extend([f"## {formula['id']}", "", f"- Page: {formula['page']}",
                          "- Candidates: embedded formula line",
                          f"- Source block: {formula['source_block_id']}",
                          f"- Source line: {formula['source_line_id']}",
                          f"- Bounding box: {formula['bbox']}",
                          f"- Structure status: {formula['structure_status']}", "",
                          "### Extracted text", "", formula["text"], ""])
        for block in page["blocks"]:
            visible_candidates = [candidate for candidate in block["candidates"] if candidate != "table_cell"]
            if not visible_candidates:
                continue
            candidate_count += 1
            lines.extend([f"## {block['id']}", "",
                          f"- Page: {page['page']}", f"- Candidates: {', '.join(visible_candidates)}",
                          f"- Bounding box: {block['bbox']}", f"- Extraction method: {block['method']}", "",
                          "### Extracted text", "", block["text"], ""])
    if candidate_count == 0:
        lines.extend(["No section, caption, formula, or table candidate passed the conservative detectors.", ""])
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def build_document(source, pages, status):
    return {"schema_version": SCHEMA_VERSION, "source": {"file_name": source.name, "sha256": sha256_file(source)},
            "status": status, "coordinate_system": "PDF points; origin at top-left as reported by pdftotext bbox output",
            "pages": pages}


def prepare_output_directory(output, overwrite):
    if output.is_symlink():
        raise ValueError(f"refusing to use a symlink as the output directory: {output}")
    if output.exists() and not output.is_dir():
        raise ValueError(f"output path is not a directory: {output}")
    if output.exists() and any(output.iterdir()) and not overwrite:
        raise ValueError(f"output directory is not empty: {output}; choose a new directory or pass --overwrite")
    output.mkdir(parents=True, exist_ok=True)
    if not overwrite:
        return
    known_files = [output / name for name in
                   ("document.json", "document.md", "structures.md", "raw-layout.txt", "extraction_report.json")]
    renders = output / "renders"
    render_files = []
    for path in known_files:
        if path.exists() and path.is_dir():
            raise ValueError(f"refusing to replace a directory where a generated file is expected: {path}")
    if renders.exists():
        if renders.is_symlink() or not renders.is_dir():
            raise ValueError(f"refusing to replace symlink/non-directory renders path: {renders}")
        for path in renders.iterdir():
            if not path.is_file() or not re.fullmatch(r"page-\d{4}\.png", path.name):
                raise ValueError(f"refusing to clean unrecognized render output: {path}")
            render_files.append(path)
    for path in known_files + render_files:
        if path.exists() or path.is_symlink():
            path.unlink()
    if renders.exists():
        renders.rmdir()


def main(argv=None):
    started = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Actual source PDF")
    parser.add_argument("--output", required=True, type=Path, help="Directory for extracted JSON, Markdown, and previews")
    parser.add_argument("--render-pages", default="", help="Optional 1-based pages to render, e.g. 1,3-5")
    parser.add_argument("--ocr-pages", default="", help="Optional low-text pages to OCR, e.g. 2,4-6")
    parser.add_argument("--ocr-lang", default="eng", help="Installed Tesseract language expression; default: eng")
    parser.add_argument("--dpi", type=int, default=200, help="Preview/OCR resolution; default: 200")
    parser.add_argument("--time-budget", type=float, default=600,
                        help="Cumulative local extraction budget in seconds (1-850); default: 600")
    parser.add_argument("--overwrite", action="store_true",
                        help="Replace only known generated outputs; unrelated files are retained")
    args = parser.parse_args(argv)
    deadline = started + args.time_budget

    source = args.input.expanduser().resolve()
    output = args.output.expanduser().resolve()
    try:
        prepare_output_directory(output, args.overwrite)
    except (OSError, ValueError) as exc:
        print(f"error: cannot prepare output directory {output}: {exc}", file=sys.stderr)
        return 2
    report = {"schema_version": SCHEMA_VERSION, "status": "failed", "generated_at": utc_now(),
              "source": str(source), "time_budget_seconds": args.time_budget,
              "warnings": [], "uncertainties": [], "operations": []}
    if not source.is_file():
        report["error"] = "input PDF does not exist or is not a file"
        write_json(output / "extraction_report.json", report)
        print(f"error: {report['error']}: {source}", file=sys.stderr)
        return 2
    try:
        render_pages = parse_page_selection(args.render_pages)
        ocr_pages = parse_page_selection(args.ocr_pages)
    except ValueError as exc:
        report["error"] = str(exc)
        write_json(output / "extraction_report.json", report)
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.dpi < 72 or args.dpi > 600:
        report["error"] = "dpi must be between 72 and 600"
        write_json(output / "extraction_report.json", report)
        print(f"error: {report['error']}", file=sys.stderr)
        return 2

    if not 1.0 <= args.time_budget <= 850.0:
        report["error"] = "time-budget must be between 1 and 850 seconds"
        write_json(output / "extraction_report.json", report)
        print(f"error: {report['error']}", file=sys.stderr)
        return 2

    pdftotext = shutil.which("pdftotext")
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    report["tools"] = {"pdftotext": pdftotext, "pdftotext_version": first_version_line(pdftotext, deadline),
                       "pdftoppm": pdftoppm, "tesseract": tesseract}
    if not pdftotext:
        report["error"] = "required executable not found on PATH: pdftotext"
        write_json(output / "extraction_report.json", report)
        print(f"error: {report['error']}", file=sys.stderr)
        return 2

    try:
        completed = run_process([pdftotext, "-bbox-layout", "-enc", "UTF-8", str(source), "-"], timeout=300, deadline=deadline)
        if completed.returncode != 0 or not completed.stdout:
            message = decode(completed.stderr).strip() or "pdftotext bbox extraction failed"
            report["error"] = message
            if re.search(r"password|encrypted", message, re.I):
                report["error_kind"] = "encrypted_or_password_protected"
            write_json(output / "extraction_report.json", report)
            print(f"error: {message}", file=sys.stderr)
            return 2
        report["operations"].append("pdftotext -bbox-layout -enc UTF-8 (stdout)")
        pages = parse_bbox_xml(completed.stdout)
        if not pages:
            report["error"] = "no pages were found in the PDF bbox output"
            write_json(output / "extraction_report.json", report)
            print(f"error: {report['error']}", file=sys.stderr)
            return 2
        try:
            layout = run_process([pdftotext, "-layout", "-enc", "UTF-8", str(source), "-"], timeout=300, deadline=deadline)
            if layout.returncode != 0:
                raise RuntimeError(decode(layout.stderr).strip() or "pdftotext layout extraction failed")
            layout_text, replaced = decode_checked(layout.stdout)
            (output / "raw-layout.txt").write_text(layout_text, encoding="utf-8", newline="\n")
            report["operations"].append("pdftotext -layout -enc UTF-8 (stdout)")
            if replaced:
                report["warnings"].append("secondary layout text contained invalid UTF-8; replacement characters were inserted and require visual verification")
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            report["warnings"].append(f"secondary layout-text extraction failed: {exc}")

        rendered = {}
        requested_renders = sorted(set(render_pages) | set(ocr_pages))
        invalid_pages = [page for page in requested_renders if page > len(pages)]
        for page in invalid_pages:
            report["warnings"].append(f"requested page {page} exceeds extracted page count {len(pages)}")
        for page_number in [page for page in requested_renders if page <= len(pages)]:
            if time.monotonic() >= deadline:
                report["warnings"].append("cumulative time budget exhausted before all requested previews/OCR")
                break
            if not pdftoppm:
                report["warnings"].append("pdftoppm is unavailable; requested page previews/OCR cannot be generated")
                break
            try:
                rendered[page_number] = render_page(pdftoppm, source, output / "renders", page_number, args.dpi, deadline)
                report["operations"].append(f"rendered page {page_number} at {args.dpi} dpi")
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
                report["warnings"].append(f"page {page_number} render failed: {exc}")

        if ocr_pages and not tesseract:
            report["warnings"].append("tesseract is unavailable; requested OCR pages were not recognized")
        elif ocr_pages:
            report["tools"]["tesseract_version"] = first_version_line(tesseract, deadline)
        for page_number in [page for page in ocr_pages if page <= len(pages)]:
            if time.monotonic() >= deadline:
                report["warnings"].append("cumulative time budget exhausted before all requested OCR pages")
                break
            page = pages[page_number - 1]
            existing_chars = len(re.sub(r"\s+", "", "".join(block["text"] for block in page["blocks"])))
            if existing_chars >= LOW_TEXT_CHARS:
                report["warnings"].append(f"page {page_number} already has {existing_chars} non-whitespace text characters; OCR not merged to avoid duplication")
                continue
            if not tesseract or page_number not in rendered:
                continue
            try:
                count = ocr_page(tesseract, rendered[page_number], page, args.ocr_lang, deadline)
                report["operations"].append(f"tesseract OCR page {page_number}, language={args.ocr_lang}, blocks={count}")
                if count == 0:
                    report["warnings"].append(f"OCR returned no words for page {page_number}")
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
                report["warnings"].append(f"page {page_number} OCR failed: {exc}")

        mark_headers_and_footers(pages)
        mark_margin_notes(pages)
        low_text_pages = []
        for page in pages:
            classify_structures(page)
            crossings = geometry_reading_order(page)
            if crossings:
                report["uncertainties"].append({"kind": "overlapping_wide_and_column_blocks", "page": page["page"],
                                                "block_pairs": crossings,
                                                "action": "compare source_order and reading_order with the rendered page"})
            page["character_count"] = len(re.sub(r"\s+", "", "".join(block["text"] for block in page["blocks"])))
            low_confidence = [block["id"] for block in page["blocks"] if has_ocr_confidence_issue(block)]
            if low_confidence:
                report["uncertainties"].append({"kind": "low_or_missing_ocr_confidence", "page": page["page"],
                                                "source_ids": low_confidence,
                                                "action": "inspect the retained page image and word-level ocr_confidence values"})
            if page["character_count"] < LOW_TEXT_CHARS:
                low_text_pages.append(page["page"])
        if low_text_pages:
            report["uncertainties"].append({"kind": "low_text_pages", "pages": low_text_pages,
                                            "action": "inspect rendered pages; use OCR only when a text layer is absent or inadequate"})

        status = "partial" if report["warnings"] or report["uncertainties"] or low_text_pages else "success"
        document = build_document(source, pages, status)
        write_json(output / "document.json", document)
        write_document_markdown(output / "document.md", document)
        write_structure_markdown(output / "structures.md", document)
        report["status"] = status
        report["page_count"] = len(pages)
        report["block_count"] = sum(len(page["blocks"]) for page in pages)
        report["table_candidate_count"] = sum(len(page.get("table_candidates", [])) for page in pages)
        report["formula_candidate_count"] = sum("formula" in block["candidates"] for page in pages for block in page["blocks"])
        report["embedded_formula_line_count"] = sum(len(page.get("formula_candidates", [])) for page in pages)
        report["low_text_pages"] = low_text_pages
        report["outputs"] = ["document.json", "document.md", "structures.md"]
        if (output / "raw-layout.txt").exists():
            report["outputs"].append("raw-layout.txt")
        if rendered:
            report["outputs"].append("renders/")
        report.pop("error", None)
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        write_json(output / "extraction_report.json", report)
        print(json.dumps({"status": status, "pages": len(pages), "blocks": report["block_count"],
                          "low_text_pages": low_text_pages, "output": str(output)}, ensure_ascii=False))
        return 0
    except (ET.ParseError, OSError, subprocess.SubprocessError, ValueError) as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        write_json(output / "extraction_report.json", report)
        print(f"error: {report['error']}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
