# Invocation and schema guide

## Runtime and inputs

The only executable is `scripts/translation_guard.py`. It uses Python 3.10+ standard-library modules only; there is no installation step, network access, external MT call, or dependency on the current working directory. Use absolute paths when the caller's CWD may differ. All JSON is UTF-8; deterministic exports use sorted keys, two-space indentation, and no timestamps.

Required real inputs:

- `case.json`: an object with `case_id` (or `id`) and the original `output_contract`.
- `task.md`: the actual non-empty task/question.
- source text: genuinely extracted UTF-8 text, not a PDF passed as text. Blank lines declare paragraph boundaries. U+000C form feeds declare physical text-page transitions and must remain in the text.
- glossary JSON: supplied by the user or built by the Agent from the actual material.

The CLI does not translate. After `segment`, the Agent edits target/review/context/result fields in the package, then invokes `validate` and `export`.

## Exact platform-style invocation

The evaluator's installed Skill path is `/skills/weekly-skill`; for a visible working copy, replace that prefix with its actual absolute path. Create `/app/work/glossary.json` before the first command. This example uses an initially empty Agent-maintained glossary:

```json
{
  "target_language": "zh-CN",
  "entries": []
}
```

Segment once and create early partial outputs:

```sh
python /skills/weekly-skill/scripts/translation_guard.py segment \
  --source /app/work/source.txt \
  --package /app/work/translation_package.json \
  --glossary /app/work/glossary.json \
  --output /app/output/result.json \
  --markdown /app/output/bilingual.md \
  --case /input/case.json \
  --task /input/task.md \
  --target-language zh-CN \
  --scope all
```

`--scope` is required. Use `all` or comma-separated, 1-based **global source-order** numbers and inclusive ranges such as `1-20,24,30-35`. Duplicate requests, reversed ranges, and out-of-range orders are errors. IDs remain `seg-000001`, `seg-000002`, … even when a scope starts later. Do not re-run `segment` over an edited package; it refuses to overwrite its package or early outputs.

After the Agent translates and reviews a batch, validate:

```sh
python /skills/weekly-skill/scripts/translation_guard.py validate \
  --source /app/work/source.txt \
  --package /app/work/translation_package.json \
  --glossary /app/work/glossary.json \
  --output /app/work/validation.json
```

For `validate`, `--output` is the validation-report path. Warnings and an honestly incomplete translation still return zero when no error exists. Read the report rather than treating exit zero as proof of complete or semantically correct translation.

Export after validation, and after each incremental batch to keep a usable partial result:

```sh
python /skills/weekly-skill/scripts/translation_guard.py export \
  --source /app/work/source.txt \
  --package /app/work/translation_package.json \
  --glossary /app/work/glossary.json \
  --output /app/output/result.json \
  --markdown /app/output/bilingual.md
```

`export` revalidates and refuses an invalid package. On success it updates deterministic aligned JSON and readable fenced-block bilingual Markdown. An incomplete but valid package exports with top-level `status: "partial"`. All path arguments are resolved explicitly; the three input paths, package, and output paths must be distinct.

## Glossary schema

```json
{
  "target_language": "zh-CN",
  "entries": [
    {
      "source_term": "catalyst",
      "preferred_target": "催化剂",
      "accepted_targets": ["催化材料"],
      "note": "Use the preferred target unless the source context explicitly requires the accepted alternative."
    }
  ]
}
```

`source_term` and `preferred_target` are non-empty strings; `accepted_targets` is an array of non-empty strings and may be empty. `note` is optional. Duplicate source terms (case-insensitive) are rejected. If `target_language` is present, it must equal the package target language.

Matching is literal and case-insensitive, with ASCII alphanumeric boundaries. When a source term occurs in a segment with a draft/final target:

- preferred target present: no glossary finding;
- preferred absent but accepted target present: `glossary_drift` warning, requiring an intentional-drift check;
- neither present: `glossary_conflict` error.

The validator never replaces text, infers a new equivalent translation, or treats an accepted warning as semantic proof. Updating the glossary file is allowed between batches; the current glossary hash is recorded at validation/export. Do not re-segment merely to update terms.

## Translation package schema

Top-level fields created by `segment`:

