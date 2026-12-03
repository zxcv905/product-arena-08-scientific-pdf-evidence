---
name: scientific-pdf-evidence
description: Parse user-supplied scientific PDFs into structured text, sections, table/formula/caption candidates, and page/bounding-box evidence; use for multi-column extraction, scanned-PDF OCR, document-grounded translation, question answering, parameter extraction, verification, or knowledge structuring. Do not trigger for web-only literature search, general scientific discussion, or summarization that does not require reading an actual document.
---

# Scientific PDF extraction with auditable evidence

## 1. Establish the actual case contract

1. Read `/input/case.json` and `/input/task.md` before parsing. Enumerate the actual `/input` materials and identify the requested operation, scope, language, output fields, and artifacts. Never infer paper content from a file name, domain label, or prior case.
2. Copy `case_id` exactly and preserve every original `output_contract` field and declared type, including fields nested under JSON-Schema-like `properties` or `fields` and object fields under array `items`. Keep every original field name (including punctuation) and its container nesting; never flatten, rename, or drop case-specific fields. Add `status`, `sources`, `uncertainty`, and `change_records` when not already present. Use `null` only where the declared type permits it (or where a legacy field has no declared type); do not replace a nullable object with an invented object. A partial result retains the same original fields and states its remaining limits rather than omitting nested keys or auto-filling answers.
3. Create `/app/work` and `/app/output`. Save a usable `/app/output/result.json` early with honest `status: "partial"` and any already supported results. Do not leave initialization placeholders, empty evidence, or unresolved requested items under a final `success` status.
4. If input material is absent or unreadable, record the concrete missing path or tool error, preserve any usable partial output, and do not fabricate a document or answer.

## 2. Extract once, then inspect selectively

Resolve the script from this loaded Skill's directory, not the process working directory. Check `python3` first and use `python` only if `python3` is unavailable. The required external tool is `pdftotext`; `pdftoppm` and `tesseract` are optional and must be detected rather than assumed.

```bash
python3 <skill-dir>/scripts/pdf_extract.py --input <actual.pdf> --output /app/work/extracted
```

The script uses only the Python standard library. It writes `document.json`, `document.md`, `structures.md`, `raw-layout.txt` when available, and `extraction_report.json`. It returns nonzero for fatal input/extraction errors. Read the report before using the text.

- `document.json` is the canonical structured representation. Each block has a stable `id` (used as `source_id` in evidence), native `source_index`, extraction method, page, bounding box, lines, and original word tokens. Coordinates are PDF points with the origin reported by Poppler at the top-left.
- `source_order` preserves the parser's native block sequence. `reading_order` is a geometry-based candidate, not ground truth. `raw-layout.txt` supplies an independent fixed-layout view. Compare them when a sentence, table, or answer depends on order.
- Cross-page position-consistent edge text and page numbers are separated as header/footer candidates; narrow, tall side notes are retained as margin candidates outside body order. None is silently discarded from JSON or a full-structure deliverable.
- Low-text pages, overlapping wide/column blocks, requested OCR failures, preview failures, and low/missing OCR confidence are reported. Extraction status remains `partial` while such uncertainties are unresolved. Treat low-text pages as unresolved until the original page has been inspected or explicitly excluded by the task.

For a text-layer PDF, render only pages whose reading order, tables, formulas, glyphs, or figures affect the requested answer. For OCR, explicitly select low-text pages and an installed language; retain the images used for recognition.

```bash
python3 <skill-dir>/scripts/pdf_extract.py --input <actual.pdf> --output /app/work/inspected --render-pages 1,4 --ocr-pages 4 --ocr-lang eng
```

Use a fresh output directory for the second invocation, or `--overwrite` only for outputs owned by the tool; overwrite removes known prior outputs so they cannot be misreported as current evidence. The extractor's cumulative time budget defaults to 600 seconds and must remain within 850 seconds, reserving part of the official 900-second case budget for reasoning and final artifacts. OCR requests on pages with at least 20 non-whitespace text-layer characters are skipped to avoid duplication. For a garbled but nonempty text layer, use the available OCR resource as a separately recorded fallback. If `tesseract` is unavailable or a requested language is missing, report that limitation; never claim OCR ran.

## 3. Verify structure before using it as evidence

