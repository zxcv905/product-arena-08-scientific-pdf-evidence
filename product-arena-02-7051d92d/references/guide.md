# Guard interface and schemas (v2)

## Purpose, package, and boundaries

`semantic_guard.py` 2.0.0 is a Python 3.10+ command-line guard using only the Python standard library. It requires no installation, package manager, credentials, network access, or working-directory setup. It reads UTF-8/UTF-8-with-BOM plain text, Markdown, LaTeX, and JSON; it writes one UTF-8 JSON report. It never edits the original, revised text, ledger, glossary, case, result, or declared editable deliverables and never generates polished prose.

The three-file Skill contains only:

- `SKILL.md`
- `references/guide.md`
- `scripts/semantic_guard.py`

The Agent remains responsible for the actual edits, complete requested scope, factual/source review, target register, minimal-edit judgment, and full semantic read-back. The script provides itemized mechanical and structural findings only. In particular, `semantic_equivalence.proven` is always `false`, including when status is `ok`.

## Invocation

Official challenge runtime, without an optional glossary:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.md --revised /app/work/revised.md --ledger /app/work/change-ledger.json --case /input/case.json --result /app/output/result.json --output /app/work/semantic-guard-report.json
```

With explicitly supplied terminology/abbreviation rules:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.md --revised /app/work/revised.md --ledger /app/work/change-ledger.json --glossary /app/work/glossary.json --case /input/case.json --result /app/output/result.json --output /app/work/semantic-guard-report.json
```

For stand-alone text/ledger checking outside the official runtime, `--case` and `--result` may be omitted together. Supplying only one is a command error. `--original`, `--revised`, `--ledger`, and `--output` are always required; `--glossary` is optional.

All arguments take one explicit path. Relative inputs resolve from the caller's current directory, so absolute paths are recommended. The script can be called by absolute path from an unrelated current directory. The report parent is created if necessary. The report path must differ from every input path, including case and result, so evidence cannot be overwritten.

Before an official-mode run, copy the current working revised text and ledger to the editable files declared in `result.json`; the guard compares their bytes to detect stale delivery copies.

## Change ledger schema

The root is a JSON object. `changes` is required; `unresolved_reviews` is optional and defaults to an empty array. Additional per-record metadata is retained in the report; unrecognized root metadata is not interpreted.

```json
{
  "changes": [
    {
      "id": "change-001",
      "original": "The results was consistent with the preregistered hypothesis.",
      "revised": "The results were consistent with the preregistered hypothesis.",
      "type": "grammar",
      "reason": "Change the verb to plural 'were' to agree with the plural subject 'results'."
    }
  ],
  "unresolved_reviews": [
    {
      "id": "review-001",
      "original": "The effect was substantial in the exploratory subgroup.",
      "revised": "The effect was considerable in the exploratory subgroup.",
      "category": "semantics",
      "reason": "Confirm that the synonym preserves the author's intended effect-size strength.",
      "status": "open"
    }
  ]
}
```

Each `changes` item requires:

| Field | Requirement |
|---|---|
| `id` | Non-empty string, unique across changes and unresolved reviews. |
| `original` | Non-empty, exact, uniquely occurring substring of the original decoded text. |
| `revised` | Non-empty, exact, uniquely occurring substring of the revised decoded text. |
| `type` | One of `grammar`, `syntax`, `terminology`, `style`, `clarity`, `punctuation`, `spelling`, `word_choice`, `conciseness`, `register`, `abbreviation`, `other`. |
| `reason` | Non-empty string giving the sentence/paragraph-specific linguistic rationale. |

The original and revised spans in a change must differ. Use a complete sentence by default; use a paragraph for split/merge/reorder or a narrower unique span with enough context when needed. For pure insertion/deletion, include an unchanged anchor in both spans rather than using an empty string. List each modified sentence/paragraph; do not pad the ledger with unchanged text.

### Complete diff-coverage check

V2 adds a reconstruction check missing from v1. Change pairs must be disjoint and have the same document order in the original and revised texts. The unchanged gap before each pair, between pairs, and after the final pair must match exactly. Otherwise the guard emits `ledger_uncovered_difference` with exact locations, or `ledger_span_overlap_or_reorder` for incompatible pairs. Use one enclosing sentence/paragraph pair for overlapping edits or reordering.

