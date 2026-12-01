---
name: intro-related-evidence
description: "Use when asked to draft, revise, or audit an introduction and related-work section with traceable claims, including 写引言、整理相关工作、补引用、核对贡献. Do not use for bibliography-only cleanup, generic paper summarization, or citation-format conversion without introduction or related-work writing."
---

# Evidence-bound introduction and related work

Build the prose and its argument map together. The map is an editable audit layer, not a substitute for the requested manuscript.

## Runtime contract: do this before drafting

1. Read the **actual** `/input/case.json`, the actual supplied `task.md` (normally `/input/task.md`), and the actual `output_contract` in `case.json`. Do not infer requirements from a discipline label or filename. Extract `case_id`, audience, language, genre, length, citation style, required artifacts, and every original result field. If a required input is absent or unreadable, record that fact rather than inventing it.
2. Work under `/app/work`; put actual editable deliverables and `result.json` under `/app/output`. Use actual absolute paths. Preserve `case_id` and **all original `output_contract` fields exactly as required**; add honest status, sources, uncertainty, and change records without dropping or renaming contract fields.
3. Inventory and read the actual supplied papers, fact sheets, draft text, tables, and figure captions. Read the relevant passages, not only titles or abstracts. PDFs may be staged as UTF-8 text with an available local `pdftotext`; retain form feeds for page checks. If extraction fails, use an available local reading/rendering route or mark the affected claims unresolved. Never use network access, credentials, global installation, or an assumed answer layer.
4. Save an honest partial manuscript and map early, then improve them incrementally. A partial result must name missing sections and unresolved evidence. Do not wait for a polished final response before creating editable output.

## Evidence-first workflow

1. Initialize an empty map with `scripts/evidence_cli.py init`; it contains no paper prose or official answer. Follow the exact CLI and schema in [references/guide.md](references/guide.md).
2. While reading, add evidence records with an exact relative `source_path`, one-based `line`, optional form-feed `page`, verbatim single-line `quote`, and SHA-256 of that quote. Use separate records for separate lines. Do not reconstruct a quotation from memory.
3. Build the argument before polishing sentences:
   - **Background:** connect field context to a concrete problem and technical constraint. Support factual and numerical statements with source evidence; avoid generic importance claims.
   - **Related work:** group works by problem, method, or technical route. For each route compare at least two works on shared dimensions such as problem setting, assumptions, data, evaluation, and trade-offs. Record cited limitations as claims grounded in the authors' actual text; do not turn a paper-by-paper summary into a route.
   - **Research gap:** list supported premise claims, then label the conclusion `author_inference`. Distinguish what sources explicitly report from what this manuscript infers. A missing feature in one paper is not automatically a field-wide gap.
   - **Contributions:** link every contribution to own-work method evidence and relevant figure or result evidence, and link it back to the gap it addresses. Do not claim an experiment, number, figure, or capability absent from the supplied own-work material.
4. Draft complete, coherent **introduction + related-work prose** with background, synthesized routes, gap, and contributions that flow into one another. Put citations on the specific claims they support. Keep any task-requested language, length, sectioning, and reference style. The map and validation JSON supplement, never replace, this prose.
5. Give every claim an exact `draft_anchor` copied from the current manuscript. Keep BibTeX keys unchanged unless the supplied task requires a documented correction. Scan both Markdown and LaTeX drafts when both are used.
6. Do not use `novel`, `first`, `best`, `state-of-the-art`, `首次`, `首创`, or `最优` without direct, scoped evidence. Author inference alone cannot establish priority or superiority. Remove, narrow, or explicitly mark unresolved overclaims.
7. Run `scan`, then `validate`, from any working directory using absolute paths. Fix missing evidence, stale anchors, unknown citations, route/gap/contribution mismatches, and incomplete sections; rerun after edits. Never silence a finding by changing `support_status` to `supported` without the required evidence.

## Interpretation and honest completion

- `source_reported` means the quotation explicitly supports the bounded paraphrase; `author_inference` means the argument follows from identified premises; `own_work` means the supplied manuscript itself provides the method/figure/result anchor.
- `unsupported` and `needs_review` are useful editable states, not facts to hide. Distinguish missing material, conflicting material, unreadable extraction, and execution failure in the result's uncertainty/change records.
- The validator checks structure, exact strings, hashes, paths, citation-key presence, and cross-references. It **does not judge scientific truth, quotation sufficiency, route quality, novelty, or whether a paraphrase is fair**. Manually reread every cited passage and the final prose after a passing run.
- If sources or BibTeX are missing, deliver the best honest partial editable output permitted by the actual contract and identify what could not be checked. Do not fabricate quotations, metadata, results, novelty, runtime state, scores, or confirmations.

## Final self-check

- The requested manuscript is complete, coherent, editable, and citation-specific, or is explicitly marked partial with exact limits.
- All four sections are present and mutually aligned; related work compares routes on common dimensions rather than listing papers.
- Every source claim returns to a real quote and BibTeX key; every gap has premises and an author-inference label; every contribution resolves to actual method and figure/result anchors.
- The final draft has no stale anchor, unknown citation, unmapped citation, unsupported assertion, or unacknowledged incomplete section.
- `/app/output/result.json` retains the actual case id and every original output field, with truthful status, source locations, uncertainty, and changes. Any additionally required editable Office, slide, or diagram artifact has the contract-required rendered preview.