1. **Text and order:** Compare relevant blocks with the rendered page. Check dropped lines, cross-column joins, page-boundary continuations, ligatures, Greek letters, punctuation, and superscript/subscript placement. Preserve page boundaries unless a continuation is visibly established. Keep both competing readings when they cannot be resolved.
2. **Sections and coverage:** Build the requested title, author/affiliation, abstract, numbered section hierarchy, captions, footnotes, references, headers/footers, and page mapping from actual blocks. Detector labels are candidates; determine hierarchy from numbering and visual context rather than block order alone.
3. **Tables:** Inspect every table used in the answer. Verify caption association, multi-row/multi-column headers, cell ownership, units, footnotes, blank versus not-reported cells, and continued tables across pages. `structures.md` contains inferred row candidates only; `detection_scope` distinguishes full-page from column-local detection, and ragged rows are counted for review. Neither field establishes merged-cell structure. Correct the task-facing table while retaining source IDs and page/bounding-box provenance.
4. **Formulas and special characters:** Preserve extracted symbols and equation numbers verbatim. Display-like blocks and embedded formula lines are separate candidates; an embedded line does not make its whole prose block a formula. Use the rendered page to check ambiguity. Do not turn a visually uncertain formula into confident LaTeX or infer scientific meaning that the task does not request.
5. **Figures/scans:** Record figure and caption locations. Use OCR output with its method and confidence, and flag low-confidence or unreadable regions specifically. No text layer is a processing condition, not evidence that the page is blank.

## 4. Produce the requested main result

Prioritize the case's actual answer, translation, extraction, verification, or knowledge structure over auxiliary diagnostics. Follow the requested schema and output medium. For full-document tasks, retain all requested structural elements; for targeted tasks, do not substitute a generic full-paper summary for the requested fields.

Bind every consequential claim or extracted value to real evidence. Unless the case specifies another evidence shape, use entries such as:

```json
{
  "source_id": "p0002-b0007",
  "page": 2,
  "bbox": [52.0, 310.4, 286.8, 365.1],
  "locator": "Section 2, paragraph beginning with the quoted text",
  "quote": "A short exact excerpt from the extracted source block"
}
```

A page number alone is insufficient when a more precise block, field, table, figure, or formula locator is available. Translations and derived comparisons must point to the source spans used. Calculations must be identified as derived and retain their input evidence. Do not use domain knowledge to fill unreported values. When materials conflict, report the conflicting values and their separate locations.

Save editable artifacts under `/app/output`. If the case requests editable Office, slide, or diagram outputs, also produce real PDF/PNG previews with the available renderer and inspect them; do not state that a preview exists before it is generated.

## 5. Finalize honestly and validate

Use these status meanings consistently:

- `success`: every requested output is complete, evidence-bound, checked, and has no undisclosed unresolved gap.
- `partial`: a usable result exists, but some requested content, page, structure, or artifact remains unresolved.
- `unable_to_determine`: readable material is insufficient or conflicting for the central requested judgment.
- `failed`: tool/runtime failure prevented a usable main result.
- `refused`: the request cannot be performed for an explicit policy or authorization reason.

`uncertainty` is an array of specific remaining gaps, each with its page/block or missing input and a concrete manual takeover point. `change_records` records actual extraction commands, OCR/render operations, reading-order choices, structural corrections, and output revisions; never invent timestamps, tool versions, scores, or successful operations.

Run the deterministic checker when the case uses a supported contract shape:

```bash
python3 <skill-dir>/scripts/check_result.py --case /input/case.json --result /app/output/result.json
```

The checker recursively checks declared `properties`/`fields` and object-array `items`, reporting the original nested paths. It only reads the case and result: it never creates missing keys, populates placeholders, or supplies answers. Empty arrays remain empty; declared nullable values remain `null` without fabricated children. A `partial` status still requires all original fields plus a nonempty `uncertainty` array.

Exit 0 means only that supported recursive contract/metadata checks passed. Exit 1 requires correction. Exit 2 means the input or contract shape needs manual inspection, not automatic acceptance. Independently parse `result.json`, compare all original keys and types, verify that evidence IDs exist in `document.json`, and confirm that final artifacts open. Return the actual output paths, final status, and unresolved limitations concisely.