| Field | Meaning |
|---|---|
| `schema_version` | `1.0`. |
| `case_id`, `case_path`, `task` | Actual input identity and task path/SHA-256. |
| `target_language` | Explicit requested target language/locale. |
| `scope` | Original scope string and selected global source orders. |
| `source` | Absolute path, UTF-8 declaration, whole-source SHA-256, boundary rule, counts, and explicit no-normalization record. |
| `glossary` | Absolute path and initial hash; validation also reports the current hash. |
| `output_contract` | Verbatim copy of the case's original contract. |
| `result_fields` | Editable result-field skeleton derived from the contract; populate all task-specific fields here. |
| `carried_context` | Agent-maintained `running_summary`, `term_decisions`, `anaphora_decisions`, and `last_translated_segment_id`. |
| `unresolved_items` | Global unresolved strings; clear only when actually resolved. |
| `change_records` | Deterministic Agent-authored edit records; do not invent timestamps or metrics. |
| `segments` | Exactly one record per requested source segment, in stable source order. |

Every segment contains:

```text
segment_id                  stable global ID, seg-NNNNNN
source_order                1-based global source order
source_text                 exact raw[source_span.start:source_span.end]
source_span                 start/end, Unicode code-point offsets, end-exclusive
source_sha256               SHA-256 of source_text encoded as UTF-8
locator                     section, heading ID, physical page start/end, form-feed count, page basis
context                     previous/next requested segment IDs
target_text                 Agent-written target string; empty while untranslated
translation_rationale       Agent-written term/structure/relation rationale
status                      translated | partial | untranslated | uncertain
unresolved_items            non-empty strings for partial/untranslated/uncertain; [] for translated
review.negation             {status, note}
review.scope                {status, note}
review.conditions           {status, note}
review.modality             {status, note}
review.anaphora             {status, note}
review.causal_concessive    {status, note}
reviewer                    optional reviewer identity string, never fabricated
change_records              segment-specific edit records
```

Review status is `pending`, `checked`, `not_applicable`, or `uncertain`. `pending` is allowed only for an untouched untranslated segment. A translated segment needs non-empty target/rationale, no unresolved items, and no pending or uncertain relation review. A partial/uncertain segment must retain its draft and explain what remains. An untranslated segment must have an empty target and a non-empty unresolved list; use `partial` or `uncertain` rather than hiding a draft under `untranslated`.

Do not edit `segment_id`, `source_order`, `source_text`, `source_span`, `source_sha256`, or `locator`. Validation re-segments the explicit source and compares these protected fields. It detects missing, duplicate, unexpected, and reordered segments, source edits/hash changes, and paths that differ from those stored in the package.

### Original output-contract retention

`result_fields` is initialized from these contract forms:

1. JSON-Schema-like object with `properties`/`type: object`: all declared property names are created recursively; strings/arrays/objects get empty placeholders, and unknown numeric/boolean values get `null` rather than fabricated values.
2. Object with a `fields` mapping: each named field is created from its schema/default; a `fields` array of names creates each field with `null`.
3. Object with `required_fields` and optional `optional_fields` arrays: every named field is created with `null`.
4. Array of field names: every name is created with `null`.
5. Plain field-to-initial-value object: all keys and values are copied as editable initial values.

The original object is also retained verbatim as result field `output_contract`. Canonical export fields overwrite same-named placeholders with actual data. Existing unknown fields in an earlier valid result are retained, but the package's `result_fields` is the authoritative place to populate task-specific fields. The exporter cannot infer the meaning of an unfamiliar custom field; the Agent must fill it from the actual task.

Validation applies the retention rule recursively to object properties initialized under JSON-Schema-like contracts and `fields` mappings. Removing a nested custom answer, paragraph, or terminology property produces `missing_output_contract_field` with a dotted path such as `answer.terminology.entries`; replacing a declared custom object with a scalar likewise leaves its declared children missing. The initial `segment` result already contains these nested placeholders and remains an honest exportable `partial`. Top-level canonical result fields need not be duplicated in `result_fields`, because `export` supplies them. Plain field-to-initial-value mappings are not reinterpreted as nested schemas, and schema defaults retain their existing initialization behavior.

This guard checks field presence, not whether a custom value is nonempty, well-typed, scientifically correct, or synchronized in meaning with a segment. The Agent must populate task-specific values and read them back alongside the exporter-generated per-segment `evidence` and current `glossary` snapshot. An invalid `export` does not overwrite the last saved result or Markdown.

## QA rules and their limits

For each non-empty draft/final target, validation compares multisets of:

- numeric surface tokens, including decimals, signs, scientific notation, and percent signs;
- units attached to numeric tokens (common SI/scientific symbols and compounds);
- numeric bracket citations and common author-year citation surfaces;
- DOI surfaces, with trailing sentence `.,;` excluded;
- TeX inline/display math (`$...$`, `$$...$$`, `\(...\)`, `\[...\]`);
- figure/table/equation identifier kinds and IDs.

