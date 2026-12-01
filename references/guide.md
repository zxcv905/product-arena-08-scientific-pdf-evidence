# Case workflow, output schema, limits, and synthetic example

## Dependencies and installation-free invocation

The Skill requires Python 3 and Poppler `pdftotext` on `PATH`. `pdftoppm` is needed for rendered previews and OCR images. Tesseract is needed only for explicitly requested OCR, with the requested language data already installed. Python code uses only the standard library. No network service, private file, implicit installation, or caller-working-directory resource is required.

Check the actual runtime when needed:

```bash
command -v python3
command -v pdftotext
command -v pdftoppm
command -v tesseract
tesseract --list-langs
```

Use `python` only if `python3` is unavailable. Invoke every script by its absolute path under the loaded Skill directory. `run_case.py` resolves the sibling extractor and checker logic relative to its own file.

## Default case invocation

```bash
python3 <skill-dir>/scripts/run_case.py \
  --input /input/article.pdf \
  --case /input/case.json \
  --task /input/task.md \
  --work /app/work \
  --output /app/output \
  --render-pages 1
```

The input PDF must be the actual case material; `article.pdf` is only an interface placeholder. The default extractor time budget is 600 seconds and can be set to 1–850 seconds with `--time-budget`. Reserve sufficient time within the official 900-second case budget for reasoning, visual verification, and final outputs.

The entry point creates a partial `result.json` before extraction. It does not populate scientific fields with empty strings, zeroes, or guessed values. If extraction fails, it records `failed` and the actual error path. If an existing `result.json` is present, a rerun preserves it.

Use a fresh work directory for independent runs. `--overwrite` replaces only tool-owned extraction outputs, recognized `renders/page-NNNN.png`, and the three generated pack files. It preserves `result.json` and unrelated files; unrecognized render files are refused rather than deleted.

To inspect additional pages or request OCR:

```bash
python3 <skill-dir>/scripts/run_case.py \
  --input /input/article.pdf --case /input/case.json --task /input/task.md \
  --work /app/work --output /app/output \
  --render-pages 1,3-5 --ocr-pages 4 --ocr-lang eng \
  --time-budget 250 --overwrite
```

OCR requests on pages already containing at least 20 non-whitespace text-layer characters are skipped to prevent duplicate layers. For a garbled but nonempty text layer, use the available OCR resource as a separately recorded fallback and disclose the operation.

## Final outputs under `/app/output`

### `result.json`

Contains the exact `case_id`, `status`, `sources`, `uncertainty`, and `change_records`, plus generated artifact declarations. The Agent must populate every original `output_contract` field and update status/uncertainty before finalization. `pending_output_contract` is an explicit unfinished-work marker, not an answer.

### `reading_pack.json`

This is the primary task-facing structured representation:

- `front_matter.title`: exact title block with source ID, page, and bounding box.
- `front_matter.authors`, `affiliations`, `contacts`: line-level role candidates with line and block provenance.
- `front_matter.abstract` and `keywords`: heading source and exact content blocks.
- `sections`: numbered or unnumbered heading candidates, numeric/letter hierarchy levels, parent and child IDs, page range, heading evidence, and exact content blocks. Content kinds distinguish text, captions, table cells, formulas, and reference-block candidates.
- `section_tree`: root section IDs; nested navigation is available through each section's `children` without duplicating content.
- `tables`: extractor table candidates, rows/cells, source blocks, caption text, detection scope, ragged-row count, section assignment, and verification status.
- `figures`: figure-caption candidates and caption locations. `location_kind: caption_bbox` deliberately does not claim a complete graphical-region box.
- `formulas`: display-block and embedded-line candidates, source IDs, text, optional equation number, and section assignment.
- `reference_blocks`: block-level bibliographic candidates. Multiple entries inside one block are not silently split.
- `footnote_candidates`: conservative marker-and-bottom-position candidates.
- `page_regions`: page dimensions, body order, header/footer/margin source IDs, and layout diagnostics.

Every content item retains the exact extractor block text and `source_id`. Organized labels remain candidates; the structure status is not a scientific correctness guarantee.

### `navigation.md`

A compact outline of source hash, extraction status, front matter, section hierarchy, tables, figures, formulas, and extractor quality gates. Read it before the JSON pack to plan relevant-page inspection.

### `evidence_index.json`

A unified `records` map for blocks, lines, tables, formulas, sections, figure captions, and reference blocks. Each record provides kind, page, bounding box, text, and SHA-256 of the text; grouped records also retain member source IDs. It supports mechanical evidence validation and independent review.

