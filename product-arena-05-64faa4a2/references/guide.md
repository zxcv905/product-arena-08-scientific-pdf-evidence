# Methods Evidence Rescue CLI guide

## Purpose and dependency boundary

`methods_evidence.py` inventories actual materials and produces **unverified
candidates**, an editable six-part coverage matrix, and a validation report.
`chapter_audit.py` then checks the actual chapter, its evidence map, and the
current `result.json` against the original case contract. Neither tool writes
the scientific chapter or invents case-specific result values; the agent must do
that from the actual task and sources as directed by `SKILL.md`.

- Runtime: Python 3.9 or newer; Python standard library only.
- No package installation, global installation, network access, credentials, or
  submission step is needed or performed.
- Optional PDF conversion: the external `pdftotext` program, only when already
  available. The Python CLI itself does not invoke PDF conversion and does not
  parse PDF binaries.
- Both `--materials` and `--output` are explicit and required for every
  `methods_evidence.py` command. The chapter auditor has its own explicit paths.
  Absolute paths allow invocation from any current working directory.

## Exact invocation

Installed challenge runtime:

```sh
python /skills/weekly-skill/scripts/methods_evidence.py build \
  --materials /app/work/materials \
  --output /app/output

python /skills/weekly-skill/scripts/methods_evidence.py validate \
  --materials /app/work/materials \
  --output /app/output
```

For a local working copy, replace `/skills/weekly-skill` with the absolute path
to `methods-evidence-rescue`. `--materials` must be an existing directory.
`--output` must name a different directory; it may be nested under materials, in
which case that output subtree is excluded from inventory. `build` creates the
output directory, replaces the ledger and matrix, validates them, and replaces
the report. Back up manual edits before another build. `validate` leaves the
ledger and matrix unchanged and replaces only the report.

### Real PDF staging

Read the actual case to locate inputs. A representative staging sequence is:

```sh
mkdir -p /app/work/materials /app/output
# Copy the actual supplied text-like tree here, preserving relative paths.
cp -a /actual/case/materials/. /app/work/materials/
# Repeat for each needed real PDF, choosing a collision-free relative target.
pdftotext -layout /actual/case/materials/paper.pdf \
  /app/work/materials/paper.txt
```

`/actual/case/materials` is a placeholder to replace after reading the case; it
is not an assumed input path. Do not use `-nopgbrk`. The `.txt` derivative is
inventoried like other text and its form feeds provide page positions. Record
that derivative in the case's change record. If `pdftotext` is unavailable or
fails, report the gap; never fabricate PDF contents. A PDF left in the materials
root appears in `skipped` with `unsupported_extension` until extracted.

## Materials and deliberately conservative extraction

Only regular, non-symlink files with these suffixes are decoded, using strict
UTF-8 (an optional UTF-8 BOM is accepted):

| Formats | Suffixes | Candidate support |
|---|---|---|
| JSON | `.json`, `.jsonl` | Parsed scalar leaves with recognized keys, only when key and value have same-line evidence; nested paths/array indices become scope |
| YAML | `.yaml`, `.yml` | Simple indented `key: scalar` mappings; no object deserialization, anchors, tags, block scalars, or general list parsing |
| TOML/INI-style | `.toml`, `.ini`, `.cfg`, `.conf` | Simple section and `key = scalar`/`key: scalar` lines; this is not a complete TOML or INI parser |
| Python | `.py` | AST literal assignments to simple names with recognized keys; module/class/function scope is retained |
| Shell | `.sh`, `.bash` | Recognized simple assignments and recognized command lines/long options; no shell execution or variable expansion |
| Markdown/text/reStructuredText | `.md`, `.markdown`, `.txt`, `.rst` | Explicit labelled values, simple two-column Markdown parameter rows, explicit/action-led numbered steps, and recognized commands; Markdown headings provide scope |
| Logs | `.log` | Explicit labelled or `known_key=value` tokens, commands/long options, and explicit/action-led steps |
| Delimited tables | `.csv`, `.tsv` | Key/value rows or wide rows with recognized headers; multiline rows are skipped |
| `pdftotext` output | normally `.txt` | Same conservative text rules, with form-feed page positions |

