# Reference-consistency CLI guide

## Invocation

No installation or network access is needed. Use Python 3.9+ and invoke the script by its actual Skill path. All four data paths are explicit and required. The output directory must be separate from the manuscript, library, and source trees.

```bash
python /skills/weekly-skill/scripts/reference_check.py \
  --manuscript /input/manuscript \
  --library /input/library \
  --sources /input/sources \
  --output /app/work/audit-1 \
  --case-id CASE_ID_FROM_ACTUAL_INPUT
```

A local working-copy invocation uses the same arguments with `reference-consistency/scripts/reference_check.py`. Relative paths are resolved from the caller's current directory; absolute paths are recommended when the caller works elsewhere. The source path is the supplied evidence corpus, not a URL. Every regular source file is SHA-256 hashed, including PDFs and other formats the CLI does not parse.

To validate and apply an edited duplicate/key plan, use a fresh output directory:

```bash
python /skills/weekly-skill/scripts/reference_check.py \
  --manuscript /input/manuscript --library /input/library \
  --sources /input/sources --output /app/work/audit-with-plan \
  --plan /app/work/audit-1/merge-review.json --case-id CASE_ID_FROM_ACTUAL_INPUT
```

Numeric bracket scanning is off by default. Add `--numeric-citations` only when the actual case uses bracketed numeric citations. The opt-in scanner still ignores brackets at line starts, links, code/math/comments, array-like attachments, and markers not followed by sentence punctuation or a line ending. Inspect `ignored_numeric_bracket_count` and the full manuscript manually. Do not enable it merely to make bracketed data look like citations.

Use `python .../reference_check.py --help` for the complete option list.

## Supported formats and conservative parsing

- **Manuscript:** UTF-8 `.md`, `.markdown`, `.tex`, `.latex`, and `.txt`, either one file or a directory tree. LaTeX citation commands include common `cite...`, `parencite`, `textcite`, `autocite`, `footcite`, `fullcite`, and `nocite` forms with up to two optional arguments in both Markdown and LaTeX. Markdown/text scanning additionally recognizes Pandoc `@key` and `[@key]` forms while excluding email-like `@` uses. Code, comments, verbatim environments, and math are masked. Directory coverage includes every supported text file; other files are inventoried and flagged rather than silently ignored.
- **Library:** UTF-8 `.bib`, `.bibtex`, and `.ris`, either one file or a directory tree. BibTeX supports balanced brace/parenthesis entries, quoted/braced values, and simple concatenation without expanding user-defined string macros. `@comment`, `@preamble`, and `@string` bodies are skipped. RIS uses `TY`/`ER` records, common title/year/container/DOI aliases, repeated author fields, continuation lines, and `ID` as the citation key. A RIS record without `ID` gets a clearly marked parser-only `_ris_record_N` key and a missing-key warning; this is not invented bibliographic metadata.
- **Sources:** any regular file or directory tree. Files are hashed only. PDF/OCR reading and source-to-claim verification must be performed with the case's available tools and recorded separately.
- **Encoding:** input text is UTF-8 with an optional BOM. Offsets are zero-based Unicode character offsets after BOM removal; lines and columns are one-based. Input SHA-256 hashes cover the original bytes.

The parser intentionally does not render TeX, expand arbitrary macros, read EndNote/CNKI binaries, or infer metadata from prose. Unsupported constructs are limitations, not evidence that a citation or record is absent.

## Output files and schemas

Every audit directory contains:

| File | Purpose |
|---|---|
| `audit.json` | Complete input inventories, source closure, parsed entries/citations, exact locations, findings, coverage, output hashes, and limitations |
| `report.md` | Human-readable counts, high-priority locations, plan validation, and limits |
| `merge-review.json` | Editable source-closed duplicate decisions and key-rename plan; all duplicate decisions begin as `pending` |
| `citation-review.json` | One editable claim-placement/source-support review record per citation occurrence, bound by `case_id` and `source_closure` to the audited snapshot |
| `change-ledger.json` | Validation results, applied before/after mappings, evidence, uncertainties, and editable output hashes |
| `plan-validation.json` | Machine-readable plan result, errors, warnings, and changed key mapping |
| `editable/manuscript/...` | Editable UTF-8 manuscript copies, preserving relative IDs |
| `editable/library/...` | Editable BibTeX/RIS copies, synchronized with any safely applied key-based plan |

### `audit.json`

