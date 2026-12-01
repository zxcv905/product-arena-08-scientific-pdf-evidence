---
name: methods-evidence-rescue
description: Rescue methods and experimental-section writing from scattered configs, logs, code, tables, and paper text by building source-bound evidence candidates, checking six-part coverage, and exposing gaps without inventing facts. Use when drafting or repairing a complete methods/experiments deliverable whose claims, parameters, splits, metrics, and reproducibility details must remain traceable. Do not trigger for general writing that has no methods, experimental, or scientific source materials.
---

# Methods evidence rescue

Produce the requested chapter **and** its audit trail. The extractor supplies
leads, not facts; the full source context and actual task contract control the
writing. Do not reduce this workflow to a generic chapter template.

## Required workflow

1. **Read the actual case before drafting.** Read `/input/case.json` and the
   actual supplied `task.md` in full, including audience, language, genre,
   formatting, input paths, and the original `output_contract`. Inspect the real
   materials named by the case rather than trusting filenames or domain labels.
   Record every required result field before writing anything. Do not assume a
   fixed result schema from this Skill.

2. **Establish work and output areas.** Use `/app/work` for staging and scratch;
   put editable deliverables in `/app/output`. Save an honest partial
   `/app/output/methods-experiments.md` and a contract-conformant partial
   `/app/output/result.json` early, then improve them. A partial result must say
   exactly what is missing or unchecked. If an Office or other rendered editable
   format is requested, also provide the required real PDF/PNG preview.

3. **Stage only actual evidence.** Inventory the supplied files. Preserve their
   relative paths when copying text-like inputs into `/app/work/materials`.
   Supported suffixes and extraction boundaries are in
   [references/guide.md](references/guide.md). For a needed real PDF, if
   `pdftotext` is available, run `pdftotext -layout ACTUAL.pdf
   /app/work/materials/ACTUAL.txt`; retain form feeds so page evidence works.
   Never pass the PDF binary itself off as decoded text. If extraction fails or
   `pdftotext` is absent, record a material gap and continue with other evidence.
   Do not download dependencies or access the network.

4. **Build an early candidate ledger and matrix.** Run:

   ```sh
   python /skills/weekly-skill/scripts/methods_evidence.py build \
     --materials /app/work/materials --output /app/output
   ```

   This writes `evidence-ledger.json`, `coverage-matrix.json`, and
   `validation-report.json`. The JSON files are editable. The tool inventories
   only actual UTF-8 text-like files and labels every extraction as a candidate.
   Review `inventory`, `skipped`, `review`, coverage gaps, and validation errors.

5. **Read source first, then write the full requested artifact.** Read the full
   relevant configs, logs, code, tables, and extracted paper text—not merely the
   candidate lines. Reconstruct procedure order, conditions, inputs, outputs,
   and decision points only where the sources support them. Follow the case's
   requested organization and style while covering, as applicable:
   - procedure;
   - setup, including hardware/software/runtime;
   - parameters and their scope;
   - data identity/version/preprocessing and **separate training, validation,
     and testing** roles and splits;
   - controls/baselines, metrics, repetitions, and statistics; and
   - commands/code version/seeds plus concrete limitations and failure scopes.

   Never transfer a training condition to validation or testing, merge validation
   with test, or invent a missing split. Do not turn a logged outcome into a
   general scientific conclusion. Preserve distinctions among config defaults,
   overrides, commands, and observed log records.

6. **Map claims exactly.** For every parameter, step, dataset fact, metric,
   numerical result, and other material claim, retain an editable mapping to the
   candidate id when available and always to `relative/file#Lstart-Lend` plus
   `p.N` when form-feed pages exist. Quotes must be verbatim source substrings.
   Add direct source mappings for important facts the conservative extractor did
   not capture; absence of a candidate is not absence from the source. Do not add
   a source after the fact merely to make an unsupported sentence look grounded.

7. **Resolve review state honestly.** Compare candidate values with surrounding
   source context. Keep `unverified` until checked, use `needs_review` for an
   unresolved issue, use `reviewed` only for human/agent source review (not truth
   certification), and `rejected` for a bad extraction. Same-name values in
   different explicit scopes are not conflicts. Equal explicit scopes with
   different values require precedence review; unscoped differences are only
   possible conflicts. Preserve corroborating sources deliberately rather than
   blindly deleting duplicates.

8. **Expose gaps and questions in the chapter and result.** Use explicit markers
   such as `[AUTHOR CONFIRM: exact question]`, `[MATERIAL GAP: missing item]`,
   and `[SOURCE CONFLICT: scoped values and unresolved precedence]`. Never fill a
   gap with a plausible value. Limitations must identify the evidenced failure
   scenario or applicable scope; if none is evidenced, ask rather than write a
   generic disclaimer. Include change records describing substantive edits and
   PDF-text derivatives.

9. **Validate after edits and before finishing.** Run:

   ```sh
   python /skills/weekly-skill/scripts/methods_evidence.py validate \
     --materials /app/work/materials --output /app/output
   ```

   Validation checks structure, current source paths/bytes, exact quote and
   line/page containment, hashes, duplicate/conflict review state, and matrix
   consistency. It does not establish scientific correctness or chapter quality.
   If validation fails, fix the evidence or report the remaining failure; never
   hide it. See the guide before manually changing candidates because review and
   coverage metadata must stay synchronized.

10. **Finish the actual contract.** Keep the manuscript, ledger, matrix, source
    mappings, uncertainty/questions, and change records editable. Write
    `/app/output/result.json` with the actual `case_id` and **every field from the
    original `output_contract`**, preserving required names, nesting, and types.
    Include the requested main result, sources, honest status, uncertainty, and
    change records in the contract's fields; add no invented score or runtime
    trace. Distinguish missing materials, undecidable content, and execution
    failure. Recheck the saved files rather than claiming success from intent.
