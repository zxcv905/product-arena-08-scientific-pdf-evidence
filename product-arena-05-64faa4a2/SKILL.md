---
name: methods-evidence-rescue
description: Write or reconstruct methods and experiment chapters from supplied papers, logs, code, configurations, and tables with exact source evidence and scoped training, validation, and testing conditions. Use for source-grounded methods or experiment section drafting and repair. Do not use for unrelated prose polishing or to invent missing experiments.
---

# Methods and Experiments Evidence Rescue

Produce the requested chapter, not merely an evidence ledger. Treat extraction candidates as leads, write from reviewed source context, and finish with an end-to-end audit of the actual chapter and `result.json`.

## Non-negotiable rules

- Read the actual `/input/task.md`, `/input/case.json`, and every listed attachment. The case and its `output_contract` override any default filename, section, language, length, or result example here.
- Preserve the original `case_id` and every original output-contract field, name, nesting, and declared type. Do not replace the requested schema with this skill's internal evidence schema.
- Never invent a parameter, unit, sample count, step, dataset role, software or hardware version, baseline, metric, result, citation, command, or limitation. Do not transfer a value between training, validation, and testing merely because the values look related.
- Distinguish source fact, author inference, unresolved conflict, and missing information. A reviewed candidate is source-located, not automatically true or relevant.
- Write in the requested language, terminology, tense, person, and length. Use continuous academic prose where requested; do not expose JSON, internal candidate IDs, or audit commentary in the chapter unless the task asks for them.
- Keep all runtime work under `/app/work` and editable deliverables under `/app/output`. Do not download dependencies or use the network.

## 1. Intake and an honest partial result

Resolve the actual attachment paths from the case; do not assume a fixed materials tree. Record:

- requested chapter scope, audience, language, length, and citation style;
- original output-contract fields and types;
- requested experimental roles and comparisons;
- source files available, unreadable, or absent.

Choose the contract-required chapter path. If none is specified, use `/app/output/methods-experiments.md`. Create `/app/output/result.json` early with the actual `case_id`, every contract field, an honest non-success status while incomplete, available sources, explicit uncertainty, and change records. Update this file as real artifacts become available.

## 2. Stage and read the evidence

Copy supplied text-like materials into a separate staging directory such as `/app/work/q9/materials`, preserving relative names. For a supplied PDF, check for `pdftotext`; when available, run `pdftotext -layout -enc UTF-8 SOURCE.pdf STAGED.txt`. Retain page breaks and record extraction failure rather than guessing PDF content. Do not treat a generated extraction as an independent confirmation of its source PDF.

Build the candidate inventory once:

```bash
python /skills/weekly-skill/scripts/methods_evidence.py build \
  --materials /app/work/q9/materials \
  --output /app/work/q9/evidence
```

Read `evidence-ledger.json`, `coverage-matrix.json`, and `validation-report.json`. Then read the full relevant configuration, log, code, table, and extracted-paper context around every fact used. The extractor supports only documented UTF-8 text-like subsets. It does not replace reading the sources and does not establish scientific correctness.

Review candidates used in the chapter by changing `status` to `reviewed` and adding a concise source-context note. Mark a false or inapplicable candidate `rejected` with a reason. Use `needs_review` for an unresolved duplicate or conflict; never cite an unresolved or rejected candidate as chapter support. After any manual ledger edit, recompute the derived `review` and coverage consistently with the rules in `references/guide.md`, then validate. Do not rerun `build` over reviewed files.

## 3. Draft the complete chapter before elaborate auditing

Derive the section plan from the task and evidence. Consider the following six dimensions, but merge, omit, or rename sections when the actual assignment requires it:

1. **Procedure:** ordered, executable steps with inputs, operations, outputs, and decision or stopping conditions.
2. **Setup:** hardware, software and library versions, operating system or runtime, and code identity when supplied.
3. **Parameters:** a parameter table with name, value, unit, applicable stage or target, and source. Distinguish training, validation, testing, model, decoder, and data scopes.
4. **Data:** identity and version, preprocessing, sample counts, and the distinct purposes and conditions of training, validation, and testing.
5. **Controls and metrics:** baselines or controls and versions, comparable budgets, metric definitions, repetitions, and statistical treatment when supported.
6. **Reproducibility and limitations:** commands, code and data versions, seeds, environment, applicability limits, failure conditions, and unresolved decisions.