Important top-level fields are `schema_version`, `case_id`, `status`, `citation_review_status`, `scope`, `online_verification`, `options`, `input_inventory`, `source_closure`, `coverage`, `entries`, `citations`, `ignored_numeric_bracket_count`, `findings`, `editable_artifacts`, and `limitations`. A newly generated audit that contains citations has `citation_review_status: unreviewed` and `status: review_required` even when no syntax or consistency finding is present; this distinction prevents a clean parse from being mistaken for completed source review.

`source_closure` has this shape:

```json
{
  "algorithm": "sha256",
  "manuscript": {"relative/file.md": "64 lowercase hex digits"},
  "library": {"relative/library.bib": "64 lowercase hex digits"},
  "sources": {"relative/evidence.pdf": "64 lowercase hex digits"}
}
```

Each citation has a stable `citation_id` for the audited snapshot, `kind`, `raw_key`, `resolved_key`, exact `marker`, `location`, `key_location`, and heuristic `claim_context`. Each library entry has `key`, `entry_type`, original parsed `fields`, normalized matching fields, `location`, and `key_location`. Locations include path, relative ID, original SHA-256, start/end lines, columns, and character offsets.

`findings` contains:

- `unknown_keys`: no key/label or an ambiguous numeric mapping;
- `unused_entries`: library keys absent from scanned citations, unless `nocite{*}` is present;
- `duplicate_key_definitions`: all definitions of a repeated key;
- `exact_doi_duplicates`: candidates sharing a conservatively normalized DOI;
- `exact_normalized_title_duplicates`: candidates sharing Unicode/case/punctuation-normalized titles;
- `near_duplicate_candidates`: similar titles in same-author or same-year blocks with similarity evidence and review risk;
- `missing_essential_metadata`: missing key/title/creator/date and type-specific container fields; DOI is not declared universally mandatory;
- `citation_order`: first-appearance violations, gaps, ambiguous numeric labels, or `not_determinable` with a reason;
- `parse_issues`: unsupported, unreadable, malformed, or unclosed input details.

A candidate is not a merge authorization. `auto_merge` is always false. Same-author records can be different works, and preprint/formal pairs can require distinct citations.

### `merge-review.json`

The editable plan has `source_closure`, `decisions`, and `key_renames`. Keep the closure unchanged. A duplicate decision has this shape:

```json
{
  "candidate_id": "exact-doi-CANDIDATE_HASH",
  "decision": "pending",
  "survivor_key": null,
  "metadata_choice": "survivor_only",
  "rationale": "",
  "review_evidence": []
}
```

For an exact-DOI or exact-title merge, set `decision` to `merge`, select a `survivor_key` from that candidate, provide a factual rationale, and add at least one reviewed evidence object:

```json
{"path": "paper.pdf", "locator": "page 1, DOI block", "note": "Compared both records with the supplied version; selected the journal record as survivor."}
```

`path` must identify a file in the actual manuscript/library/source inventory, by relative ID or exact path. Do not write a quotation or page observation that was not inspected. `distinct` records a reviewed non-merge. `pending` leaves it unresolved. Near duplicates cannot be merged through this plan; use `manual_edit_outside_plan` only when separate manual, ledgered work is justified.

A rename is `{"from":"oldKey","to":"newKey","rationale":"reason"}`. Merges happen before renames. The validator rejects stale/missing hashes, unknown candidates, duplicate decisions, missing evidence, non-survivor metadata synthesis, duplicate-key ambiguity, merge cycles, removed-key renames, invalid targets, collisions, many-to-one renames, and chained/cyclic renames. It computes a before/after mapping for every original key. A mapping that would alter numeric bracket citations is rejected rather than partially applied.

An approved merge retains the survivor's raw record unchanged, removes other approved records, and remaps key-based manuscript citations. It never combines fields, upgrades a preprint, translates a title, or fills DOI/year/journal values. Records with parser-only RIS keys must receive a real reviewed `ID` manually before a merge or rename. Invalid plans produce validation errors and unchanged editable copies. A valid no-op plan remains `audit_only`. The output `merge-review.json` preserves the supplied decisions and adds `validation_status`. Findings in `audit.json` still describe the original input snapshot; re-audit every edited result.

### `citation-review.json` and `change-ledger.json`