### Focused queries

Avoid reading a large reading pack end to end when the task is targeted:

```bash
python3 <skill-dir>/scripts/query_pack.py --pack /app/output/reading_pack.json --section 2.1
python3 <skill-dir>/scripts/query_pack.py --pack /app/output/reading_pack.json --search "learning rate" --max-results 10
```

`--section` accepts an exact section ID, exact number, or case-insensitive title substring and returns complete content blocks. `--search` is literal rather than a regular expression and returns matching front-matter, section, table, figure, and formula records with source IDs. Use `--output` to save a UTF-8 JSON result. No matches are a valid empty result; malformed input or an invalid result limit returns exit 2.

## Intermediate evidence under `/app/work`

- `case_contract.json`: actual case ID, input name, original output fields/specifications, and task/result paths.
- `extracted/document.json`: canonical raw representation with native `source_order`, geometry `reading_order`, exact word tokens, coordinates, extraction methods, and structural candidates.
- `extracted/document.md`: readable block sequence with adjacent source/bbox/method comments.
- `extracted/structures.md`: section/caption/formula/table candidates and source-linked HTML table rows.
- `extracted/raw-layout.txt`: secondary `pdftotext -layout` view when available.
- `extracted/extraction_report.json`: actual tool detection, operations, warnings, uncertainties, counts, and outputs.
- `extractor.stdout.txt` and `extractor.stderr.txt`: actual child-process output.

Poppler supplies the text layer and coordinates. The extractor groups lines/blocks, separates repeated position-consistent edge text and page numbers, retains narrow/tall margin notes, and computes a band-and-column reading-order candidate. Full-page and per-column table passes align words by horizontal row geometry, permit ragged rows, require numeric/caption evidence, and suppress cross-column contamination. Display formula blocks and embedded formula lines remain distinct.

The organizer recognizes split numeric and lettered appendix headings, appendix cover headings, and common in-text figure/table reference verbs. It assigns front matter and sections by the retained reading-order candidate. Explained front-matter or split-heading overlaps are stored in `layout.structural_overlap_exclusions`; unexplained overlaps remain extractor uncertainties.

## Evidence and artifact checker

```bash
python3 <skill-dir>/scripts/check_result.py \
  --case /input/case.json \
  --result /app/output/result.json \
  --document /app/work/extracted/document.json \
  --evidence-index /app/output/evidence_index.json
```

The checker verifies original contract keys/types and runtime metadata. With document/index arguments it also recursively checks `source_id`/`source_ids`, page consistency, bounding boxes, exact whitespace-normalized quote containment, and declared artifact existence. JSON artifacts must parse. A document-backed `success` requires at least one resolvable evidence reference.

Exit codes: 0 for passed mechanical checks, 1 for validation errors, and 2 for unreadable input or unsupported contract shapes requiring manual handling. None certifies scientific correctness, reading order, or visual fidelity.

## Limits and required review

The Skill does not guarantee arbitrary reading order, individual author-name segmentation, complete mathematical LaTeX, merged-cell recovery, multi-row header semantics, cross-page table merging, individual reference-entry splitting, figure semantics, or OCR correctness. Ragged rows may preserve a complete line in one cell when column splitting is ambiguous. Caption links, front-matter roles, appendix boundaries, footnotes, and formula candidates require task-level visual review when used in an answer.

Before `success`, inspect every answer-relevant page/table/formula, confirm that no low-text page was treated as blank, resolve all evidence IDs, open all declared artifacts, and remove or replace the pending-contract uncertainty. Keep `partial` when any requested gap remains.

## Minimal synthetic interface example

**Example only:** this is not an official case, benchmark result, or measured score. Suppose `mini.pdf` has one page containing the title `Mini Paper` and the sentence `Alpha = 0.05.`, and `case.json` declares an object field named `parsed_document`.

```bash
python3 <skill-dir>/scripts/run_case.py \
  --input mini.pdf --case case.json --work work-mini --output output-mini
```

An illustrative front-matter fragment is:

```json
{
  "title": {
    "source_id": "p0001-b0001",
    "page": 1,
    "bbox": [72.0, 90.0, 180.0, 104.0],
    "text": "Mini Paper"
  }
}
```

An illustrative evidence entry for the alpha value is:

```json
{
  "source_id": "p0001-b0002",
  "page": 1,
  "bbox": [72.0, 130.0, 180.0, 144.0],
  "locator": "synthetic sentence",
  "quote": "Alpha = 0.05."
}
```

Actual runs retain the complete generated schemas and original case contract; these abbreviated records only illustrate the interface.
