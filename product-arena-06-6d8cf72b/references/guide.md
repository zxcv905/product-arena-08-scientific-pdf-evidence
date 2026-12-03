# CLI and package guide

## Scope and dependencies

`scripts/section_notes.py` drafts, validates, searches, and exports notes against an **existing UTF-8 source text**. It intentionally does not parse PDFs, run OCR, download files, or provide generic multi-format extraction. Python 3.10+ and the standard library are sufficient; there is no installation, configuration directory, network access, credential, or write to the Skill package.

`validate`, `export`, `search`, and `sync-result` require three distinct explicit paths: `--source-text`, `--notes-package`, and `--output`. `draft` instead requires distinct `--source-text`, `--case-json`, `--task-md`, `--output` (new notes JSON), and `--result-output` (new original-contract result JSON). Relative paths resolve from the caller's current directory, not from the JSON package or script. Commands create output parents if needed and write only their declared outputs. Draft outputs must not already exist; no human-edited draft is overwritten. `sync-result` replaces only its declared result output after error-free validation; validation errors leave an existing result untouched.

## Exact invocation

Installed challenge runtime:

```sh
python /skills/weekly-skill/scripts/section_notes.py draft \
  --source-text /app/work/paper.txt \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --output /app/output/notes.json \
  --result-output /app/output/result.json \
  --title "Verified actual paper title" \
  --extraction-status partial \
  --extraction-warning "Two-column reading order requires review." \
  --heading 'introduction=1 Introduction' \
  --heading 'methods=2 Methods' \
  --heading 'results@2=3 Results'

python /skills/weekly-skill/scripts/section_notes.py validate \
  --source-text /app/work/paper.txt \
  --notes-package /app/output/notes.json \
  --output /app/output/validation.json

python /skills/weekly-skill/scripts/section_notes.py sync-result \
  --source-text /app/work/paper.txt \
  --notes-package /app/output/notes.json \
  --output /app/output/result.json

python /skills/weekly-skill/scripts/section_notes.py export \
  --source-text /app/work/paper.txt \
  --notes-package /app/output/notes.json \
  --output /app/output/notes.md

python /skills/weekly-skill/scripts/section_notes.py search \
  --source-text /app/work/paper.txt \
  --notes-package /app/output/notes.json \
  --output /app/output/search.json \
  --query "exact literal text" \
  --field key_result \
  --section results \
  --term accuracy
```

For a working copy, replace `/skills/weekly-skill/scripts/section_notes.py` with the actual absolute path to `section-evidence-notes/scripts/section_notes.py`; do not rely on the current directory.

Commands:

- `draft`: read the actual case JSON and task Markdown plus source text; resolve explicit real headings; write a new partial notes package and matching `result.json`, then read both back and validate the notes. Every non-empty blank-line-delimited passage becomes a verbatim, exactly located candidate note, split only at real form-feed boundaries when necessary. Field labels are reviewable heading/cue heuristics. Result answers remain null/empty and status remains `partial`; missing core candidates remain errors rather than invented absence claims.
- `validate`: write `validation.json` containing provenance, a source matrix, section/paragraph/field coverage matrices, errors, and warnings.
- `sync-result`: run the same validation against the actual source and edited notes. If there are no errors, write exactly `result_fields` as the original-contract result JSON and read it back; this intentionally replaces a stale result. If validation fails, exit `1` without creating or modifying the result output, and use `validate` for detailed errors. Warnings and an honest `partial` result status do not block synchronization.
- `export`: run the same validation and write readable Markdown. If validation fails, the file is explicitly labeled as a draft and contains the errors; exit status is nonzero.
- `search`: run validation and write full matching note objects as JSON in source section/note order. If validation fails, `results` is empty unless `--allow-invalid` is explicitly supplied; errors and `draft_only` state are retained either way.

Draft options:

- `--heading SECTION_ID[@N]=EXACT_HEADING`: required and repeatable in source order. `N` is the 1-based exact occurrence in the whole source; the default is `1`. This supports contents/body repetitions without fuzzy heading matching. Unknown, duplicate, nonordered, or ambiguous locations fail before output is written.
- `--source-id TEXT` and `--title TEXT`: stable source metadata. The default source ID derives from `case_id`; an omitted title is explicitly `Paper title not yet verified` (a verified `paper_title` in the case is used when present).
- `--extraction-status partial|complete`: defaults to `partial`. Choose `complete` only after inspecting extraction coverage and reading order. `failed` is not a draftable readable-source state.
- `--extraction-warning TEXT`: repeatable honest extraction boundary, copied into `source.extraction_warnings`.