There is no broad regex for all numbers or all scientific claims. In particular,
an unlabelled prose sentence such as “the model was optimized for several epochs”
is not converted into a parameter. Arbitrary metric-looking numbers, implicit
baseline comparisons, dataset versions, units, and limitations are not inferred.
Read the complete source and add exact direct mappings when the extractor misses
something important.

Every extracted quote is a non-empty, outer-whitespace-trimmed, verbatim substring
of one physical LF-delimited source line. The internal text is not case- or
Unicode-normalized. Values are simple strings, booleans, or finite numbers;
`null`, containers, non-finite numbers, complex values, and unsupported quoted
escapes are skipped rather than guessed.

## Output schemas

All JSON is UTF-8 with two-space indentation. Unknown extra annotation fields are
tolerated unless they replace required fields, but consumers should rely only on
the schema below.

### `evidence-ledger.json`

Top-level required fields:

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | Currently `"1.0"` |
| `notice` | string | Candidate/not-fact warning |
| `inventory` | array of objects | Exact current inventory, sorted by relative path |
| `skipped` | array of objects | Unsupported, non-UTF-8, symlink, or unreadable inputs |
| `candidates` | array of objects | Editable evidence candidates |
| `review` | object | Recomputed `duplicates`, `conflicts`, and `possible_conflicts` arrays |

Each inventory object contains:

```text
path: relative POSIX string
format: string from the supported-format table
size_bytes: non-negative integer
sha256: 64 lowercase hex characters for the original raw file bytes
line_count: non-negative integer
page_count: positive integer when form feeds occur, otherwise null
```

Each candidate contains:

| Field | Type and constraint |
|---|---|
| `id` | Unique non-empty string; build emits `c000001`, ... |
| `kind` | `parameter`, `step`, `environment`, `data`, `evaluation`, or `limitation` |
| `name` | Canonical lowercase snake_case name; `step` and `command` are used for procedure candidates |
| `value` | String, finite number, or boolean; never null or a container |
| `scope` | String; empty means unstated, not global. Structured roots/sections, nested keys, code scopes, commands, headings, and CSV rows may supply scope |
| `unit` | `null` or a non-empty string; extraction currently leaves it `null` rather than infer units |
| `status` | `unverified`, `needs_review`, `reviewed`, or `rejected` |
| `review_notes` | Editable string; empty by default |
| `evidence` | Source object described below |

`reviewed` records source-context review only. It does not certify scientific
truth. Rejected candidates remain auditable but do not support coverage.

Evidence fields:

| Field | Type and constraint |
|---|---|
| `source_path` | Normalized relative POSIX path beneath `--materials`; absolute paths, backslashes, `.`/`..`, and escaping symlinks are rejected |
| `line_start`, `line_end` | Positive 1-based integers, inclusive |
| `page_start`, `page_end` | Positive 1-based form-feed pages when the source has form feeds; otherwise `null` |
| `quote` | Verbatim source substring contained in both the file and cited line range |
| `quote_sha256` | SHA-256 of `quote.encode("utf-8")` |
| `file_sha256` | SHA-256 of the source's raw bytes; must match inventory and current file |

### Duplicate and conflict review

The validator recomputes groups from active (not rejected) candidates:

- **duplicates**: same kind, canonical name, scope, and typed value. Numeric
  spellings/types with equal values (for example `1` and `1.0`) compare equal.
- **conflicts**: different values with the same kind, canonical name, and a
  **non-empty identical explicit scope**. This means scoped values needing
  precedence review, not proof that either source is wrong.
- **possible_conflicts**: different values whose scope is empty. These are not
  asserted conflicts because training/evaluation or file-specific scopes may be
  unstated.

Values from different scopes are never placed in `conflicts`. Build marks all
members of any review group `needs_review`. Validation reports an error if a
member remains `unverified`; `needs_review`, `reviewed`, or `rejected` can
acknowledge review. The top-level `review` object must match recomputation so
candidate edits cannot leave stale review claims. Warnings for these groups do
not by themselves make validation fail.

### `coverage-matrix.json`

Top-level fields are `schema_version`, `notice`, and `sections`. `sections` has
exactly six keys. Every section has:

```text
status: one of missing, candidates_unverified, needs_review, covered
candidate_ids: unique array of existing candidate ids
missing_fields: array of required field names with no active supporting candidate
unsupported_fields: array of required field names whose existing support was
                    manually judged insufficient; requires needs_review
```