A missing optional element is not automatically a chapter defect. Mark a dimension `not_applicable` only with a substantive case-specific reason. Do not manufacture content to fill a generic matrix.

Write the actual paragraphs, equations, tables, and captions requested. For each important claim, retain an exact chapter span that can be mapped to source evidence. Prefer a compact set of complete sentences or table rows as anchors over one mapping per word. Ensure that numerical claims, including versions, sample sizes, hyperparameters, metric values, repeat counts, and hardware quantities, occur inside mapped spans.

When information required by the assignment is unavailable, use one explicit marker at the affected location or in an adjacent open-questions note:

- `[MATERIAL GAP: precise missing item and needed source]`
- `[AUTHOR CONFIRM: exact decision or value required]`
- `[SOURCE CONFLICT: scoped alternatives and required resolution]`

State both alternatives and their scopes for a conflict. Do not silently choose one. Explain why a same-named validation or testing value cannot replace a training value. Keep markers out of ordinary prose when no real gap exists.

## 4. Create the chapter map

Create `/app/work/q9/chapter-map.json` using the schema in `references/guide.md`. It links the final chapter to the reviewed ledger and, where necessary, direct source evidence.

- `requirements` must consider all six dimensions and may add `case_specific` requirements. Each is `covered`, `gap`, or `not_applicable`.
- `parameters` records declare name, value, nullable unit, nonempty scope, exact `chapter_quote`, rationale, and evidence.
- `steps` records are consecutive and declare input, operation, output, and decision. If no decision applies, explain why rather than writing bare `N/A`.
- `data_roles` records keep train, validation, and test purposes and conditions separate.
- `gaps` registers every explicit chapter marker exactly once.
- Every covered record has `evidence.candidate_ids` or `evidence.direct`. All candidate IDs used here must have `reviewed` status.

Use direct evidence only for a fact actually present in an inventoried source but missed by the conservative extractor. Supply normalized relative source path, exact line range, form-feed page range when present, verbatim quote, quote SHA-256, and current file SHA-256. Direct evidence is not a way to bypass source review.

## 5. Validate the final artifacts

Validate the ledger after review:

```bash
python /skills/weekly-skill/scripts/methods_evidence.py validate \
  --materials /app/work/q9/materials \
  --output /app/work/q9/evidence
```

After the chapter, map, and current `result.json` exist, run:

```bash
python /skills/weekly-skill/scripts/chapter_audit.py \
  --chapter /app/output/methods-experiments.md \
  --map /app/work/q9/chapter-map.json \
  --materials /app/work/q9/materials \
  --evidence-dir /app/work/q9/evidence \
  --case /input/case.json \
  --result /app/output/result.json \
  --output /app/output/chapter-audit.json
```

Use the actual contract-required chapter path in this command. The auditor checks exact unique chapter anchors, reviewed candidate or direct evidence, declared parameter and step records, data-role structure, registered gaps, numeric-token coverage, current source hashes, `case_id`, and original output-contract fields. Numbers in structural headings, ordered-list markers, and registered gap markers are excluded from numeric-claim scanning.

Fix genuine errors in the source of truth, then rerun both validators. If evidence changed, rebuild and repeat review rather than preserving stale hashes. A disclosed gap may produce warnings without invalidating the mechanical audit; it must remain visible in the chapter and result uncertainty.

## 6. Finalize without overstating validation

Update `result.json` with actual artifact paths or content as required by the original contract, real source paths, concrete uncertainty, and actual changes. Use `success` only when the requested deliverables were produced and the declared contract is satisfied. If the chapter, evidence, or audit remains incomplete, preserve an honest partial status and the useful artifacts.

When the contract's `chapter` field is a single-line path ending in `.md`, `.markdown`, `.txt`, `.rst`, or `.tex`, the auditor resolves it relative to `result.json` (unless absolute) and requires it to identify the same existing file supplied as `--chapter`. Inline chapter content is not interpreted as a path. Correct missing or mismatched artifact references in `result.json`, then rerun the audit; do not merely point `--chapter` at an unrelated file.

A passing audit is not proof of scientific correctness, semantic completeness, prose quality, or benchmark score. Perform a final human-style read for logic, scope, terminology, redundancy, and task compliance. In particular, check that mapped step fields and rationales accurately describe their cited spans; mechanical checks cannot establish that semantic relationship.