The case must have a nonempty string `case_id`. Supported `output_contract` shapes are a list of field names/objects, a map under `fields`, a direct field map, or a JSON-schema-style `properties` object. Every declared field is initialized in `result_fields`; `case_id` is always present, status is `partial`, sources identify the source ID/hash, and no requested answer is fabricated. `task_text` and SHA-256 values of the actual case/task bytes are retained in `notes.json.task`. Nonempty text before the first declared heading produces explicit draft and validation warnings. All supplied outline sections are initially requested and partial so omissions cannot silently disappear.

Search options:

- `--query TEXT`: Unicode case-insensitive query; the default empty string matches every note.
- `--query-mode literal|all_terms`: `literal` is the backward-compatible contiguous substring mode. `all_terms` splits on whitespace and requires every term somewhere across the same note; it is not semantic ranking and does not split unspaced Chinese text.
- `--allow-invalid`: opt in to searching an invalid partial package. Output has `results_validated: false`, `draft_only: true`, and all errors; search still exits `1`.
- `--field FIELD`: repeatable; allowed values are `research_question`, `data_sample`, `methods_conditions`, `key_result`, `conclusion`, `limitation`, `unresolved_not_reported`, `context`, and `other`.
- `--section SECTION_ID`: repeatable source outline ID.
- `--term TERM`: repeatable exact case/whitespace-normalized canonical term or alias.

Repeated fields are ORed, repeated sections are ORed, and repeated terms are ANDed. Different filter kinds and the query are ANDed. Unknown terms match nothing. There is no relevance score or nondeterministic ranking. Zero matches retains the command's validation-dependent exit status. Search JSON records `query_mode`, normalized `query_terms`, `results_validated`, and `draft_only`; `matched_on` lists literal-match fields or, in `all_terms` mode, fields containing at least one matched term.

## JSON package schema

The package is editable UTF-8 JSON. Duplicate JSON object keys are rejected. All fields below are required unless described as nullable; arbitrary original values live inside `result_fields` and are not discarded.

### Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | Exactly `"1.0"`. |
| `case_id` | string | Actual case identifier. |
| `source` | object | Source identity, extraction state, and ordered real outline. |
| `task` | object | Requested section IDs, required note fields, and original output-contract key list. |
| `result_fields` | object | Lossless actual result object. Every `task.output_contract_fields` key must be present. |
| `sections` | array | One entry per source outline entry, in exactly the same order. |
| `terms` | array | Conservative canonical term/alias entries linked to note IDs. |
| `contradictions` | array | Explicit conflicts or explained tensions between note IDs. |
| `not_reported` | array | Scoped field-level absence/gap statements. |
| `warnings` | string array | Additional honest package-level boundaries. |
| `change_records` | object array | Each item has a nonempty `change` description; extra provenance keys are retained. |

### `source`

```json
{
  "source_id": "stable-source-id",
  "title": "Actual paper title",
  "text_sha256": "64 lowercase hex characters",
  "extraction_status": "complete | partial | failed",
  "extraction_warnings": ["honest extraction issue"],
  "outline": [
    {"section_id": "introduction", "heading": "1 Introduction", "occurrence": 1}
  ]
}
```

`text_sha256` is SHA-256 of the **exact source file bytes**, before decoding. `outline.heading` is an exact literal source substring. `occurrence` is its 1-based occurrence in the whole source, which handles a table of contents or repeated heading. Headings must proceed in source order and their locations must be distinct. Offsets in reports are zero-based Python Unicode string offsets; section end is exclusive. The outline is the agent's attestation after reading the whole paper, not an automatically inferred outline.

`partial` extraction produces a warning; `failed` extraction is invalid for final coverage. Lack of form feeds produces a warning and forbids page locators.

### `task` and result preservation

```json
{
  "requested_sections": ["introduction", "results"],
  "required_fields": [
    "research_question", "data_sample", "methods_conditions", "key_result",
    "conclusion", "limitation", "unresolved_not_reported"
  ],
  "output_contract_fields": [
    "case_id", "status", "result", "sources", "uncertainty", "change_records"
  ]
}
```