`ledger.coverage.coverage_complete: true` means every character difference is enclosed by a validated before/after pair. It does **not** establish that the reason is good, the edit is minimal, the grammar is correct, or the meaning is preserved. An unchanged text with an empty change list has complete coverage. A changed text with an empty list also produces `ledger_no_changes_for_changed_text`.

Each `unresolved_reviews` item requires `id`, exact unique non-empty `original` and `revised` substrings, and a non-empty `reason`. `category` is optional; `status`, if present, must be `open`. Identical before/after spans are allowed when the unresolved question concerns unchanged wording. Every listed review forces exit `2` until resolved.

Duplicate JSON keys, missing fields, empty strings, unsupported change types, duplicate IDs, no-op changes, missing substrings, and ambiguous repeated substrings are input/schema errors (exit `1`). Coverage failures are validly parsed inputs requiring review (exit `2`).

## Optional terminology and abbreviation configuration

```json
{
  "terms": [
    {
      "concept": "foundation-model",
      "preferred": "foundation model",
      "accepted": ["foundation-model"],
      "avoid": ["base model"],
      "case_sensitive": false
    }
  ],
  "abbreviations": [
    {
      "abbreviation": "LLM",
      "expansion": "large language model",
      "first_use": "expanded_first",
      "case_sensitive": true
    }
  ]
}
```

### Terminology

`terms` may be omitted when only `abbreviations` is configured. For each term, `concept` and `preferred` are required non-empty strings. `accepted` and `avoid` are optional arrays of non-empty strings; `case_sensitive` is optional and defaults to `false`. `accepted` contains allowed alternatives, not terms automatically to remove. ASCII word boundaries are applied at ASCII-word edges; other scripts are matched literally.

The guard reports:

- `glossary_avoid_used`: an avoided surface occurs in the revision;
- `glossary_preferred_missing`: original terminology for a concept has no preferred/accepted revised surface;
- `glossary_mixed_variants`: more than one distinct preferred/accepted variant occurs in the revision;
- `glossary_internal_conflict`: guidance conflicts, such as one surface being both allowed and avoided.

Using one accepted variant consistently is allowed. Mixing preferred and accepted variants, or multiple accepted variants, requires contextual review rather than automatic replacement. `glossary.concepts` reports revised counts for every configured surface. These checks cannot establish conceptual synonymy or choose domain conventions.

### Declared abbreviation first use

Each `abbreviations` item requires an `abbreviation` and its explicitly known `expansion`. `first_use` is `expanded_first` (the default, `large language model (LLM)`) or `abbreviation_first` (`LLM (large language model)`). `case_sensitive` defaults to `true`. Whitespace inside configured terms is matched flexibly. Do not configure guessed expansions; leave unknown/conflicting forms for Agent/human review.

For declared pairs, the guard checks the actual first abbreviation occurrence, the configured definition form, repeated definitions, conflicting configurations, and an original abbreviation that disappears from the revision. Finding codes are `abbreviation_first_use_not_expanded`, `abbreviation_multiple_definitions`, `abbreviation_internal_conflict`, and `abbreviation_missing`. Results appear under `glossary.abbreviations.items`.

This is only a surface placement/count audit of declared pairs. It does not infer abbreviations, certify that an expansion is scientifically correct, or prove consistent concept use.

## Actual case/result delivery review

When `--case` and `--result` are supplied, the guard reads the actual JSON files. `case.case_id` must be a non-empty string and `case.output_contract` must exist. The result must be a JSON object.

Supported contract representations are:

1. JSON-Schema-like `properties` and/or `required` (with `type: object` for a required-only contract); every property is retained, and required names absent from `properties` are also checked.
2. A direct field-to-descriptor map, for example `{"polished_text": "string", "changes": "array"}`.
3. A `fields` object/array, or a top-level field array. Array entries can be names, one-field objects, or objects with `name`/`field` and a type descriptor.

Explicit JSON types (`string`, `object`, `array`, `boolean`, `number`, `integer`, `null`, or a list of these) are checked when present. Unrecognized/example scalar values are not treated as type declarations; malformed explicit type arrays are input errors. The delivery review emits itemized findings for:

- `result_case_id_mismatch`;
- `result_contract_field_missing` and `result_contract_type_mismatch`;
- `result_status_missing` / `result_status_unrecognized` and `result_uncertainty_missing`;
- `partial_status_without_limits` for partial/failed status without substantive limits;
- `result_complete_with_unprocessed_sections` or `result_complete_with_open_reviews`;
- `editable_outputs_missing`, `editable_output_invalid`, `editable_output_not_file`, `editable_output_role_missing`, `editable_output_role_duplicate`, `editable_output_outside_result_directory`, `editable_output_read_failed`, and `editable_output_stale`.

### Result status and limits

Use a nonempty `result.status` allowed by the actual output contract; this is distinct from the guard report's own status. If the contract provides `status.enum` or `status.const`, those values are enforced exactly and case-sensitively. Otherwise the default honest vocabulary is `complete`, `completed`, `success`, `partial`, or `failed`. Include `uncertainty` or `uncertainties` in every result (an empty array is permissible for a genuinely complete result). A partial/failed result must substantively populate at least one of `uncertainty`, `uncertainties`, `material_gaps`, `unprocessed_sections`, `limitations`, or `errors`, stating exactly what remains. `complete`, `completed`, and `success` are all treated as completion claims and cannot hide unprocessed sections or unresolved ledger reviews. The delivery report records the allowed values and whether they came from the contract or the default vocabulary.

### Editable outputs

`result.editable_outputs` is a non-empty array. Paths may be absolute or relative to the directory containing `result.json`, but must resolve inside that directory. Exactly one existing entry must have each required role:

```json
"editable_outputs": [
  {"path": "revised.md", "role": "polished_text"},
  {"path": "change-ledger.json", "role": "change_ledger"}
]
```

Additional entries may use role `other` or omit the role. Every declared file must be regular and present. Required-role files must be byte-identical to the working `--revised` and `--ledger` inputs, preventing a clean report for stale output copies. The guard never performs these copies itself.

`delivery` in the report summarizes the case ID match, required/missing fields, result status, limit fields, and editable roles. Its note is intentional: this validation is structural and does not prove task quality, factual accuracy, source completeness, semantic equivalence, target register, or minimality.

## Protected extraction and comparison

The report contains every extracted occurrence under `protected.CATEGORY.original` and `.revised`, with counts. Categories are:

| Category | Conservative surface extraction |
|---|---|
| `numeric` | Signed/unsigned decimal integers and decimals, comma-grouped forms, and exponents. Equal `Decimal` values with different surface forms produce `numeric_format_changed`, never a silent pass. |
| `unit` | Numeric expressions with common SI/scientific units, percentages, compound units, and selected spelled-out units. Unit case and surface text are significant. |
| `citation` | Common LaTeX citation commands, Pandoc `[@key]` forms, numeric brackets such as `[1–3]`, and broad author-year candidates. |
| `doi` | DOI strings beginning `10.` with a registrant/suffix, including DOI text inside URLs. |
| `figure_table` | Numbered Figure/Fig./Table references, Chinese 图/表 references, LaTeX references, Markdown image links, and `\includegraphics`. |
| `math` | `$...$`, `$$...$$`, `\(...\)`, `\[...\]`, and common LaTeX math environments. |
| `negation` | Common English and Chinese negation markers, including contractions and selected scope-bearing words. |
| `hedge` | Common English and Chinese hedges, approximators, probability markers, and suggestion/indication verbs. |
| `causal_modal` | Common causal, correlational, demonstrative, consequential, and modal expressions in English and Chinese. |

Each occurrence has this location shape:

```json
{
  "category": "numeric",
  "text": "12",
  "start": 61,
  "end": 63,
  "line": 1,
  "column": 62,
  "end_line": 1,
  "end_column": 64
}
```

`start` and `end` are zero-based Unicode-code-point offsets with an exclusive end, not UTF-8 byte offsets. Line/column positions are one-based; the end position is exclusive. Offsets refer to decoded text with original newline sequences preserved.

Exact matching uses surface text except that negation/hedge/causal-modal matching is case-insensitive and collapses internal whitespace. Missing and added markers both require review. Reordering identical markers can evade a multiset difference, and equality says nothing about scope or attachment; therefore the Agent must still read the complete prose.

