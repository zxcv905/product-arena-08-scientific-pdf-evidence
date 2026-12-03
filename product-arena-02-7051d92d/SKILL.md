---
name: semantic-polish-guard
description: "Minimally polish supplied academic text while preserving meaning, numbers, units, citations, figure/table links, math, terminology, and claim strength, with complete exact-span rationales and conservative Python checks. Use for requested academic editing of plain text, Markdown, or LaTeX; do not use for content Q&A that asks for explanation, summary, or assessment without rewriting."
---

# Semantic Polish Guard

Produce the **complete edited prose and its audit trail**, never generic writing advice in place of the task. The Agent performs every language edit and makes the final semantic and register judgments. `scripts/semantic_guard.py` checks exact ledger coverage, protected surface markers, explicitly supplied terminology/abbreviation rules, and delivery structure. It never rewrites text; even exit `0` never proves semantic equivalence, factual accuracy, grammatical completeness, minimality, or register quality.

## Trigger boundary

Trigger when the user requests academic polishing, correction, or restrained rewriting and supplies text to edit. A nearby non-trigger is **content Q&A without rewriting**, such as “What does this result mean?” or “Is this conclusion supported?”; answer that question without silently polishing the passage. Do not trigger merely because academic text is present.

## Required intake and early artifacts

1. Read the actual `/input/case.json`, `/input/task.md`, every referenced source, and the case's actual `output_contract`. Use the files—not a discipline label or filename—as the factual basis. Retain the actual `case_id`, requested sections, language, output fields, and source identifiers.
2. Write a short editing profile under `/app/work` recording the requested **target language, genre, audience, register, section-specific conventions, journal/style rules, and supplied glossary**, with the task/source location supporting each. Apply that profile rather than a generic “more academic” style. If it is absent, ambiguous, or conflicts internally, use the narrowest defensible interpretation and record the gap or conflict; do not invent requirements, expansions, or terminology.
3. Save the requested source text verbatim as `/app/work/original.<ext>` and copy it to `/app/work/revised.<ext>`. Work only on the requested scope. Treat plain text, Markdown, and LaTeX conservatively; preserve commands, environments, links, labels, and math.
4. Start `/app/work/change-ledger.json` immediately. Also create `/app/output/revised.<ext>`, `/app/output/change-ledger.json`, and `/app/output/result.json` early and synchronize them after every section. The output copies must remain editable and byte-identical to the current working revised text and ledger.
5. In the early `result.json`, retain the actual `case_id` and **every original `output_contract` field under its original name and explicit type**. Also include `status: "partial"`, `uncertainty`, substantive material gaps/unprocessed sections as applicable, and `editable_outputs` entries with roles `polished_text` and `change_ledger`. Unprocessed requested text remains verbatim and is explicitly identified; never relabel a partial draft complete. See [references/guide.md](references/guide.md) for the synthetic schema examples.

## Minimal editing and complete records

