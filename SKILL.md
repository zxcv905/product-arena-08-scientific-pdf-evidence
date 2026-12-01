---
name: scientific-pdf-evidence
description: Parse actual scientific PDFs into task-ready front matter, section trees, body blocks, tables, figure captions, formula candidates, references, and page/bounding-box evidence; use for multi-column extraction, scanned-PDF OCR, document-grounded translation, question answering, parameter extraction, verification, or knowledge structuring. Do not trigger for web-only literature search, general scientific discussion, or summarization that does not require reading an actual document.
---

# Scientific PDF case workflow with auditable evidence

## 1. Establish the case before interpreting the paper

1. Read `/input/case.json` and `/input/task.md`; enumerate the actual `/input` materials. Identify the requested operation, scope, language, output fields, and required artifacts. Never infer content from a filename, domain label, or earlier case.
2. Copy `case_id` exactly. Preserve every original `output_contract` field and declared type in the final `/app/output/result.json`; add `status`, `sources`, `uncertainty`, and `change_records` when absent.
3. Use `/app/work` for intermediate extraction and `/app/output` for final results. Do not invent values merely to populate a required field. Distinguish an unreported value, an unreadable value, and a failed operation.
4. For a multi-PDF case, use separate work/output subdirectories per document, then assemble the requested top-level result without mixing evidence IDs or source files.

## 2. Run the contract-first default workflow

Resolve scripts from this loaded Skill's directory, not the caller's working directory. Check `python3` first and use `python` only when `python3` is unavailable. The required external tool is `pdftotext`; detect optional `pdftoppm` and `tesseract` rather than assuming them.

```bash
python3 <skill-dir>/scripts/run_case.py \
  --input <actual.pdf> \
  --case /input/case.json \
  --task /input/task.md \
  --work /app/work \
  --output /app/output \
  --render-pages 1
```

This single entry point performs the following operations:

1. Creates an honest partial `/app/output/result.json` before extraction, with no fabricated scientific fields.
2. Calls `pdf_extract.py` and retains its raw block/line/word evidence under `/app/work/extracted`.
3. Writes `/app/output/reading_pack.json`, `/app/output/navigation.md`, and `/app/output/evidence_index.json`.
4. Records actual operations, extractor uncertainties, source SHA-256, and declared artifacts. It leaves the result partial until the Agent completes the original case fields.

Read `navigation.md` first, then use `reading_pack.json` for the main task. Use the larger raw `document.json` only for native source order, exact word tokens, or detailed coordinates. Select relevant sections or literal terms instead of reading the entire pack:

```bash
python3 <skill-dir>/scripts/query_pack.py --pack /app/output/reading_pack.json --section 2.1
python3 <skill-dir>/scripts/query_pack.py --pack /app/output/reading_pack.json --search "learning rate" --max-results 10
```

- `reading_pack.json` contains title, author/affiliation/contact line candidates, abstract, keywords, a flat section list plus parent/child tree, exact content blocks, tables and captions, figure captions, display/embedded formula candidates, block-level reference candidates, footnote candidates, and page-region maps.
- `navigation.md` is the compact outline and quality-gate view. It is not a substitute for the requested answer.
- `evidence_index.json` resolves raw block/line IDs and organized section/table/figure/formula/reference IDs to page, bounding box, text, and text hash.
- `document.json` retains both `source_order` and geometry-inferred `reading_order`; neither is a scientific ground-truth label. Header/footer/margin candidates remain available and outside body order.

To add answer-relevant previews or OCR, rerun the same entry with explicit pages and `--overwrite`; this reproduces tool-owned extraction/pack files but preserves an existing `result.json`. Keep cumulative work within the 900-second case budget.

```bash
python3 <skill-dir>/scripts/run_case.py \
  --input <actual.pdf> --case /input/case.json --task /input/task.md \
  --work /app/work --output /app/output \
  --render-pages 1,4,7 --ocr-pages 4 --ocr-lang eng --time-budget 250 --overwrite
```

OCR pages with at least 20 non-whitespace text-layer characters are skipped to avoid duplicate layers. If Tesseract or its requested language is unavailable, report the unperformed operation; never claim OCR ran.

## 3. Turn the reading pack into the requested result

Prioritize the actual case answer, translation, extraction, verification, or knowledge structure. Do not replace it with a generic summary or merely point to auxiliary files when the contract expects values.

