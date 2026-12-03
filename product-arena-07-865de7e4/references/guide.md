# Build-rescue guide

## Scope and dependencies

`scripts/latex_build_rescue.py` orchestrates an **existing** TeX installation; it is not a TeX engine. It requires Python 3.8+ and uses only the Python standard library. No installation, network access, global configuration, or write access to the Skill directory is needed.

At least one of `latexmk`, `pdflatex`, `xelatex`, `lualatex`, or `tectonic` must be on `PATH` for compilation. `auto` tries `latexmk`, `pdflatex`, `xelatex`, `lualatex`, then `tectonic`; `latexmk` is invoked with `-pdf`, so select an explicit Unicode engine when required by the template. Optional `--render-preview` uses an existing `pdftoppm` (Poppler). Absence of Poppler does not change a successful compilation result.

The main input must be a `.tex` file inside the project. The output directory must be new or empty and must not equal or contain the project. A non-empty output directory is refused with exit 2 before any file is written, preventing stale PDFs, previews, logs, or reports from being attributed to a new build; existing files are left untouched. A project-nested output directory is allowed and excluded from source-tree hashes, but a separate new output directory is preferable. The script writes no LaTeX source; engines receive an output directory. Project files are hashed before and after because an engine's complete filesystem behavior cannot be sandboxed by this script.

## Exact invocation

On the official Linux-style layout, with the Skill installed at `/skills/weekly-skill`:

```sh
python /skills/weekly-skill/scripts/latex_build_rescue.py \
  --project /app/work/project \
  --main main.tex \
  --output /app/output/build \
  --engine auto \
  --runs 3 \
  --timeout 180 \
  --render-preview
```

On Windows, use the same arguments with an absolute script/project/output path; `--main` remains project-relative unless an absolute path inside the project is supplied. Invoke by script path from any current directory. `--engine` accepts `auto` or one of the five names above. `--runs` is 1–20 (default 3) and includes the baseline; it is an **outer** run limit, so `latexmk`/`tectonic` may also perform their own internal passes. `--timeout` is a positive per-process limit in seconds (default 180). Use `--runs 1` only when a baseline without convergence assessment is explicitly wanted.

After a successful baseline, a second outer run is made when the limit permits. Later runs stop when no rerun diagnostic remains and auxiliary-file state is stable. `max_runs` with `converged: false` is not presented as reference convergence. A failed run stops the sequence.

## Outputs and evidence

The output directory contains:

```text
build-report.json           machine-readable inputs, tools, runs, findings, hashes, limits
diagnostics.md              human-readable root-cause/action summary
<main-stem>.pdf             convenience copy of the latest successful run, if any
preview-first-page.png      only after successful requested pdftoppm rendering
preview.stdout.log          present when preview rendering was attempted
preview.stderr.log          present when preview rendering was attempted
runs/<build-id>/run-01/
  command.json              argument array, cwd, timestamps, exit/timeout/duration
  stdout.log
  stderr.log
  <main-stem>.log           engine-produced log, when present
  <main-stem>.pdf           engine-produced PDF, when present
  ...                       other engine-generated run artifacts
runs/<build-id>/run-02/     repeated run, when needed and permitted
```

Each run record includes the exact argument list and display command, project working directory, timestamps, wall duration, exit code (or `null` on launch failure/timeout), captured-log and engine-log paths and SHA-256 values, PDF path/hash/header check, auxiliary-state hash, and diagnostic IDs. A unique build ID prevents stale per-run artifacts from being mistaken for a new run. The root PDF, when present, is tied to `final_pdf_origin_run`; overall `status` remains authoritative if a later run fails.

`build-report.json` also records requested/resolved inputs, main-file hash, available-tool version probes, runtime, complete project file hashes before/after (excluding the output directory and VCS metadata), convergence, preview state, and limitations. Paths inside the output directory are stored relative to it. PDF hashes support identity checks, not a claim that different TeX versions or timestamps produce byte-identical PDFs.

This build directory is evidence, not the complete case result. The Agent must still place the final editable `.tex` and required dependencies under `/app/output`, create `/app/output/result.json` with every original `output_contract` field and `case_id`, resolve all declared paths, and match any delivered PDF to `final_pdf_sha256` from a genuinely successful build.

The heuristic parser covers missing inputs/packages/classes/fonts, undefined controls, math and environment errors, table alignment errors, missing/unresolved bibliography and references, rerun requests, fatal/generic TeX errors, and overfull/underfull boxes. It parses the entire captured log set, distinguishes explicit from inferred locations, and gives a likely cause plus a conservative action. It can miss engine-specific messages, misinfer locations in unusual logs, and report cascades. Always inspect raw evidence and rendered output. It does not validate scientific meaning, numerical fidelity, bibliography accuracy, or all template rules.

## Status, exit codes, and failure handling

| Status | Process exit | Meaning |
|---|---:|---|
| `success` | 0 | Latest run exited zero, produced a PDF with a PDF header, and had no parsed error; warnings or non-convergence may remain. |
| `failed` | 1 | An attempted run failed/timed out or did not yield an acceptable result; all available artifacts remain for inspection. |
| `internal_error` | 1 | Orchestration failed unexpectedly; no successful build is claimed. |
| `interrupted` | 130 | The build was interrupted; retained reports/artifacts are partial. |
| `input_error` | 2 | Project/main/output validation failed; no engine was run. |
| `no_engine` | 3 | Requested engine detection failed; no compilation or PDF success is claimed. |

Argument-syntax errors and refusal of a non-empty output directory are reported with exit 2 before report creation; the latter leaves all prior files untouched. Other `input_error` validation failures write an honest report into the new or empty output. Reports are written before compilation and after each run, so usable partial evidence survives ordinary failures. Missing engine, missing input, timeout, and preview failure are different states. In particular, a missing optional renderer leaves compilation status intact and sets `preview.status` to `unavailable`; no engine means no compilation was attempted. Correct inputs or provide an existing executable, then rerun into a fresh output directory. The script never installs a missing dependency or edits scientific content to make an error disappear.

## Minimal synthetic example — interface illustration only

This is **not an official case, a prepared scientific answer, or evidence of a real compilation**. To exercise the interface manually, save the following as `<project>/main.tex` in a new temporary project:

```latex
\documentclass{article}
\begin{document}
Synthetic build smoke test: $E=mc^2$.
\end{document}
```

Then run, substituting the actual local Skill path and fresh directories:

```sh
python /absolute/path/latex-build-rescue/scripts/latex_build_rescue.py \
  --project /absolute/path/synthetic-project \
  --main main.tex \
  --output /absolute/path/synthetic-build \
  --engine auto --runs 3 --timeout 60
```

With a suitable real TeX engine, the expected report status is `success` if that engine actually builds the file. Without one, the expected status is `no_engine` with exit 3, no PDF, and an `ENGINE_UNAVAILABLE` finding. Neither outcome is bundled as a precomputed result.

Local unit tests use synthetic logs and may use a clearly labelled fake executable to test orchestration. Such tests are not real TeX compilation tests and establish no scientific or rendering correctness.
