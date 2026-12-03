# Usage, method, limits, and synthetic example

## Dependencies and invocation

The Skill has no Python package dependency. It requires Python 3 and Poppler `pdftotext` on `PATH`. Poppler `pdftoppm` is needed only for rendered page previews and the OCR workflow. Tesseract is needed only when OCR is explicitly requested; the requested language data must already be installed. No network service, private file, current-working-directory resource, or implicit installation is required.

Check the actual runtime before use:

```bash
command -v python3
command -v pdftotext
command -v pdftoppm
command -v tesseract
tesseract --list-langs
```

If `python3` is unavailable, check `python`. If `pdftotext` is unavailable, use the runtime's declared PDF text resource directly and preserve equivalent page/block provenance. If an optional renderer or OCR tool is unavailable, keep the text-layer result and disclose the specific unperformed operation.

From any working directory, invoke the scripts by their absolute paths under the loaded Skill directory:

```bash
python3 <skill-dir>/scripts/pdf_extract.py \
  --input /input/article.pdf \
  --output /app/work/extracted \
  --render-pages 1,3

python3 <skill-dir>/scripts/check_result.py \
  --case /input/case.json \
  --result /app/output/result.json \
  --document /app/work/extracted/document.json
```

With `--document`, the checker resolves `source_id`/`source_ids` references recursively against block, line, table, and embedded-formula records. It also checks supplied page and bounding-box metadata for single-source entries and requires quotations to be exact whitespace-normalized substrings. A successful document-grounded result must contain at least one such reference. Omitting `--document` retains the original contract-only check for manual or unsupported workflows; it does not establish evidence validity.

Use a new extraction directory for an independent run. `--overwrite` removes the tool's known JSON/Markdown/text outputs and recognized `renders/page-NNNN.png` files before rerunning; unrelated files are retained, and an unrecognized render is refused rather than deleted. Input and output paths are explicit; scripts resolve no resource relative to the caller's working directory.

The cumulative extraction budget defaults to 600 seconds and is constrained to 1–850 seconds with `--time-budget`, leaving time for Agent reasoning and final outputs within the official 900-second case budget. Exhausting the budget produces a warning and an honest failed/partial report rather than silently continuing through unbounded page operations. Explicit OCR requests are skipped for pages already containing at least 20 non-whitespace text-layer characters to avoid duplicate layers; for an inadequate/garbled text layer, use the available OCR resource directly and disclose the separate operation.

## Outputs and method

- `document.json`: source file name and SHA-256, status, page dimensions, stable block IDs, native source order, geometry-inferred reading order, line/word text, bounding boxes, extraction methods, structural candidates, and word-level confidence for OCR tokens.
- `document.md`: readable block text in the candidate reading order with page, source ID, bounding box, method, and candidate labels in adjacent comments.
- `structures.md`: section, caption, display/embedded-formula, and table candidates. Embedded formula lines retain their source block and line IDs. Inferred table rows use HTML without implying that the first row is a header; detection scope and ragged-row counts are explicit.
- `raw-layout.txt`: a secondary `pdftotext -layout` view, when that operation succeeds.
- `renders/page-NNNN.png`: real rendered pages requested with `--render-pages` or used by OCR.
- `extraction_report.json`: actual tools/version query results, operations, warnings, uncertainties, counts, low-text pages, and generated outputs.

Poppler supplies the text layer and word coordinates. The script groups lines and blocks, separates cross-page position-consistent edge text/page numbers from body candidates, and retains narrow, tall side notes as margin candidates outside body reading order. It generates a conservative band-and-column reading-order candidate: wide blocks and full-page table candidates act as band separators, while single-column tables remain within their column. Native source order is retained for comparison. Geometry-based table detection aligns lines across separate blocks in full-page and per-column passes, allows ragged rows and internal one-cell labels, uses numeric evidence plus caption/column constraints, and suppresses candidates that mix independent columns. Captions are linked by horizontal overlap and vertical proximity. Formula detection distinguishes display-like blocks from embedded line candidates rather than relabeling an entire prose block. Merged cells and exact split-column semantics deliberately remain unresolved. OCR, when requested, uses Tesseract TSV word boxes transformed back into PDF coordinates.

## Limits and self-check

The Skill does not guarantee correct reading order for every layout, complete mathematical LaTeX recovery, merged-cell inference, figure semantics, or OCR correctness. A candidate label is not a verified structure. Ragged table rows may preserve a complete line in one cell when the column split is ambiguous; caption linkage and such rows require visual review. Scanned pages, encrypted PDFs, malformed fonts, unusual page numbering, image-only tables, and overlapping wide/column blocks require the specific report or visual check described in `SKILL.md`.

Before finalizing a case:

1. Compare every answer-relevant passage, table, and formula with its rendered source page.
2. Confirm that no low-text page has been silently treated as blank.
3. Follow each important answer to an existing `source_id`, page, locator, and exact short quotation.
4. Check continued sentences and tables across pages without inventing a join.
5. Parse `result.json`; compare `case_id`, every original contract key/type, status, sources, uncertainty, and change records with `/input/case.json` and `task.md`.
6. Open all declared artifacts and any required previews. A successful contract check does not prove scientific correctness.

## Minimal synthetic interface example

**Example only:** the following input and output illustrate the interface; they are not an official case, a benchmark result, or a measured score.

Input: a one-page, text-layer PDF named `mini.pdf` containing the sentence `Alpha = 0.05.` in a block whose extracted bounding box is `[72, 90, 180, 104]`.

```bash
python3 <skill-dir>/scripts/pdf_extract.py --input mini.pdf --output extracted-mini
```

Illustrative `document.json` excerpt:

```json
{
  "schema_version": "1.0",
  "status": "success",
  "pages": [
    {
      "page": 1,
      "blocks": [
        {
          "id": "p0001-b0001",
          "method": "pdf_text_layer",
          "bbox": [72.0, 90.0, 180.0, 104.0],
          "text": "Alpha = 0.05."
        }
      ]
    }
  ]
}
```

Illustrative evidence entry for a task asking for the alpha value:

```json
{
  "source_id": "p0001-b0001",
  "page": 1,
  "bbox": [72.0, 90.0, 180.0, 104.0],
  "locator": "synthetic sentence",
  "quote": "Alpha = 0.05."
}
```

The abbreviated example omits line/token arrays and other required case metadata for readability; actual runs must retain the complete generated structure and original case contract.
