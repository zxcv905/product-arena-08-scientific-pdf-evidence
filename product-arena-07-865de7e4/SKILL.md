---
name: latex-build-rescue
description: Audit and rescue LaTeX builds with existing local TeX tools, reproducible run evidence, actionable log diagnostics, and conservative scientific-source edits. Use for compilation failures, missing dependencies, repeated-reference builds, overfull boxes, or template repair where editable source and provenance must be preserved. Do not trigger for prose-only editing or documents that do not contain a LaTeX project.
---

# LaTeX build rescue

Use this Skill for an actual project, not an isolated error snippet. It separates **source/scientific decisions** (the Agent) from **build orchestration and evidence** (the bundled standard-library script). The script never rewrites scientific source and never installs or downloads anything.

## 1. Establish the case and preserve originals

1. Read `/input/case.json`, the supplied `task.md`, the actual `output_contract`, and all referenced source/material files. Identify the main `.tex`, template/class, bibliography workflow, required engine, requested edits, and required deliverables. Labels alone are not evidence.
2. Keep inputs read-only. Copy the project to a working directory under `/app/work`; make only case-requested changes there. Record every substantive change with file, location, before/after text, and supporting source.
3. Inventory supplied `.tex`, `.sty`, `.cls`, `.bib`, graphics, and fonts. Do not invent missing content, citations, numbers, template metadata, or software state. Mark material gaps, conflicts, and human-confirmation items distinctly.
4. Save an honest partial editable result early. No network, package/font installation, global configuration, or prepared case answer is part of this workflow.

## 2. Capture a baseline and repeated runs

Run the bundled script from any working directory; paths are explicit:

```sh
python /skills/weekly-skill/scripts/latex_build_rescue.py \
  --project /app/work/project \
  --main main.tex \
  --output /app/output/build \
  --engine auto --runs 3 --timeout 180 --render-preview
```

Use a new or empty output directory; the script refuses a non-empty one before writing so stale PDFs, previews, or reports cannot be mistaken for the current build, and it leaves prior files untouched. Select `--engine xelatex`, `lualatex`, or another installed engine when the template requires it instead of relying on `auto`; see [references/guide.md](references/guide.md) for detection order and all options. The script records tool versions, baseline/repeat commands, working directory, logs, exit codes, durations, source/input and artifact hashes, convergence, and optional first-page rendering. It performs no compilation and exits nonzero when no engine is available.

## 3. Diagnose causes before editing

Read `build-report.json` and `diagnostics.md`; inspect the cited raw log and source, not only the summary. Fix the earliest causal error, then rebuild to clear cascades. Treat inferred locations as leads requiring confirmation.

- **Missing file/package/class/font:** restore supplied assets or correct case-sensitive relative paths and template structure. Record versions. Do not silently replace a required font, class, package, figure, or bibliography.
- **Undefined control or syntax:** inspect the exact token, definitions, package load order, braces, and environments. Never add a dummy macro merely to obtain a PDF.
- **Math:** repair delimiters, alignment, scripts, and environments without changing symbols, equation meaning, numbering, or references. Check the source prose and rendered equation after editing.
- **Tables and overfull boxes:** reconcile row/column structure with the source; inspect `&`, row endings, preamble, and `\noalign`. Address width through content-aware line breaking, column layout, or approved float design. Never alter values, hide overflow, or use indiscriminate scaling.
- **Citations/references/reruns:** match labels and citation keys to actual source and `.bib` entries; use the project's BibTeX/Biber workflow or `latexmk`, then repeat until stable. Never fabricate a citation or renumber a semantic reference without checking it.
- **Template constraints:** preserve mandated class options and required sections/fields. If metadata is absent, use the case's specified uncertainty convention and list a human-confirmation item rather than guessing.

## 4. Make and verify conservative fixes

Edit only the working copy, in small reviewable batches. Preserve source facts and terminology, provide source locations for factual changes, and retain a textual diff or change ledger. Re-run the same command into a fresh build directory after each batch. Compare diagnostic counts, convergence, source-tree hashes, editable output, and final PDF/page preview when genuinely produced. A zero exit code or PDF header is not proof of scientific or visual correctness.

If compilation remains unavailable or fails, still deliver the best requested editable source and change/source records, plus the honest build report. Clearly distinguish `material missing`, `human confirmation needed`, `engine unavailable`, and `build failed`; do not claim that a synthetic test or fake-engine test compiled the case.

## 5. Assemble the actual case result

Place final editable artifacts and dependencies under `/app/output`, together with real build evidence when available. Create `/app/output/result.json` early and finish it with:

- `case_id` and **every original field in the case's `output_contract`**, preserving its names and nesting;
- an honest status (`success`, `partial`, or `failed` as appropriate), the primary editable `.tex` result and any genuinely generated PDF/preview paths;
- source/evidence mapping, uncertainty and human-confirmation items, and a complete change record;
- build-report/diagnostics paths, selected engine and versions, run/convergence outcome, and limitations.

Do not discard unknown contract fields or replace them with this Skill's generic schema. Validate JSON and resolve every result path relative to `/app/output`: the primary editable `.tex` and all required dependencies must actually be delivered there, not merely remain under `/app/work`. Inspect final source/diff and available previews, cross-check a delivered PDF against the successful build report's `final_pdf_sha256`, and ensure the result contains no claim of real compilation unless an actual engine run supports it. Runtime artifacts are not a substitute for required JSON fields.