Required fields are:

| Section | Fields |
|---|---|
| `procedure` | `steps` |
| `setup` | `hardware`, `software_versions`, `runtime_environment` |
| `parameters` | `parameter_values`, `parameter_scope` |
| `data` | `dataset_identity`, `dataset_version`, `train_split`, `validation_split`, `test_split`, `preprocessing` |
| `controls/metrics` | `controls_or_baselines`, `evaluation_metrics`, `repetitions`, `statistics` |
| `reproducibility/limitations` | `commands`, `code_version`, `random_seed`, `limitations` |

Train sample count/split, validation sample count/split, and test sample
count/split support only their respective fields. A generic `split` candidate is
inventoried in the data section but does not pretend to establish all three.
Likewise, a seed supports random-seed coverage but not repetition count.

Status is deterministic from active candidates and gaps:

1. no affiliated active candidate: `missing`;
2. any missing/unsupported field or affiliated `needs_review` candidate:
   `needs_review`;
3. otherwise any affiliated `unverified` candidate: `candidates_unverified`;
4. otherwise: `covered` (all affiliated candidates reviewed and no schema gap).

`covered` is only internal evidence coverage against this minimal schema, not a
claim that the actual chapter or science is complete. Case-specific additional
questions must still be recorded in the manuscript/result. `unsupported_fields`
is for an existing-but-insufficient candidate; a field with no supporting
candidate belongs in `missing_fields`, not both lists.

### `validation-report.json`

The report contains `schema_version`, boolean `valid`, a limitation `notice`,
`checked` counts, and `errors`/`warnings` arrays. Errors have `code`, `message`,
and usually `location`. Validation includes:

- current exact inventory/skipped-list equality;
- ledger/coverage field and value types, unique candidate ids, and allowed enums;
- safe existing relative source paths and supported inventoried file types;
- current raw-file and quote SHA-256 values;
- exact quote containment in the source and cited lines, plus exact line/page
  bounds and form-feed page positions;
- recomputed duplicate/conflict/possible-conflict review and acknowledgement;
- exact six-part matrix, known candidate references, required-field names,
  stale candidate/missing-field lists, unsupported/missing overlap, and statuses.

It cannot verify prose accuracy, experimental feasibility, source authority,
scientific correctness, or a benchmark score. A valid report with gaps or review
warnings is still only a valid candidate package.

## Exit codes and failure handling

| Code | Meaning |
|---|---|
| `0` | Build/validation completed and structural/evidence validation has no errors. Warnings, unverified candidates, and coverage gaps may remain. |
| `1` | Validation failed, including unreadable/invalid JSON in an existing output ledger or matrix. When possible, `validation-report.json` records the errors. |
| `2` | Command usage or runtime/input failure: missing arguments, missing materials root, materials not a directory, output equal to materials, or filesystem failure. |

A run does not turn missing evidence into zero, an empty string, a default split,
or another plausible scientific value. Empty materials can produce a valid empty
inventory with missing coverage; the case-level result must still report the
material gap.

## Clearly labelled synthetic minimal example

**This is a synthetic interface demonstration only. It is not a formal case,
scientific result, expected answer, whiteboard, or score.**

```sh
SKILL_DIR=/skills/weekly-skill
DEMO="$(mktemp -d)"
mkdir -p "$DEMO/materials" "$DEMO/output"

cat > "$DEMO/materials/config.yaml" <<'EOF'
training:
  learning_rate: 0.001
seed: 7
train_samples: 8
validation_samples: 2
test_samples: 2
EOF

cat > "$DEMO/materials/run.log" <<'EOF'
python_version=3.11.8
metric=accuracy
EOF

cat > "$DEMO/materials/paper.txt" <<'EOF'
1. Load the synthetic rows.
2. Train the tiny model.
3. Evaluate on the synthetic test rows.
Limitation: Synthetic demonstration only.
EOF

python "$SKILL_DIR/scripts/methods_evidence.py" build \
  --materials "$DEMO/materials" --output "$DEMO/output"
python "$SKILL_DIR/scripts/methods_evidence.py" validate \
  --materials "$DEMO/materials" --output "$DEMO/output"
```

