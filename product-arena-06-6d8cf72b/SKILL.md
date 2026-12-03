---
name: section-evidence-notes
description: Draft, validate, search, and export chapter-aligned, evidence-linked JSON and Markdown notes from an actually supplied paper and its extracted text, preserving the original case contract, argument flow, exact results, conditions, limitations, and explicit gaps.
---

# Section evidence notes

Use this Skill after the actual paper has been supplied and readable source text is available. **Nearby non-trigger:** do not use this Skill for generic PDF/OCR/text extraction, document conversion, or Q9-style multi-format extraction by itself; use the platform's extraction tools first. Do not invent a paper, answer from labels or memory, or replace a requested literature answer with a generic summary template.

## Required case-first workflow

1. **Read the actual case and contract.** Open `/input/case.json`, `/input/task.md` (or the actual runner paths), the real paper, and the case's `output_contract`. Identify `case_id`, materials, user questions, requested sections, output fields, and exclusions. The paper and task are the facts; a domain label is not evidence.
2. **Extract and inspect honestly.** Use the provided PDF/text/render/OCR tools as needed, outside this focused standard-library CLI. Save the exact UTF-8 evidence text as `/app/work/paper.txt`. Preserve real form feeds. Record reading-order, caption/formula, OCR, encryption, permission, and two-column problems with repeatable `--extraction-warning`; never manufacture printed page numbers.
3. **Make one complete structural pass and save a partial draft immediately.** Record every real heading in source order, including requested and unrequested sections, appendices/supplement, and repeated headings. Then run the `draft` command once:

   ```sh
   python /skills/weekly-skill/scripts/section_notes.py draft \
     --source-text /app/work/paper.txt \
     --case-json /input/case.json \
     --task-md /input/task.md \
     --output /app/output/notes.json \
     --result-output /app/output/result.json \
     --title "Verified paper title" \
     --heading 'introduction=1 Introduction' \
     --heading 'results=3 Results'
   ```

   Supply one `--heading 'section_id=exact source heading'` per outline entry; use `section_id@2=...` for the second exact occurrence, such as a body heading repeated after a contents page. Do not invent headings to fit a template. The command reads the actual case/task, retains every original `output_contract` field plus `case_id`, writes matching partial `result.json` and `notes.json`, inventories every blank-line-delimited passage under the supplied headings, and fills exact quotes, hashes, occurrences, section paragraphs, form-feed text pages, figure/table labels, numeric spans, and candidate condition spans. It never overwrites either output. If they already exist, preserve them and continue with review/validation rather than deleting work.

4. **Treat the draft as evidence candidates, not a finished answer.** `author_claim` initially is verbatim source text; field labels are transparent heading/cue heuristics and all section statuses remain `partial`. A missing core-field candidate remains a validation error, not a fabricated `not_reported` assertion. Review any nonempty prefix before the first heading (`UNOUTLINED_PREFIX`) and add a real outline entry or retain the warning. Do not call the draft a scientific summary merely because its JSON validates.
5. **Read and revise the entire available paper.** Walk the abstract, main text, conclusion, limitations, appendices/supplement, captions, footnotes, and in-scope references. Replace draft section summaries with section-specific purpose/content, write real `connection_from_previous` argument links, split or reclassify passage notes where one paragraph contains several findings, and preserve source order. Include unrequested sections as `not_requested` with reasons only after checking the actual task. Answer the requested questions in `result_fields`, not just in ancillary notes.
6. **Close coverage and evidence loops.** Inspect `coverage_matrix.source_paragraphs`, `paragraphs_with_evidence`, and `paragraphs_without_evidence` to locate omitted passages; these are review cues, not proof that every paragraph deserves a final key note. For every key note retain a focused exact contiguous quote and its real locators. Preserve every relevant value, unit, population, variable, method condition, limitation, and conclusion qualifier. Record research question, data/sample, methods/conditions, key results, conclusions, limitations, and unresolved/not-reported items. Use scoped `not_reported` only after reading the available scope; silence is not a negative finding.
7. **Separate voices and conflicts.** Put the paper's assertion in `author_claim` and independent interpretation/caution in `reviewer_synthesis`. Keep `numbers`, `conditions`, and `limitations` as exact source spans. Use `claim_key` only for the same fine-grained assertion. Register genuine conflicts in `contradictions`; never average, overwrite, or silently reconcile them. Normalize only case/whitespace for exact term/alias deduplication and link terms to note IDs; do not force conceptual merges.
8. **Validate and export incrementally.** Run:

   ```sh
   python /skills/weekly-skill/scripts/section_notes.py validate --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/validation.json
   python /skills/weekly-skill/scripts/section_notes.py export --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/notes.md
   ```

   All input/output paths must be distinct. An invalid export is explicitly a draft for repair. Warnings remain visible. A result labelled `success` is rejected when extraction is not complete or a requested section is not covered.
9. **Search for reuse and omission checks.** Replace the example terms with task-relevant wording:

   ```sh
   python /skills/weekly-skill/scripts/section_notes.py search --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/search.json --query "accuracy noise" --query-mode all_terms --field key_result
   ```

   `literal` remains the default exact substring mode; `all_terms` ANDs whitespace-delimited terms across a note and combines with field/section/term filters. Invalid packages return no matches by default. To inspect an honest partial draft, add `--allow-invalid`: matches are marked `draft_only`, validation errors remain attached, and the command still exits `1`; never present these as validated results.
10. **Synchronize, repair, and read back.** Re-read the source for wrong quotes/pages/locators, missing or reordered sections, dropped numbers/units/conditions/limitations, duplicate or contradictory claims, unanswered task questions, and lost contract fields. After validation has no errors, synchronize the reviewed original-contract result instead of manually copying it:

   ```sh
   python /skills/weekly-skill/scripts/section_notes.py sync-result --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/result.json
   ```

   This writes exactly `result_fields` to `result.json` and reads it back. If validation fails, it exits `1` and leaves an existing result untouched; inspect `validation.json`, repair the notes, and retry. Finally read `/app/output/result.json`, `notes.json`, `notes.md`, and `validation.json` back from disk, in chunks if needed. Finish with `success` only after evidence, requested answers, extraction, and requested-section coverage are closed; otherwise keep an honest useful `partial` result with exact gaps and human takeover locations.

## Output set

- `/app/output/result.json`: actual case result in the original contract shape, always including `case_id` and honest status/sources/uncertainty/change records as required.
- `/app/output/notes.json`: editable structured notes; `result_fields` losslessly equals the result object and `task` retains actual task text plus input hashes.
- `/app/output/notes.md`: readable section-ordered notes with evidence, warnings, and field/section/paragraph coverage matrices.
- `/app/output/validation.json`: deterministic errors, warnings, source map, and coverage reports.
- `/app/output/search.json`: deterministic reusable results with explicit query mode and validation state.

The detailed schema, draft/search rules, locator format, exit codes, limitations, and a labelled runnable synthetic example are in [references/guide.md](references/guide.md).