All seven core fields must be declared. `context` and `other` may additionally be declared/used. A core field is covered by at least one note of that field **or** a scoped top-level `not_reported` entry. Thus a fixed field checklist never changes the section skeleton.

`result_fields` may contain any JSON values required by the actual case. Missing contract keys are errors; retained undeclared keys produce warnings. `case_id` is mandatory even when the contract omitted it and must equal the package `case_id`. If `sources` is declared, it must be nonempty so partial results still identify their material. After validation has no errors, use `sync-result` to write this object to the actual final `result.json` and verify the readback; do not assume the validation report is the case answer. A top-level result status of `success`/`complete`/`completed` is invalid unless extraction is `complete` and every requested section is `covered`; explicit gaps may still remain visible as warnings when they are genuine reading outcomes.

### `sections`

```json
{
  "section_id": "results",
  "status": "covered | partial | not_requested",
  "summary": "Section-specific reviewer summary",
  "connection_from_previous": "How this section continues the prior argument",
  "coverage_note": "Required reason for partial/not_requested; otherwise may be empty",
  "notes": []
}
```

A covered/partial section needs a summary. Except for the first source section, a covered/partial section needs an argument-flow connection. Requested sections cannot be `not_requested`; a covered requested section needs at least one note. A partial section produces a warning and requires `coverage_note`. This enforces source order without imposing generic sections.

### Notes

```json
{
  "id": "globally-unique-note-id",
  "field": "key_result",
  "claim_key": "fine-grained-population-metric-condition-assertion",
  "author_claim": "Faithful source assertion, including exact result spans",
  "reviewer_synthesis": "Clearly separate reviewer interpretation or caution; may be empty",
  "numbers": ["87.5 %"],
  "conditions": ["under noise"],
  "limitations": [],
  "not_reported": [],
  "evidence": {}
}
```

At least one of `author_claim` and `reviewer_synthesis` must be nonempty. Across the package, both voices must occur at least once. `numbers`, `conditions`, and `limitations` are arrays of **exact evidence-quote substrings**, not newly normalized values. Numeric and condition spans must also occur verbatim in the author claim or reviewer synthesis. Limitation notes need `limitations`; unresolved/not-reported notes need `not_reported` detail.

The `draft` command sets `author_claim` to the exact passage, extracts all recognized number/unit spans, and creates cue-to-sentence-end candidate condition spans for method/result notes. Only the first note receives an explicit draft-review statement in `reviewer_synthesis`; this is process metadata, not scientific interpretation. Field classification and condition spans must be reviewed, split, or corrected by the agent. Drafting does not infer term aliases, contradiction resolution, final section summaries, or task answers.

For `data_sample`, `methods_conditions`, and `key_result`, every number token in the chosen quote must be retained in `numbers`. Any number used in either claim must occur in the quote and be recorded. Adjacent common units such as `%`, `C`, `Hz`, `eV`, `ms`, and `participants` are checked when a numeric span is present. Condition-cue checks (`under`, `when`, `using`, `with`, `without`, `if`, `provided that`, `at`) apply to key-result and methods-condition notes. Choose a focused quote so unrelated numbers do not become artificial requirements.

`claim_key` identifies one fine-grained assertion, not a broad topic. Reusing it for a different assertion is an error unless the pair is registered in `contradictions`. Exact repeated content and quote under one claim key is `DUPLICATE_NOTE`; repeated content with different evidence is a warning. The CLI never merges concepts automatically.

### Evidence and real locators

```json
{
  "quote": "Exact contiguous source substring",
  "section_id": "results",
  "section_heading": "3 Results",
  "paragraph": 2,
  "quote_occurrence": 1,
  "page": 3,
  "form_feed_index": 2,
  "figure_table": "Table 1",
  "quote_sha256": "64 lowercase hex characters"
}
```

Rules:

1. `section_id` and `section_heading` must be those of the containing section. The quote must occur literally inside that section body, after its heading and before the next outline heading.
2. `quote_occurrence` is the 1-based occurrence of the quote within that section body. Leading/trailing quote whitespace is rejected; interior newlines and spacing remain exact. A quote cannot cross a form-feed page or a blank-line paragraph boundary.
3. `paragraph` is 1-based among nonempty blocks after the section heading, split at blank lines. Captions and other nonempty blocks count. It is section-relative, not an invented PDF paragraph number.
4. If the source has any form feeds (`U+000C`), `page` is the 1-based form-feed-delimited **text page**, and `form_feed_index` is that page minus one. They must match the quote's actual location. These are not printed journal/PDF labels. If no form feeds exist, both must be JSON `null`; no other page inference is accepted.
5. `figure_table` is nullable. When nonnull, the exact label (for example `Table 1` or `Figure 2`) must occur in the quoted paragraph. If that paragraph contains such a label, omitting the locator is an error even when the quote itself is a shorter substring.
6. `quote_sha256` is SHA-256 of `quote.encode("utf-8")`. It is not a hash of a normalized or paraphrased quote.

Example hash calculation, which does not alter the source:

```sh
python -c "import hashlib,pathlib; p=pathlib.Path('/app/work/paper.txt'); print('source', hashlib.sha256(p.read_bytes()).hexdigest()); q='Exact quote'; print('quote', hashlib.sha256(q.encode('utf-8')).hexdigest())"
```

### Terms, gaps, and contradictions

Term entries are:

```json
{"canonical": "accuracy", "aliases": ["classification accuracy"], "note_ids": ["result-1"]}
```

Only case/whitespace-normalized exact aliases are deduplicated. Duplicate aliases within a term, alias ownership collisions across terms, duplicate canonical terms, and unknown note links are errors. Similar meanings are **not** automatically merged.

A scoped gap is:

```json
{"field": "data_sample", "statement": "Sample selection was not reported.", "scope": "methods section"}
```

Each gap produces a `NOT_REPORTED` warning. A quote near a silence does not prove absence; human review remains necessary.

A contradiction record is:

```json
{
  "note_ids": ["result-1", "result-2"],
  "status": "unresolved | explained | source_conflict",
  "explanation": "What conflicts, where, and what remains open"
}
```

`unresolved` and `source_conflict` remain visible warnings. Registration permits differing assertions to coexist for review; it does not declare them both correct.

## Validation output and coverage closure

`validate` writes deterministic, sorted-key JSON with no timestamps:

- `status`: `valid`, `valid_with_warnings`, or `invalid`; `valid` is true only when there are no errors.
- `source`: declared/actual source hashes, package hash, byte count, form-feed count, and extraction state.
- `source_matrix`: actual heading/body/section offsets and heading occurrences.
- `coverage_matrix`: every outline section in source order, requested/status/note counts, fields, coverage note, source offsets, `source_paragraphs`, `paragraphs_with_evidence`, and `paragraphs_without_evidence`. Paragraph accounting locates review gaps; it does not assert that every paragraph is a key finding.
- `field_coverage`: every declared/core field's note IDs or explicit not-reported statements.
- `errors` and `warnings`: stable `{code, path, message}` objects.

Important errors include wrong source/quote hashes, absent or fuzzy quotes, wrong page/form-feed/paragraph/section/figure-table locators, missing/reordered sections, missing requested coverage, missing core fields, dropped numeric/condition/limitation spans, duplicate IDs/notes, unregistered claim-key conflicts, alias collisions, missing result `case_id`, empty declared sources, false success over partial extraction/requested sections, and lost original result fields. A covered section whose real heading contains `limitation`/`limitations`/`局限` must contain a limitation note. A nonempty source prefix before the first heading produces `UNOUTLINED_PREFIX`. Warnings do not make evidence invalid, but they must remain in final outputs.

## Exit codes

| Code | Meaning |
|---:|---|
| `0` | Command wrote its requested output(s) and validation had no errors. Warnings, a partial result status, and zero search matches can still return 0; this is not a scientific-completeness proof. |
| `1` | Validation completed, but evidence/schema/coverage errors exist. Draft still writes honest partial notes/result files. Exported Markdown is a draft; search results are empty unless `--allow-invalid` was explicit, and that opt-in does not change exit `1`. `sync-result` does not create or modify its result output on validation errors. |
| `2` | CLI usage, unreadable/non-UTF-8 input, malformed/duplicate-key/non-object JSON, invalid case/heading/contract, path collision, existing draft output, or output I/O failure. Output is not guaranteed. |
| `3` | Unexpected internal program failure; inspect stderr and preserve partial files for human takeover. |