Complete every applicable citation review from the actual source: claim placement, support status, source path, source locator, evidence quote or faithful paraphrase, requested edit, and uncertainty. The initial `unreviewed` values are not findings of support or mismatch. Add case-requested unsupported-claim reviews even when no citation currently exists. Preserve the top-level `case_id` and `source_closure` while editing; they are copied from the same audit and bind the review to the exact manuscript, library, and source snapshot. After edits that change the closure or citation IDs, generate a fresh review and repeat source review instead of reusing stale records. The CLI does not ingest a completed review or change its generated `citation_review_status`; final `result.json` status must be based on the actual manual review and all case-contract checks, not on relabeling this generated field.

The ledger records plan validation and applied changes; append manually performed edits with before/after text or keys, exact locations, evidence, and validation status. Preserve unresolved decisions and uncertainties. The ledger does not replace the actual case's `result.json` or any original `output_contract` field.

## Exit codes

| Code | Meaning |
|---:|---|
| `0` | Audit completed. Warnings, unused entries, and pending duplicate/metadata review may still be present; inspect status and findings. |
| `1` | Audit completed with blocking consistency findings such as unknown/ambiguous citations, duplicate key definitions, or determinable numbering problems. |
| `2` | Usage/input/parse coverage failure or invalid plan. Editable copies remain unmodified when plan validation fails. |
| `3` | File/output operation failure reported by the CLI. |

A zero exit is not scientific or online verification. A nonzero audit can still produce useful partial artifacts; read `status`, `coverage`, and `parse_issues`.

## Synthetic example (not a formal case or answer)

Create these three synthetic UTF-8 inputs in separate temporary trees:

```text
# manuscript.md
The measured rate increased under the stated conditions [@smith2024].
A result first attributed to the journal version [@smithJournal].
The appendix uses [@unusedByMainText].
```

```bibtex
@article{smith2024,
  author = {Smith, A.},
  title = {A Synthetic Rate Study},
  year = {2024},
  journal = {Example Journal},
  doi = {10.0000/synthetic-example}
}
@article{smithJournal,
  author = {Smith, A.},
  title = {A Synthetic Rate Study},
  year = {2024},
  journal = {Example Journal},
  doi = {10.0000/synthetic-example}
}
@article{unusedByMainText,
  author = {Other, B.},
  title = {An Unused Synthetic Record},
  year = {2023},
  journal = {Example Journal}
}
```

The example's source tree could contain `synthetic-source.txt` stating only `Synthetic example evidence; not a real publication.`. Run the standard invocation with those paths. The illustrative audit should contain three resolved citation occurrences, exact-DOI and exact-normalized-title candidate groups for `smith2024`/`smithJournal`, and no unused entry because all three keys are cited. The duplicate decisions remain `pending`; no merge is performed. If `unusedByMainText` is removed from both manuscript and library as a requested edit, the before/after ledger must identify both edits and the final audit must be rerun. The hashes and candidate IDs depend on the actual bytes and paths; do not copy invented values into a result.

A second synthetic manuscript line, `A reported result [@absentKey].`, would add an `unknown_keys` finding and normally produce exit code 1. A line such as `The value is stored in array[1].` is not a citation; arbitrary `[1]` brackets are ignored unless numeric mode is explicitly enabled and its context rules pass.

## Limitations and validation checklist

- No online lookup, DOI resolution, authenticity judgment, or claim-support inference occurs. Do not describe local normalized fields as externally verified metadata.
- DOI normalization handles common `doi:` and DOI-URL prefixes and case; it does not prove equivalence of distinct versions. Title matching can miss translations and can falsely group different works.
- Near-duplicate detection uses `difflib.SequenceMatcher` and token overlap in same-author/year blocks. It is a recall aid, not a merge decision or exhaustive fuzzy matcher.
- Numeric citations are inherently ambiguous without an explicit style and list mapping. Only positive integer keys or positive integer `label`/`number` fields resolve them. First-appearance checks are omitted when no reliable basis exists. With multiple manuscript files, diagnostics use lexical relative file-ID order and then source offset; `cross_file_order_requires_confirmation` is set because actual include/appendix order must be checked.
- LaTeX projects using unsupported includes, non-UTF-8 encodings, generated bibliographies, custom citation commands, or complex macros need additional manual coverage. Include all component files in the explicit manuscript directory and record anything not parsed.
- Before delivery, read back every output; compare manuscript/library hashes to the intended snapshot; validate plan closure and before/after mappings; review all claims and all entries; rerun the audit after edits; and preserve every original case result field, honest status, uncertainty, and change record.