1. Read each whole paragraph for context, then edit one sentence at a time. Process every requested paragraph, including later sections; do not return only the strongest excerpts. Correct actual grammar, syntax, spelling, punctuation, collocation, terminology, clarity, conciseness, or register problems. Prefer the smallest sufficient intervention and retain wording that is already correct. Do not paraphrase wholesale merely to sound different.
2. Preserve the author's meaning and scope: negation and its attachment, conditions, quantifiers, uncertainty, hedges, causal versus correlational language, modality, co-reference, and claim strength. Preserve facts, source attribution, numbers and precision, units, citations and numbering, DOI strings, figure/table references and links, math, and labels. Never add unsupported facts, citations, results, or claims.
3. For **every modified sentence**, add one change with a unique `id`, exact unique full-sentence `original` and `revised` spans, a supported `type`, and a sentence-specific linguistic `reason`. Use a paragraph-level pair only for a genuine split, merge, reorder, or paragraph-wide consistency correction. A narrow span is acceptable when a full sentence would be ambiguous, but it must contain an unchanged anchor for pure insertion/deletion.
4. Change pairs must be non-overlapping and occur in the same document order in both texts; use one enclosing paragraph record for reordering. Every character difference must lie inside a declared pair. Do not add no-op/unchanged sentences as edits. The guard reconstructs the unchanged gaps to catch undocumented extra edits, but complete diff coverage still does not prove semantic equivalence or minimality.
5. Apply the supplied glossary throughout all requested sections. Resolve variants to the preferred or an explicitly accepted form without changing the concept; review mixed variants and flag internal conflicts or ambiguous mappings. Record a terminology audit by concept rather than checking only the first paragraph.
6. Configure first-use abbreviation checks only for expansions actually supplied or unambiguously defined in the case materials. Follow the requested convention: `expanded term (ABBR)` (`expanded_first`) or `ABBR (expanded term)` (`abbreviation_first`). Check the actual first abbreviation occurrence, subsequent consistent use, and duplicate/conflicting definitions. Unknown or conflicting expansions remain unresolved; never invent one.
7. Make register edits for the stated genre and audience, using type `register` and a concrete reason (for example, remove promotion-like wording in a journal abstract). Do not confuse a more assertive or promotional claim with better academic style.
8. Put every unresolved semantic, terminology, abbreviation, numeric-formatting, source, scope, or register question in `unresolved_reviews` with exact before/after spans and a concrete reason. Never hide an unresolved issue by deleting its review entry or calling the result complete.

## Independent read-back and guard

First reread the **complete** original and revised texts side by side, including unchanged surrounding clauses. Separately verify (a) language and target register, (b) every requested section and source/figure link, (c) terminology and first-use forms, and (d) negation scope, conditions, quantifiers, causal strength, modality, co-reference, and factual/source fidelity. Record remaining uncertainties. This human/Agent read-back is indispensable: lexical checks cannot perform it.

Then synchronize the editable output copies and run the standard-library guard with explicit paths. The official-mode invocation is:

```bash
python /skills/weekly-skill/scripts/semantic_guard.py --original /app/work/original.md --revised /app/work/revised.md --ledger /app/work/change-ledger.json --case /input/case.json --result /app/output/result.json --output /app/work/semantic-guard-report.json
```

When a usable glossary/abbreviation configuration was supplied or derived only from explicit case definitions, add `--glossary /app/work/glossary.json`. Extensions may differ; paths must identify the actual files. The command is independent of the current directory and needs no installation or network.

- Exit `0`: the implemented mechanical and structural checks found no review item. This is **not** a semantic-equivalence, writing-quality, source-accuracy, or official-case completeness proof.
- Exit `2`: read each itemized finding and unresolved review in context. Restore protected content, repair terminology/first-use or delivery structure, add missing change records, make only justified edits, synchronize outputs, and rerun. Numeric-format differences intentionally remain review items.
- Exit `1`: correct the invocation, paths, UTF-8/JSON input, contract representation, or ledger/glossary schema using the diagnostic; do not describe the guard as passed.

## Delivery

Deliver the **full requested polished text**, not only a path, summary, excerpts, or advice, in the main-result field and editable format required by the case. Deliver `/app/output/revised.<ext>` and `/app/output/change-ledger.json`, plus any requested bilingual, terminology, source-map, or structured artifacts. Include sentence/paragraph-level original/revised/type/reason records, terminology and first-use audits, fact/source locations for key claims and data, unresolved reviews, material gaps, status, and uncertainty.

Finalize `/app/output/result.json` with all original `output_contract` fields and `case_id`; do not drop, rename, or replace them with this Skill's own fields. Keep `editable_outputs` synchronized. An explicit `status.enum` or `status.const` in the actual contract governs allowed values exactly. Without such a constraint, use the contract-compatible success marker (`complete`, `completed`, or `success`) only when every requested section is processed and no unresolved review remains; use `partial` or `failed` honestly, retain usable editable artifacts, and state exactly what remains unprocessed or unconfirmed. If no edit is justified, still deliver the complete text with an empty change list and a clear no-change note. Keep the guard report as supporting evidence, never as a substitute for prose. Mark examples synthetic; never supply prepared official answers, claim unrun checks, or invent scores.