## Runnable synthetic example (not an official case or answer)

This example uses two invented sections and explicit gaps to demonstrate the interface. It is not a scientific claim, benchmark result, formal test output, or prepared answer.

Create the exact source bytes (the `\f` is a real form feed) and directories:

```sh
python - <<'PY'
from pathlib import Path
source = (
    "1 Introduction\n\n"
    "Does sensor A retain charge under the test conditions?\n"
    "\f2 Results\n\n"
    "Charge retention was 91.2 % at 20 C.\n\n"
    "The device retained charge in this test.\n"
)
Path("/app/work/synthetic").mkdir(parents=True, exist_ok=True)
Path("/app/output/synthetic").mkdir(parents=True, exist_ok=True)
Path("/app/work/synthetic/source.txt").write_bytes(source.encode("utf-8"))
PY
```

Save the following as `/app/work/synthetic/notes.json`:

```json
{
  "schema_version": "1.0",
  "case_id": "synthetic-guide",
  "source": {
    "source_id": "synthetic-guide-source",
    "title": "Synthetic charge-retention note",
    "text_sha256": "12feef0ff5d8f439135d9a42e6e2af291eba830a37513c463ee94173584c1c4c",
    "extraction_status": "complete",
    "extraction_warnings": [],
    "outline": [
      {"section_id": "introduction", "heading": "1 Introduction", "occurrence": 1},
      {"section_id": "results", "heading": "2 Results", "occurrence": 1}
    ]
  },
  "task": {
    "requested_sections": ["introduction", "results"],
    "required_fields": [
      "research_question",
      "data_sample",
      "methods_conditions",
      "key_result",
      "conclusion",
      "limitation",
      "unresolved_not_reported"
    ],
    "output_contract_fields": [
      "case_id", "status", "result", "sources", "uncertainty", "change_records"
    ]
  },
  "result_fields": {
    "case_id": "synthetic-guide",
    "status": "partial",
    "result": {"answer": "Synthetic retention was 91.2 % at 20 C; sample and methods gaps remain."},
    "sources": ["synthetic-guide-source"],
    "uncertainty": ["Sample, detailed methods, and limitations were not reported."],
    "change_records": [{"change": "Created the synthetic guide result."}]
  },
  "sections": [
    {
      "section_id": "introduction",
      "status": "covered",
      "summary": "The introduction asks a bounded charge-retention question.",
      "connection_from_previous": "",
      "coverage_note": "",
      "notes": [
        {
          "id": "intro-question",
          "field": "research_question",
          "claim_key": "synthetic-charge-retention-question",
          "author_claim": "Does sensor A retain charge under the test conditions?",
          "reviewer_synthesis": "The question is restricted to the stated test conditions.",
          "numbers": [],
          "conditions": [],
          "limitations": [],
          "not_reported": [],
          "evidence": {
            "quote": "Does sensor A retain charge under the test conditions?",
            "section_id": "introduction",
            "section_heading": "1 Introduction",
            "paragraph": 1,
            "quote_occurrence": 1,
            "page": 1,
            "form_feed_index": 0,
            "figure_table": null,
            "quote_sha256": "97d53d5a67c88879d4fd0649fcada125d7fd48f9f563c667ee00c68b625589bf"
          }
        }
      ]
    },
    {
      "section_id": "results",
      "status": "covered",
      "summary": "The results give one bounded value and a conclusion.",
      "connection_from_previous": "The value answers the introduction's question only for the reported test.",
      "coverage_note": "",
      "notes": [
        {
          "id": "result-retention",
          "field": "key_result",
          "claim_key": "synthetic-retention-at-20c",
          "author_claim": "Charge retention was 91.2 % at 20 C.",
          "reviewer_synthesis": "This single synthetic result does not establish broad performance.",
          "numbers": ["91.2 %", "20 C"],
          "conditions": ["at 20 C"],
          "limitations": [],
          "not_reported": [],
          "evidence": {
            "quote": "Charge retention was 91.2 % at 20 C.",
            "section_id": "results",
            "section_heading": "2 Results",
            "paragraph": 1,
            "quote_occurrence": 1,
            "page": 2,
            "form_feed_index": 1,
            "figure_table": null,
            "quote_sha256": "aaf506902cf59cfe72c612ce046d1afb3b11033d08afc758fd8e1e80169e668d"
          }
        },
        {
          "id": "result-conclusion",
          "field": "conclusion",
          "claim_key": "synthetic-bounded-conclusion",
          "author_claim": "The device retained charge in this test.",
          "reviewer_synthesis": "",
          "numbers": [],
          "conditions": [],
          "limitations": [],
          "not_reported": [],
          "evidence": {
            "quote": "The device retained charge in this test.",
            "section_id": "results",
            "section_heading": "2 Results",
            "paragraph": 2,
            "quote_occurrence": 1,
            "page": 2,
            "form_feed_index": 1,
            "figure_table": null,
            "quote_sha256": "d701499eb1a077151a838cce055f277b506defac7d51fbbb2e2a4dba043e7503"
          }
        }
      ]
    }
  ],
  "terms": [
    {"canonical": "charge retention", "aliases": ["charge-retention"], "note_ids": ["result-retention"]}
  ],
  "contradictions": [],
  "not_reported": [
    {"field": "data_sample", "statement": "Sample size and selection were not reported.", "scope": "entire supplied synthetic text"},
    {"field": "methods_conditions", "statement": "No methods beyond the 20 C condition were reported.", "scope": "entire supplied synthetic text"},
    {"field": "limitation", "statement": "No limitations statement was supplied.", "scope": "entire supplied synthetic text"},
    {"field": "unresolved_not_reported", "statement": "Sample, detailed methods, and limitations remain unresolved.", "scope": "entire supplied synthetic text"}
  ],
  "warnings": [],
  "change_records": [{"change": "Created synthetic notes for interface demonstration."}]
}
```