For these exact synthetic inputs, the build summary reports 11 candidates and no
validation errors. The ledger includes a scoped `learning_rate` candidate with
quote `learning_rate: 0.001`, a root-scoped seed, and separate train/validation/
test sample candidates. The matrix remains incomplete: hardware, runtime,
dataset identity/version, preprocessing, controls, repetitions, statistics,
commands, and code version are not invented. The limitation is only a candidate
statement from the synthetic text, not scientific validation.

Inspect editable outputs with any UTF-8 editor:

```text
$DEMO/output/evidence-ledger.json
$DEMO/output/coverage-matrix.json
$DEMO/output/validation-report.json
```

For real cases, additionally write the requested editable chapter and a
`result.json` containing the actual `case_id` and every original
`output_contract` field. The CLI deliberately does not invent that case-specific
contract or its result values.

## Final chapter audit

`chapter_audit.py` closes the gap between a valid candidate ledger and a valid
final deliverable. It does not generate prose. Run it only after writing the
chapter, chapter map, and current result:

```sh
python /skills/weekly-skill/scripts/chapter_audit.py \
  --chapter /app/output/methods-experiments.md \
  --map /app/work/q9/chapter-map.json \
  --materials /app/work/q9/materials \
  --evidence-dir /app/work/q9/evidence \
  --case /input/case.json \
  --result /app/output/result.json \
  --output /app/output/chapter-audit.json
```

All seven options are required. `--evidence-dir` names the existing output of
`methods_evidence.py`; it must contain the current `evidence-ledger.json` and
`coverage-matrix.json`. The auditor reruns ledger validation against current
source bytes. `--output` must be distinct from every input and source file. The
chapter and JSON inputs must be UTF-8. Standard JSON numeric constants such as
`NaN` and `Infinity` are rejected.

Exit status is 0 for a mechanically valid audit, 1 for a validation failure with
a report, and 2 for usage, input, filesystem, or runtime failure. Reports are
atomic and deterministic for identical input bytes. Disclosed gaps generate
warnings and do not automatically make an otherwise valid audit fail.

### Chapter-map top level

The map is a JSON object with exactly these required top-level concepts:

```json
{
  "schema_version": "1.0",
  "case_id": "actual-case-id",
  "requirements": [],
  "parameters": [],
  "steps": [],
  "data_roles": [],
  "gaps": []
}
```

Additional fields are ignored, so keep the map minimal. IDs must be nonempty and
unique within each record type. Every `chapter_quote` must be a nonempty,
verbatim, exactly once-occurring substring of the final chapter. The same quote
may support several records. Use a complete sentence, adjacent step lines, or a
complete table row rather than an isolated number.

### Requirements

Each requirement has `id`, `dimension`, `status`, and `rationale`. The dimension
is one of `procedure`, `setup`, `parameters`, `data`, `controls/metrics`,
`reproducibility/limitations`, or `case_specific`. Each of the six general
dimensions must occur at least once; add as many case-specific requirements as
the actual task needs.

- `covered` additionally requires `chapter_quote` and `evidence`.
- `gap` additionally requires a `gap_id` registered in `gaps`.
- `not_applicable` requires a substantive rationale explaining the case-specific
  reason and must not attach chapter content or evidence.

The requirement list records considered scope; it is not a claim that every
scientific question is answered.

### Parameters

Each parameter record requires:

| Field | Meaning |
|---|---|
| `id` | Unique map-local identifier |
| `name` | Parameter name; a mapped candidate must have the same canonical name |
| `value` | Finite number, string, or boolean actually used in the chapter |
| `unit` | Unit string or explicit `null` when no unit is stated |
| `scope` | Nonempty training, validation, testing, model, data, decoder, or other target scope |
| `chapter_quote` | Exact chapter span containing the value and any non-null unit |
| `rationale` | Why this source and scope support the row |
| `evidence` | Reviewed candidates and/or direct source evidence |

A mapped candidate must have kind `parameter` and a typed/numerically equal
value. Strings do not silently coerce to numbers, and booleans do not coerce to
0 or 1. Numeric surface matching accepts numerically equal representations, but
does not infer units or convert scope.

### Steps