- **Full-document parsing:** populate every requested structural component. Include front matter, section hierarchy and body, figure/table captions, table cells, formulas and equation numbers when present, reference blocks, footnote candidates, and header/footer/page mappings. Preserve `structure_status` or equivalent uncertainty for inferred structures.
- **Targeted question answering or parameter extraction:** use the outline to locate relevant sections, then read the exact content blocks and answer only the requested scope. Do not fill unreported parameters from domain knowledge.
- **Translation or restructuring:** preserve the source block mapping and requested target language; do not silently correct source numbers, symbols, or conflicting statements.
- **Derived comparisons or calculations:** label them as derived and retain evidence for every input value.

Author, affiliation, abstract, section, caption, footnote, table, formula, and reference labels are organized candidates, not guaranteed semantic labels. Reference blocks are not automatically split into individual bibliographic entries. A figure caption locates a caption; it does not establish figure semantics or a complete graphical-region bounding box.

Remove the `pending_output_contract` uncertainty only after all original fields have been populated or individually accounted for. Replace it with specific unresolved items when necessary.

## 4. Verify answer-relevant structure against the original

1. **Coverage and order:** Check title/front matter, abstract boundaries, appendix cover and lettered appendices, page transitions, dropped lines, cross-column joins, ligatures, Greek letters, punctuation, and superscript/subscript placement. Compare native and geometry order when they disagree.
2. **Sections and references:** Verify hierarchy from actual numbering and visual context. Do not let references absorb an appendix or interpret author initials as headings. Preserve every requested reference even when entry splitting is unresolved.
3. **Tables:** Inspect every table used in the answer. Check caption association, multi-row/multi-column headers, units, footnotes, blank versus not-reported cells, ragged rows, and continuations. `detection_scope`, `ragged_row_count`, and `merged_cells: "not_inferred"` do not establish verified cell structure.
4. **Figures and formulas:** Distinguish true captions from in-text `Figure/Table … shows/presents` references. Keep display formula blocks separate from embedded formula lines. Do not turn an uncertain visual formula into confident LaTeX.
5. **Scans and OCR:** Treat low-text pages as unresolved until inspected or explicitly excluded. Retain OCR method, language, image, and word confidence. No text layer does not mean a blank page.

Explained structural overlaps are recorded under `layout.structural_overlap_exclusions`; this audit trail does not eliminate the need to inspect answer-relevant pages.

## 5. Bind claims to resolvable evidence

Unless the case specifies another shape, use evidence entries such as:

```json
{
  "source_id": "p0002-b0007",
  "page": 2,
  "bbox": [52.0, 310.4, 286.8, 365.1],
  "locator": "Section 2, paragraph beginning with the quoted text",
  "quote": "A short exact excerpt from the extracted source block"
}
```

A page alone is insufficient when a block, line, table, figure, formula, or section ID is available. Quotes must be exact after whitespace normalization. Keep separate locations for conflicting values. Do not cite an ID that is absent from `document.json` or `evidence_index.json`.

Save all declared artifacts under `/app/output`. If editable Office, slide, or diagram outputs are requested, also produce real PDF/PNG previews with the available renderer and inspect them.

## 6. Validate and finalize honestly

```bash
python3 <skill-dir>/scripts/check_result.py \
  --case /input/case.json \
  --result /app/output/result.json \
  --document /app/work/extracted/document.json \
  --evidence-index /app/output/evidence_index.json
```

The checker validates `case_id`, original fields/types, runtime metadata, evidence IDs, page/bbox consistency, exact whitespace-normalized quotes, and declared artifact existence/readability. Exit 0 does not prove scientific correctness or visual fidelity. Exit 1 requires correction. Exit 2 requires manual handling of the actual schema or inputs.

Use these status meanings:

- `success`: every requested output is complete, evidence-bound, checked, and has no undisclosed unresolved gap.
- `partial`: a usable result exists, but requested content, structure, or artifacts remain unresolved.
- `unable_to_determine`: readable material is insufficient or conflicting for the central requested judgment.
- `failed`: tool/runtime failure prevented a usable main result.
- `refused`: an explicit policy or authorization prevents the requested operation.

`uncertainty` entries must identify the concrete gap and manual takeover point. `change_records` must describe operations actually performed. Return the real output paths, final status, and remaining limitations concisely.

## 7. Low-level diagnostic fallback

Use the extractor directly only for diagnosis or a custom workflow:

```bash
python3 <skill-dir>/scripts/pdf_extract.py --input <actual.pdf> --output <new-extraction-dir>
```

It writes `document.json`, `document.md`, `structures.md`, optional `raw-layout.txt`, and `extraction_report.json`. Fatal input/extraction errors return nonzero. If `pdftotext` is unavailable, use the runtime's declared PDF resource directly and preserve equivalent page/block evidence; disclose the substitution.