Run:

```sh
python /skills/weekly-skill/scripts/section_notes.py validate \
  --source-text /app/work/synthetic/source.txt \
  --notes-package /app/work/synthetic/notes.json \
  --output /app/output/synthetic/validation.json

python /skills/weekly-skill/scripts/section_notes.py export \
  --source-text /app/work/synthetic/source.txt \
  --notes-package /app/work/synthetic/notes.json \
  --output /app/output/synthetic/notes.md

python /skills/weekly-skill/scripts/section_notes.py search \
  --source-text /app/work/synthetic/source.txt \
  --notes-package /app/work/synthetic/notes.json \
  --output /app/output/synthetic/search.json \
  --query "91.2" --field key_result --section results --term charge-retention
```

Expected outcomes: all three commands exit `0`; validation is `valid_with_warnings` with two source sections, three notes, zero errors, and four `NOT_REPORTED` warnings; search has `count: 1` and returns `result-retention`. The warnings are intentional and must not be deleted to make the example look complete.

## Limitations and human review

- Source-text completeness, correct heading occurrence, reading order, OCR quality, and scientific fidelity cannot be proven by this CLI. It verifies only against the supplied text and declared outline/contract.
- No printed page number is inferred. If extraction loses form feeds, use paragraph/section evidence with null page fields and retain an extraction warning; do not copy guessed PDF pages.
- Exact quote matching is intentionally sensitive to whitespace, Unicode, hyphenation, and line order. Repair extraction or select another real quote; do not normalize away a mismatch silently.
- Number-unit and condition-cue checks are conservative heuristics, not a scientific completeness proof. Human reading must catch dropped qualifiers, uncommon units, formulas, table structure, and misleading claims.
- Duplicate/conflict detection depends on precise `claim_key` annotations and exact normalized aliases. It does not perform semantic entity resolution or forced conceptual merging.
- `not_reported` records an explicit scoped reading outcome, not proof that information does not exist anywhere. Review the entire available paper and captions before finalizing it.
- Drafting intentionally requires agent-supplied real headings; it does not auto-detect document structure or prove outline completeness. Passage segmentation depends on extracted blank lines/form feeds. Heading/cue field labels and candidate conditions are heuristic, verbatim inventories can be large, and a whole paragraph may contain multiple concepts requiring manual splitting. No automatic scientific summarization, term extraction, contradiction resolution, or task answering is claimed.
- Search is deterministic literal or whitespace-term filtering, not semantic retrieval. JSON is the reusable source of truth; Markdown is a readable export. The final human readback and original-case answer remain mandatory.