## Report and exit codes

Important report fields:

- `status`: `ok`, `review_required`, or `invalid` for the guard run;
- `tool`, `version`, and `schema_version` (`2` in v2);
- `inputs`: resolved original, revised, ledger, output, glossary, case, and result paths;
- `semantic_equivalence.proven`: always `false`, with the accompanying caveat;
- `protected`: all extracted occurrences and counts by category;
- `findings`: stable `finding_id`, review code, category, message, and exact locations/metadata;
- `ledger`: validated changes/reviews, exact locations, coverage statistics, and limitations;
- `glossary`: per-concept surface counts and declared abbreviation audits, or `null`;
- `delivery`: actual case/result structural audit, or `null`;
- `summary` and `errors`: counts, coverage state, and input/schema diagnostics.

| Exit | Meaning |
|---|---|
| `0` | Inputs/schemas are valid and no implemented check has a finding. This is only a clean mechanical/structural check, not proof of semantic equivalence, grammatical correctness, minimal editing, target-register fit, factual accuracy, or official-case success. |
| `2` | Valid inputs have protected differences, incomplete ledger coverage, numeric-format changes, terminology/abbreviation issues, delivery defects, or unresolved reviews. The report is written. |
| `1` | Command usage, path, I/O, UTF-8 decoding, JSON, ledger, glossary, or case-schema validation failed. When a parsed `--output` path is usable, an `invalid` report is written; command-line parse failures and output write failures may only print stderr. |

The process prints a one-line guard status to stdout and diagnostics for invalid input to stderr. It does not convert exit `2` into success. A guard `ok` can accompany an honest `result.status: partial` when the partial result and its limits are structurally documented and no mechanical finding remains.

## Synthetic end-to-end text/ledger example

**This is a synthetic interface example, not an official case or answer.**

Original:

```text
The results was consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].
```

Revised:

```text
The results were consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].
```

Ledger:

```json
{
  "changes": [
    {
      "id": "change-001",
      "original": "The results was consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].",
      "revised": "The results were consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].",
      "type": "grammar",
      "reason": "Use plural 'were' for subject-verb agreement with 'results'; all scientific content is unchanged."
    }
  ],
  "unresolved_reviews": []
}
```

Run the stand-alone form with those actual file paths:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/synthetic-original.md --revised /app/work/synthetic-revised.md --ledger /app/work/synthetic-ledger.json --output /app/work/synthetic-report.json
```

Expected synthetic outcome: exit `0`, guard `status` = `ok`, `findings` = `[]`, `ledger.coverage.coverage_complete` = `true`, and `semantic_equivalence.proven` = `false`. If `12%` becomes `12.0%`, the outcome instead includes a numeric-formatting review and exits `2`, even though the numeric values compare equal.

## Limitations and required human/Agent review

- This is a regex/lexical/structural guard, not a natural-language understander, grammar checker, TeX compiler, or Markdown parser. It does not parse PDF/DOCX, all citation styles, every unit, spelled-out numbers, non-Arabic numerals, or arbitrary TeX macros. Malformed/unclosed math and nested constructs may be missed or overmatched.
- Protected markers can overlap, broad author-year candidates can overmatch, and domain wording can produce false positives or negatives. A marker difference does not by itself establish an error; exact marker equality does not establish identical meaning.
- Neither complete character-diff coverage nor a valid ledger proves semantic equivalence, rationale quality, or minimality. Negation scope, conditions, quantifiers, causal strength, co-reference, factual accuracy, and source/figure consistency require contextual reading.
- Numeric normalization handles decimal surface/value comparison only; it does not validate unit conversion, significant figures, uncertainty, or scientific correctness.
- Glossary and abbreviation checks are surface-based and limited to configured entries. They cannot establish conceptual equivalence, infer missing terminology, or certify expansion accuracy.
- Case/result review preserves contract structure and synchronized editable files only. It cannot judge whether the polished text satisfies the actual scientific task, target audience/register, or source-mapping requirements.
- Only the specified JSON report and its parent directories are written. A guard report is supporting evidence, not a substitute for full edited prose, sentence/paragraph-level rationales, sources, honest status, editable artifacts, or the case's required `result.json` fields.
