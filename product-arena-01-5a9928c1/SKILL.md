---
name: bilingual-translation-guard
description: Use for glossary-constrained long scientific-document translation into a requested target language with exact paragraph/segment alignment, editable bilingual output, and translation QA on an actual case, task, and extracted UTF-8 material; nearby non-trigger — do not use for an isolated casual translation without alignment/QA, a stand-alone PDF OCR request, or automatic machine-translation service calls.
---

# Bilingual Translation Guard

Translate the scientific material as the Agent; the bundled CLI only segments, validates, and exports. It never calls machine translation and never decides semantic equivalence.

## Required inputs and boundary

- Locate and read the **actual** `case.json`, `task.md`, question, and all referenced materials. Use platform paths such as `/input/case.json` and `/input/task.md` when present, not filenames or domain labels as substitutes for content.
- Establish the requested **target language** and **scope** (all, named section, or source-order range) before translating. Preserve the real `case_id` and every field in the original `output_contract`.
- Work on real extracted UTF-8 text. Preserve blank-line paragraph boundaries and every U+000C form feed. If the input is a PDF, use the available PDF text/render/OCR tools first; a scanned or image-only passage without a reliable text layer is a limitation, not text to invent.
- Include every requested title, abstract, body paragraph, caption, table head, formula and equation identifier, in-text citation, and requested reference entry. Do not silently omit repeated, short, heading, or non-prose blocks.
- Do not invoke this workflow for casual unaligned translation or OCR alone. Do not use external MT, network services, credentials, global installation, or prepared answers.

## Long-text incremental workflow

1. **Inspect and make an early partial deliverable.** Read the task and materials, record the requested language/scope and any extraction defects, and create `/app/work` and `/app/output` (or the user-designated equivalents). Follow the exact commands in [references/guide.md](references/guide.md). `segment` writes an editable package plus an honest `partial` result and bilingual Markdown immediately.
2. **Segment only once for a translation run.** Supply explicit source, package, glossary, result, Markdown, case, and task paths. Use the supplied glossary or create an Agent-built one before segmentation; an empty `entries` array is valid initially. The CLI uses blank lines only, retains exact source spans and SHA-256 hashes, assigns stable source-order IDs, and records section plus real form-feed physical-page locators. It does not merge paragraphs, repair columns, dehyphenate, or infer reading order.
3. **Translate in source-order batches, not by summary.** Read each segment with nearby previous/next source context. Carry forward the section, running summary, resolved anaphora, term decisions, and unresolved questions in `carried_context`; update the glossary file when a defensible new term decision is made. The Agent writes each `target_text` and `translation_rationale` itself. Never change protected source fields or recycle a translation for a repeated source segment.
4. **Keep one package record per requested source segment.** Preserve its position and ID. Set `status` honestly to `translated`, `partial`, `untranslated`, or `uncertain`; list unresolved items for every incomplete or uncertain segment. Complete `negation`, `scope`, `conditions`, `modality`, `anaphora`, and `causal_concessive` review objects, using `checked`, `not_applicable`, or `uncertain` with a useful note. A pending review is valid only while no draft target is present.
5. **Protect scientific content without forcing English labels.** Retain numbers, units, citation markers, DOIs, formulas, and figure/table/equation IDs. Translate labels such as “Figure” or “Table” when natural (for example, `图 1` and `表 2`); do not invent a requirement that their English surface remain. Apply the preferred glossary target whenever its source term occurs. An accepted alternative is allowed but produces a drift warning; no approved target produces a conflict. Do not make automatic substitutions or claim checks prove meaning equivalence.
6. **Export early and after each reviewed batch.** Run `validate`, correct alignment/token/glossary/review errors, then run `export`. Do not re-run `segment` over edited work. An honestly incomplete package validates with completion `partial`; it is still exportable for handoff. An invalid package is not exported as a successful result.
7. **Populate every original result field.** `result_fields` starts as an editable skeleton derived from `output_contract`; fill contract-specific fields according to the actual task instead of dropping or renaming them. `export` also supplies canonical `case_id`, `status`, `segments`, `sources`, `evidence`, `uncertainty`, `change_records`, `glossary`, and `qa`, and retains the verbatim `output_contract`. Put the final editable package and exports under `/app/output` when the platform requires it.
8. **Read back before finishing.** Reopen the package, `result.json`, and bilingual Markdown. Check source order, one-to-one coverage, section/page/span evidence, captions/table heads/formulas/references, all original result fields, and every unresolved item. Read back both source and target in context for negation, scope, conditions, modality, anaphora, and causal/concessive relations; surface checks alone are insufficient.

## Completion and honesty

Use `success` only when every requested segment is translated and reviewed, no global unresolved item remains, and validation has no errors. Otherwise keep `partial` and identify the exact handoff segment and reason. Distinguish missing material, unreadable extraction, untranslated content, uncertain meaning, and validation failure. Record substantive glossary/context/translation edits in `change_records`; do not fabricate runtimes, benchmark gains, source facts, or semantic equivalence.
