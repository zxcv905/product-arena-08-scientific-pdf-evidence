# Methods Evidence Rescue CLI guide

## Purpose and dependency boundary

`methods_evidence.py` inventories actual materials and produces **unverified
candidates**, an editable six-part coverage matrix, and a validation report. It
does not write the scientific chapter or `result.json`; the agent must do that
from the actual case, task, and `output_contract` as directed by `SKILL.md`.

- Runtime: Python 3.9 or newer; Python standard library only.
- No package installation, global installation, network access, credentials, or
  submission step is needed or performed.
- Optional PDF conversion: the external `pdftotext` program, only when already
  available. The Python CLI itself does not invoke PDF conversion and does not
  parse PDF binaries.
- Both `--materials` and `--output` are explicit and required for every command.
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
