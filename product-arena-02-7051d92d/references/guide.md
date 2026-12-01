# Guard interface and schemas

## Purpose and package

`semantic_guard.py` is a Python 3.10+ command-line guard using only the Python standard library. It requires no installation, package manager, credentials, network access, or working-directory setup. It reads UTF-8/UTF-8-with-BOM plain text, Markdown, or LaTeX as text, validates an editable JSON ledger, optionally reviews a JSON glossary, and writes one UTF-8 JSON report. It never edits the original, revised, ledger, or glossary files and never generates polished prose. The Agent remains responsible for editing and semantic review.

The three-file Skill contains only:

- `SKILL.md`
- `references/guide.md`
- `scripts/semantic_guard.py`

## Exact invocation

Installed challenge runtime, with a glossary:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.md --revised /app/work/revised.md --ledger /app/work/change-ledger.json --glossary /app/work/glossary.json --output /app/work/semantic-guard-report.json
```

Without a glossary:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.txt --revised /app/work/revised.txt --ledger /app/work/change-ledger.json --output /app/work/semantic-guard-report.json
```

`--original`, `--revised`, `--ledger`, and `--output` are required. `--glossary` is optional. All arguments take one explicit path; input extensions are not used to select a parser. Relative paths are resolved from the caller's current directory, so absolute paths are recommended. The output parent is created if necessary. The output path must differ from every input path so the guard cannot overwrite its evidence. The guard can be invoked by absolute script path from an unrelated current directory.

## Ledger schema

The root is a JSON object. `changes` is required; `unresolved_reviews` is optional and defaults to an empty array. Additional metadata fields are retained in the report but not interpreted.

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
| `reason` | Non-empty string giving the sentence/span-specific linguistic rationale. |

The original and revised spans in a change must differ. Use a complete sentence or enough surrounding context for uniqueness. For a pure insertion or deletion, include an unchanged anchor in both spans rather than using an empty string. List each modified sentence/span; do not pad the ledger with unchanged text.

Each `unresolved_reviews` item requires `id`, exact unique non-empty `original` and `revised` substrings, and a non-empty `reason`. `category` is optional; `status`, if present, must be `open`. Every listed review forces exit `2` until the Agent resolves it and updates the ledger. A review may retain identical before/after spans when the unresolved question concerns unchanged wording.

Duplicate JSON keys, missing fields, empty strings, unsupported change types, duplicate IDs, no-op changes, missing substrings, and ambiguous repeated substrings are schema/input errors (exit `1`). Exact spans are validated, but complete coverage of every character difference is **not** proven.

## Optional glossary schema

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
  ]
}
```

`concept` and `preferred` are required non-empty strings. `accepted` and `avoid` are optional arrays of non-empty strings; `case_sensitive` is optional and defaults to `false`. `accepted` contains allowed alternatives, not terms to remove. ASCII word boundaries are applied at ASCII-word edges; other scripts are matched literally.

The guard reports review findings when an avoided form occurs in the revised text, when terminology present in the original has no preferred/accepted surface form in the revision, or when the glossary gives conflicting guidance (for example, one surface is both allowed and avoided). It does not automatically replace terms, validate conceptual synonymy, or verify first-use abbreviation expansion.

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

`start` and `end` are zero-based Unicode-code-point offsets with an exclusive end, not UTF-8 byte offsets. `line`, `column`, `end_line`, and `end_column` are one-based; the end position is exclusive. Offsets refer to the decoded text with original newline sequences preserved. Findings include the relevant original and/or revised occurrence objects.

Exact matching uses surface text except that negation/hedge/causal-modal matching is case-insensitive and collapses internal whitespace. Missing and added markers both require review. Reordering identical markers can evade a multiset difference, and equality says nothing about scope or attachment; therefore the Agent must still read the complete prose.

## Report and exit codes

Important report fields:

- `status`: `ok`, `review_required`, or `invalid`.
- `inputs`: resolved original, revised, ledger, output, and glossary paths.
- `semantic_equivalence.proven`: always `false`; read the accompanying statement.
- `protected`: all occurrences and counts by category.
- `findings`: stable `finding_id`, review code, category, message, and exact locations.
- `ledger`: validated changes/reviews with exact locations and a coverage limitation.
- `glossary`: glossary summary or `null`.
- `summary` and `errors`: counts and input/schema diagnostics.

| Exit | Meaning |
|---|---|
| `0` | Inputs and schemas are valid and there are no guard findings or open ledger reviews. This is only a clean mechanical check, not proof of semantic equivalence or grammatical correctness. |
| `2` | Inputs are valid but protected differences, numeric-format changes, glossary conflicts, undocumented non-empty changes with an empty ledger, or unresolved semantic reviews require attention. The report is written. |
| `1` | Command usage, path, I/O, UTF-8 decoding, JSON, ledger, or glossary validation failed. When a parsed `--output` path is usable, an `invalid` report is written; command-line parse failures and output write failures may only print stderr. |

The process prints a one-line status to stdout and diagnostics for invalid input to stderr. It does not convert exit `2` into success.

## Synthetic end-to-end example

**This is a synthetic interface example, not an official case or answer.** Create `/app/work/synthetic-original.md`:

```text
The results was consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].
```

Create `/app/work/synthetic-revised.md`:

```text
The results were consistent with the preregistered hypothesis and may reduce error rates by 12% (see Fig. 1) [2].
```

Create `/app/work/synthetic-ledger.json`:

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

Run:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/synthetic-original.md --revised /app/work/synthetic-revised.md --ledger /app/work/synthetic-ledger.json --output /app/work/synthetic-report.json
```

Expected synthetic outcome: exit `0`, `status` = `ok`, `findings` = `[]`, and `semantic_equivalence.proven` = `false`. If `12%` becomes `12.0%`, the outcome instead includes a numeric-formatting review and exits `2`, even though the numeric values compare equal.

## Limitations and required human review

- This is a regex/lexical guard, not a natural-language understander, grammar checker, TeX compiler, or Markdown parser. It does not parse PDF/DOCX, comments, all citation styles, every unit, spelled-out numbers, non-Arabic numerals, or arbitrary TeX macros. Malformed/unclosed math and nested constructs may be missed or overmatched.
- Protected markers can overlap (for example, a number inside a citation), broad author-year candidates can overmatch, and domain-specific wording can produce false positives or negatives. Reviews are intentionally conservative.
- Exact marker equality does not establish identical meaning; a difference does not by itself establish an error. Neither token equality nor a valid ledger proves semantic equivalence. Negation scope, conditions, quantifiers, causal strength, co-reference, figure-caption consistency, and factual accuracy require contextual reading.
- Numeric normalization handles decimal surface/value comparison only; it does not validate unit conversion, significant figures, uncertainty, or scientific correctness. Surface-equal numeric forms may still occupy different semantic roles.
- Ledger validation confirms exact unique spans and required metadata but not exhaustive diff coverage or rationale quality. Empty ledgers with changed text are flagged; partial non-empty ledgers can still be incomplete.
- Glossary review is surface-based. It cannot establish conceptual equivalence, choose between conflicting domain conventions, or certify abbreviation first use. The Agent must perform those checks and record unresolved questions.
- Only the specified JSON report and its parent directories are written. A guard report is supporting evidence, not a substitute for full edited prose, sentence-level rationales, sources, honest status, or the case's required `result.json` fields.