A mismatch is a conservative error to inspect, not proof that the translation is wrong. Different but legitimate locale formatting can therefore require an explicit package review and, if the surface check cannot support it, retention of the original scientific token. The checker does not normalize number words, convert units, verify calculations, or claim mathematical/semantic equivalence.

English and Chinese figure/table/equation labels are mapped by kind, so `Figure 1` → `图 1` is valid and does **not** require the English word `Figure`. An unrecognized target-language label attached to the same ID is accepted only with `identifier_label_unverified` warning for human label review. A recognized change such as `Figure 1` → `Table 1`, a missing ID, or an added ID is an error.

Validation also enforces status/rationale/unresolved/review consistency, literal glossary use, and top-level plus recursively declared output-contract field presence. Human readback remains mandatory for negation, scope, conditions, modality, anaphora, and causal/concessive relations. No surface or field-presence check establishes translation adequacy.

## Exported result and Markdown

The aligned result contains all original `result_fields` plus canonical fields:

- `case_id`, `status` (`success` or `partial`), `target_language`, and `scope`;
- `segments`, containing the complete aligned source/target/rationale/status/review records;
- `sources`, `evidence` (order/span/hash/section/page per segment), `uncertainty`, `unresolved_items`, and `change_records`;
- current `glossary`, full `qa` report, and verbatim `output_contract`.

`bilingual.md` repeats each source and editable target in fenced blocks, with status, rationale, unresolved items, relation-review table, glossary, exact locator/hash, and QA summary. Untranslated targets display an explicit placeholder only in Markdown; `target_text` in JSON remains empty. JSON is authoritative for exact source spans. Both files are deterministic for unchanged inputs and arguments.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Command succeeded. For `validate`, no errors; warnings or partial translation may remain. For `export`, a valid complete or honestly partial result was written. |
| `1` | Validation errors. `validate` writes its report; `export` prints the report to stderr and does not export a new result. |
| `2` | CLI usage, missing/invalid UTF-8 or JSON, malformed glossary/case/scope, unsafe path collision, overwrite refusal during `segment`, or I/O error. |
| `3` | Unexpected internal error; no successful result is claimed. |

## Limitations and failure handling

- Input must already be extracted UTF-8 text. PDF parsing/OCR/rendering is external to this three-file Skill. Missing text layers, unreadable scans, image-only formulas/tables, and failed reference extraction must be identified as unresolved items with exact segment/page locations.
- Blank lines are the only paragraph boundary. A form feed alone does not join, split, dehyphenate, or repair a paragraph. Consecutive nonblank lines stay in one segment. This deliberately avoids silent cross-column or reading-order repair but means poorly extracted text may need a new, explicitly corrected extraction and a new package.
- Physical page numbers are 1-based counts around actual U+000C characters, not PDF labels or printed page numbers. A segment crossing a form feed records both physical pages and its form-feed count.
- Section detection is conservative: isolated common scientific headings, Markdown headings, and short numbered headings. Other sections remain `null`/unidentified rather than being invented.
- Protected source spans use Python Unicode code-point offsets, not UTF-8 byte offsets. Hashes cover the exact segment text, including internal newlines/form feeds; blank separator lines and page-break-only blocks without text are outside segments but remain covered by the whole-source hash and global page count, and do not consume segment IDs.
- Token inventories are necessarily incomplete for unusual units, citation styles, plain-text equations, or identifiers. False positives and false negatives are possible. Surface preservation does not prove correct meaning.
- Glossary matching cannot recognize unlisted paraphrases or decide whether accepted drift is scientifically justified. The Agent must resolve these explicitly and honestly.
- No automatic translation, external MT, OCR, semantic-equivalence decision, benchmark-score generation, or quality-gain claim is provided.

## Synthetic example (not an official case or answer)

This toy example demonstrates fields only. Suppose the real extracted synthetic source block is:

```text
Figure 1 shows 5 mg of catalyst [1]. The formula $E=mc^2$ appears in Equation (1).
```

An Agent-built glossary may map `catalyst` to preferred `催化剂` and accepted `催化材料`. After segmentation, the Agent—not the CLI—could supply this synthetic target:

```text
图 1 展示了 5 mg 催化剂 [1]。公式 $E=mc^2$ 见公式 (1)。
```

The segment rationale could state that `catalyst` follows the preferred glossary target, `Figure`/`Equation` labels are translated while IDs are retained, and the unit/citation/math surfaces are unchanged. It would use `status: "translated"`, `unresolved_items: []`, and a checked/not-applicable object for each of the six relation fields. If the Agent could not translate the block, it would instead leave `target_text: ""`, use `status: "untranslated"`, and explain the handoff in `unresolved_items`; it would not fill the target with an invented or service-generated translation.