Each step requires `id`, consecutive positive `order`, `input`, `operation`,
`output`, `decision`, `chapter_quote`, `rationale`, and `evidence`. List steps in
execution order as 1 through N. All four process fields must be nonempty. When
no branch or stopping judgment applies, `decision` must explain that reason;
bare `N/A`, `none`, or `not applicable` is rejected. The exact chapter quote
must actually support those fields; this semantic relationship still requires
agent or human review.

### Data roles

Each record requires `id`, `role`, `purpose`, `conditions`, `chapter_quote`,
`rationale`, and `evidence`. Role is exactly `train`, `validation`, or `test`.
Purpose and conditions are nonempty. Equivalent duplicate role records are
rejected. Use separate records for separate datasets or conditions; do not merge
validation or test settings into training. The auditor validates declared role
records, while the requirements and final read determine whether an applicable
role was omitted.

### Evidence objects

A covered requirement, parameter, step, or data-role record uses:

```json
{
  "candidate_ids": ["c000001"],
  "direct": []
}
```

At least one candidate ID or direct record is required. Candidate IDs must exist
in the current ledger and have status `reviewed`; `unverified`, `needs_review`,
and `rejected` candidates cannot support final chapter records.

A direct record contains `source_path`, `line_start`, `line_end`, `page_start`,
`page_end`, `quote`, `quote_sha256`, and `file_sha256`. Its rules are the same as
for ledger evidence: normalized relative POSIX path inside materials, positive
ordered line bounds, verbatim quote within that range, correct lowercase
SHA-256 values, and form-feed-derived pages. Both page fields are null when the
source has no form feed. Direct evidence is for source facts missed by the
extractor, not for unsupported author decisions.

### Gaps and placeholders

Each gap requires unique `id`, `kind`, `question`, and exact `chapter_marker`.
Kind and marker label must agree:

| Kind | Marker label |
|---|---|
| `material_gap` | `MATERIAL GAP` |
| `author_confirm` | `AUTHOR CONFIRM` |
| `source_conflict` | `SOURCE CONFLICT` |

The complete marker occurs exactly once in the chapter, and every explicit
marker in the chapter must be registered once. Malformed or unterminated markers
are errors. Numbers and words such as `TODO` or `待补充` inside a properly
registered gap marker are treated as part of that disclosure, not as independent
results or placeholders. Outside a registered marker, common TODO/TBD/FIXME,
insertion placeholders, `lorem ipsum`, `待补充`, `待定`, and `占位` are errors.

### Numeric claims and output contract

Every numeric token outside a mapped chapter quote produces
`unmapped_numeric_claim`, except structural Markdown heading numbers,
ordered-list markers, and numbers inside registered gap markers. This lexical
check includes version identifiers such as `v2` or `abc123`; map the containing
sentence when they are real experimental facts. The check does not prove that
the number is scientifically correct or that every nonnumeric claim is mapped.

The auditor reads the original `case_id` and `output_contract`. It supports
JSON-Schema `properties`, a `fields` mapping or list, separate `required_fields`
and `optional_fields`, a list of field names, and a plain field mapping. Every
original field must remain in `result.json`; declared top-level field types are
checked when available. Unknown or malformed contract forms fail rather than
silently weakening the contract. The result's actual `case_id` must match both
case and map.

When a string `result.chapter` value is a single line ending in `.md`,
`.markdown`, `.txt`, `.rst`, or `.tex`, the auditor treats it as an editable
chapter artifact path. A relative path is resolved from the directory containing
`result.json`; an absolute path is also accepted. It must resolve to an existing
regular file that identifies the same file supplied as `--chapter`, including a
hard-link alias. Failures produce `result_chapter_artifact_missing` or
`result_chapter_artifact_mismatch`. Inline chapter content and values not matching
this explicit filename shape are not guessed to be paths; their artifact linkage
still requires agent or human review. The report's
`chapter_artifact_path_checked` boolean records whether this check applied.

### Audit report and limits

`chapter-audit.json` contains the chapter SHA-256, actual case ID, record counts,
direct-evidence and numeric-scan counts, sorted errors, and sorted warnings.
`valid: true` means only that the implemented mechanical checks passed. It is
not scientific validation, a prose-quality judgment, proof of semantic
completeness, or a platform score. In particular, the tool cannot decide whether
a rationale is scientifically sound or whether a paraphrased step field is
faithful to its chapter quote.

