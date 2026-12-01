---
name: section-evidence-notes
description: Turn an actually supplied paper and its extracted source text into section-aligned, evidence-linked JSON and Markdown notes, then validate, search, and export them while preserving argument flow, exact results, conditions, limitations, and explicit gaps.
---

# Section evidence notes

Use this Skill after the actual paper has been supplied and readable source text is available. **Nearby non-trigger:** do not use this Skill for generic PDF/OCR/text extraction, document conversion, or Q9-style multi-format extraction by itself; use the platform's extraction tools first. Do not invent a paper, answer from labels or memory, or replace a requested literature answer with a generic summary template.

## Required case-first workflow

1. **Read the actual case and contract.** Open the supplied `/input/case.json`, `/input/task.md` (or the actual paths given by the runner), the real paper, and the case's `output_contract`. Identify `case_id`, materials, user questions, requested sections, output fields, and exclusions. The paper and task are the facts; a domain label is not evidence.
2. **Extract and inspect honestly.** Use the provided PDF/text/render/OCR tools as needed, but keep that work outside this Skill's focused CLI. Save the exact UTF-8 text used for evidence as `/app/work/paper.txt`. Preserve form feeds when the extractor supplies real page boundaries. Record reading order, missing captions/formulas, OCR, encryption, permission, and two-column problems in `source.extraction_warnings`; never manufacture page numbers.
3. **Save an early partial result.** Before a long second pass, write `/app/output/result.json` and `/app/output/notes.json`. Start `result.json` with every original `output_contract` field and `case_id`, not a replacement wrapper. Mark incomplete work `partial`, enumerate missing sections/evidence, and copy the complete object into `notes.json.result_fields`. Create `/app/output` outputs incrementally; do not wait until the final response to save.
4. **Read the entire available paper.** Walk the abstract, main text, conclusion, limitations, appendices/supplement as supplied, and figure/table captions, footnotes, and in-scope references. Read every requested section in full, not only its abstract or first paragraph. Build `source.outline` from the paper's real headings in source order, using `occurrence` to distinguish contents-page or repeated headings. Include sections that are not requested and mark them `not_requested` with a reason rather than silently dropping them.
5. **Follow the paper's argument.** Create one `sections` entry per outline entry in exactly the same order. For each section record its purpose/content summary, `connection_from_previous`, coverage status, and notes. Do not reorder notes into a fixed Introduction–Methods–Results skeleton when the paper uses another structure. Preserve requested questions and answers in `result_fields` as well as in the notes.
6. **Close the evidence loop.** For every key note, copy an exact contiguous source quote and record its real section, section-relative paragraph, quote occurrence, form-feed text page/index when present, figure/table label when present, and quote SHA-256. Use a shorter quote rather than a fuzzy match. Every numeric result must retain exact values and units, plus the conditions needed for it to hold. Record research question, data/sample, methods/conditions, key results, conclusions, limitations, and unresolved/not-reported items. If a field is absent, add a scoped `not_reported` statement; absence is not a negative scientific finding.
7. **Separate voices.** Put the paper's assertion in `author_claim` and independent interpretation, comparison, or caution in `reviewer_synthesis`; never blend them into an unattributed statement. Keep `numbers`, `conditions`, and `limitations` as exact source spans. Use `claim_key` only for the same fine-grained assertion. Register genuine conflicts in `contradictions`; do not average, overwrite, or silently reconcile them.
8. **Deduplicate conservatively.** Normalize only case/whitespace for exact term and alias deduplication. Link term entries to note IDs. Different concepts, populations, metrics, or conditions need different terms/claim keys even when wording is similar; no forced conceptual merge is allowed.
9. **Run the focused CLI.** Use the exact interface in [references/guide.md](references/guide.md). At minimum run:

   ```sh
   python /skills/weekly-skill/scripts/section_notes.py validate --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/validation.json
   python /skills/weekly-skill/scripts/section_notes.py export --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/notes.md
   python /skills/weekly-skill/scripts/section_notes.py search --source-text /app/work/paper.txt --notes-package /app/output/notes.json --output /app/output/search.json --query ""
   ```

   All three paths are explicit and must be distinct. The CLI uses only Python's standard library, writes only the requested output, and does not modify the installed Skill or notes package. An invalid export is a draft for repair, not a validated final note.
10. **Repair and read back.** Treat every validation error as a human-review item. Re-read the source for wrong quotes/pages/locators, missing or reordered sections, dropped numbers/units/conditions/limitations, duplicate or contradictory claims, and lost contract fields. Preserve honest extraction/coverage warnings instead of hiding them. Finally read the saved `/app/output/result.json`, `/app/output/notes.json`, `/app/output/notes.md`, and `/app/output/validation.json` back from disk, in chunks if needed. Inspect every requested section and every key evidence row; confirm that all original result fields, requested answers, sources, uncertainty, and change records survived. Finish with `success` only when evidence and coverage are closed; otherwise return a useful partial result with exact remaining gaps and human takeover locations.

## Output set

- `/app/output/result.json`: the actual case result in the original contract shape, including `case_id` and honest status/sources/uncertainty/change records as required.
- `/app/output/notes.json`: editable, searchable structured notes; its `result_fields` losslessly retains the result object.
- `/app/output/notes.md`: readable section-ordered notes with evidence, warnings, and source/coverage matrices.
- `/app/output/validation.json`: deterministic errors, warnings, source map, and field/section coverage.
- `/app/output/search.json`: deterministic reusable query results; use a task-relevant literal query instead of empty when useful.

The detailed schema, locator rules, exit codes, limitations, and a runnable synthetic example are in [references/guide.md](references/guide.md).
