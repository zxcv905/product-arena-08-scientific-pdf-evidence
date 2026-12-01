---
name: semantic-polish-guard
description: "Minimally polish supplied academic text while preserving meaning, numbers, units, citations, figure/table links, math, terminology, and claim strength, with exact-span rationales and a conservative Python guard. Use for requested academic editing of plain text, Markdown, or LaTeX; do not use for content Q&A that asks for explanation, summary, or assessment without rewriting."
---

# Semantic Polish Guard

Produce the edited prose and its audit trail; do **not** replace the task with generic writing advice. The Agent performs every language edit and makes the final semantic judgment. `scripts/semantic_guard.py` only checks protected surface markers and validates the ledger—it never rewrites text, and a clean report never proves semantic equivalence.

## Trigger boundary

Trigger when the user requests academic polishing, correction, or restrained rewriting and supplies text to edit. A nearby non-trigger is **content Q&A without rewriting**, such as “What does this result mean?” or “Is this conclusion supported?”; answer that question without silently polishing the passage. Also do not trigger merely because academic text is present.

## Required intake

1. Read the actual `/input/case.json`, `/input/task.md`, all referenced source materials, and the case's actual `output_contract`. Use supplied files—not a discipline label or filename—as the factual basis. Keep `case_id`, requested sections, language, output fields, and source identifiers.
2. Identify and follow the requested **target language, register, genre, audience, journal/style rules, and supplied glossary**. If any are absent or conflict, use the narrowest defensible interpretation and record the gap or conflict; do not invent requirements or terminology.
3. Save the requested original text verbatim under `/app/work` with a suitable `.txt`, `.md`, or `.tex` extension. Work only on the requested scope. Plain text, Markdown, and LaTeX are supported as conservative text; preserve their commands, environments, links, and math rather than flattening them.
4. Start `/app/work/revised.<ext>` as a copy of the original, start `/app/work/change-ledger.json`, and save an editable partial result early. Also create `/app/output/result.json` early with the actual `case_id`, an honest `partial` status, uncertainties/material gaps, change records, and **every original `output_contract` field with its original field name and expected type**. Unprocessed sections remain verbatim and are identified as unprocessed. Update these artifacts incrementally after each section.

## Minimal editing procedure

1. Read a whole paragraph for context, then edit one sentence or narrow span at a time. Correct actual grammar, syntax, spelling, punctuation, collocation, terminology, clarity, conciseness, or register problems. Prefer the smallest sufficient intervention; do not perform wholesale paraphrase merely to sound different.
2. Preserve the author's meaning and scope, including negation and its scope, conditions, quantifiers, uncertainty, hedges, causal versus correlational language, modality, and claim strength. Preserve numbers, numeric precision, units, citations and citation numbering, DOI strings, figure/table references and links, math, labels, and source attribution. Do not add facts, citations, results, or claims absent from the materials.
3. Apply the supplied glossary consistently across all requested sections. Resolve allowed variants to the preferred form without changing the concept; flag internal glossary conflicts or ambiguous mappings for review. Check terminology drift after all edits.
4. Check first-use abbreviations in the delivered text: use the requested language/style convention, normally `expanded term (ABBR)` at first occurrence and the consistent abbreviation thereafter, unless the source or style explicitly defines another convention. Do not invent an expansion; mark an unknown or conflicting expansion as unresolved. Recheck repeated abbreviations and symbols.
5. For **every modified sentence or span**, add one ledger change with a unique `id`, exact unique `original` substring, exact unique `revised` substring, a `type`, and a specific `reason` explaining the linguistic correction. Use enough context to make each substring unique; for a pure insertion/deletion, include an unchanged anchor in both spans. Do not list unchanged sentences as edits. See [references/guide.md](references/guide.md) for the schema.
6. Put each unresolved semantic, terminology, numeric-formatting, source, or scope question in `unresolved_reviews` with exact before/after spans and a concrete reason. Never hide an unresolved issue by deleting its review entry or calling the result complete.

## Guard and final read-back

Run the standard-library guard with explicit paths (an optional glossary is shown only when one was supplied):

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.md --revised /app/work/revised.md --ledger /app/work/change-ledger.json --glossary /app/work/glossary.json --output /app/work/semantic-guard-report.json
```

Omit `--glossary` when no usable glossary was supplied. The paths may have other extensions and must point to the actual files. The command is independent of the current directory and needs no installation or network.

- Exit `0`: mechanical checks found no review item. This is **not** a semantic-equivalence proof.
- Exit `2`: read each finding and unresolved review in context, make any justified minimal edit, update the ledger, and rerun. Numeric formatting differences intentionally remain review items.
- Exit `1`: correct the path, UTF-8/JSON input, or ledger/glossary schema using the diagnostic; do not describe the guard as passed.

After the guard, reread complete original and revised texts side by side, including unchanged surrounding clauses. Confirm every requested section and output field, source/figure link, terminology choice, first-use abbreviation, and unresolved finding. The script does not replace this read-back and does not establish complete ledger coverage.

## Delivery

Deliver the **full requested polished text**, not only excerpts or advice, in the editable format and location required by the case. Include the sentence/span-level change list, terminology consistency and first-use-abbreviation checks, fact/source mapping for key claims and data, unresolved semantic reviews, material gaps, and honest status. A partial result must say exactly what remains unprocessed or unconfirmed.

Finalize `/app/output/result.json` with `case_id`, the main result, evidence/source locations, change records, status, and uncertainty while retaining **all original `output_contract` fields**. Do not drop, rename, or replace required fields with this Skill's own schema. Keep the guard report as supporting evidence rather than substituting it for the requested prose. Mark any illustrative example as synthetic; never supply official answers or claim unrun checks.
