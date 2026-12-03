---
name: evidence-graph
description: Build and query an agent-populated two-paper literature knowledge graph with exact JATS paragraph evidence, conservative alias decisions, conflicts, and incremental IDs; use for evidence-bound entity relation extraction across papers, not for PDF page citation, image supplement or raw-data inference, automatic fact extraction, or summary-only requests.
---

# Evidence-bound literature graph

Use this Skill when the actual case asks to turn papers into an editable, queryable graph whose nodes and edges can be checked against the original paragraphs. **Nearby non-trigger:** do not use it for a summary without a graph, citation-page lookup, figure/pixel analysis, supplement/raw-data inference, or unsupervised co-occurrence extraction. The CLI indexes and checks; **the agent reads and populates the graph**.

## 1. Establish the real contract and save a partial result

1. Read the actual `/input/case.json` and `/input/task.md`, plus the case-supplied task and `output_contract`. Do not substitute the challenge overview or assume field names. Read `corpus-manifest.json`, `material.json`, `primary-material.json`, and `secondary-material.json` as actually supplied. Work only under `/app/work`; put deliverables under `/app/output`.
2. Before expensive processing, create `/app/output/result.json` with the actual `case_id` and **every field in the original `output_contract`**, retaining its field names, nesting, and expected types. Fill not-yet-done values with empty structures or honest `partial`/`not_reported` states as the contract permits. Include status, sources, uncertainty, errors, graph/query artifact paths, and change records when the contract has them; never drop an original field. Update this same file incrementally rather than waiting until the end.
3. Check that the manifest distinguishes two independent redistributable papers by DOI, authors, source hashes, and licenses. `material.json` indexes both; `primary-material.json` and `secondary-material.json` remain distinct. Root DOI/title/authors belong only to the first paper and must never be inherited by the second. If a file is missing, unreadable, ambiguous, or hash-mismatched, record the exact limitation and preserve the partial result instead of inventing content.

## 2. Index literal paragraphs and initialize once

Run with explicit paths (the installed script path is `/skills/weekly-skill/scripts/evidence_graph.py`):

```bash
python /skills/weekly-skill/scripts/evidence_graph.py init \
  --material /input/material.json \
  --graph /app/work/graph.json \
  --output /app/output
```

Read `/app/output/material-index.json` and then **read every indexed paragraph of both papers in full**, using each paper's own `source_id`, metadata, and paragraph objects. The indexer accepts only actual paragraph objects; it does not split prose or extract facts. Inspect the original JSON/source text where needed. `secondary-publisher.xml`, when supplied, is only for checking linearized inline formulas/subscripts against the secondary paper. Do not invent PDF pages: `paragraph_id` is an organizer/JATS paragraph identifier. Do not infer numbers from pixels, unavailable supplements, or raw clinical/experimental data.

`init` refuses to overwrite an existing graph. For an incremental update, edit the existing graph and retain a prior copy; never reinitialize and renumber it.

## 3. Read, structure, and bind evidence conservatively

Follow the complete schema and examples in [references/guide.md](references/guide.md). Use the `evidence` helper to create exact evidence objects, then manually edit `/app/work/graph.json`:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py evidence \
  --material /input/material.json \
  --output /app/work/evidence-a \
  --source-id SOURCE_ID_FROM_INDEX \
  --paragraph-id JATS_PARAGRAPH_ID \
  --quote 'EXACT_SHORT_VERBATIM_SUBSTRING' \
  --attribution author \
  --strength direct
```

For every substantive node and edge:

- Use a stable descriptive ID and declared type; keep labels close to the source wording and retain the exact short quote, `source_id`, `paragraph_id`, both hashes, evidence strength, and attribution. The quote must be an exact substring of that source paragraph, including linearized formula/subscript text.
- Set `attribution` to `author` only for the current authors' own methods/results/claims. Use `reviewed_report` for their description of other work and `uncertain` when attribution is unclear. Use `strength=direct` only when the quote itself supports the item; otherwise use `indirect` or `uncertain` and explain the gap. Co-occurrence is not a relation.
- Give each edge a declared predicate, existing endpoints, and `direction=subject_to_object`; reverse endpoints rather than silently reversing meaning. Attach applicable condition-node IDs. Preserve source-specific samples, model instances, datasets, conditions, metrics, and numeric results as distinct objects unless identity is explicitly supported. Never pool or combine numbers/conditions across papers.
- Record `not_reported`, source-internal conflicts, uncertain claims, missing material, and search limits in `gaps`/`conflicts`; do not turn absence of evidence into a scientific negative.

### Alias decisions and non-merges

Normalized spelling, shared aliases, and identical generic method/material terms are only **candidates**, never automatic merges. The CLI performs no alias merging. An accepted `alias_merges` record needs a rationale and direct evidence; a cross-paper merge must include evidence from every involved paper. Both original node IDs and their source-specific attributes remain in the graph. If samples, conditions, scopes, authors, values, or object identities conflict, keep separate nodes and add an `alias_non_merge` or other conflict record with evidence from the relevant sources. Do not force every alias to merge and do not treat multiple formats of one paper as cross-paper evidence.

## 4. Validate, execute real queries, and export

Validate after each meaningful edit:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py validate \
  --material /input/material.json \
  --graph /app/work/graph.json \
  --output /app/output
```

Create `/app/work/queries.json` using IDs actually present in the populated graph. Execute **at least three** queries, covering both papers and the case questions. Useful patterns are source-specific `neighbors`/`paths`, `evidence` lookup, and a genuine absent-term `search` or unresolved path. Empty and uncertain outcomes must remain visible rather than being replaced by guesses:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py query \
  --material /input/material.json \
  --graph /app/work/graph.json \
  --query /app/work/queries.json \
  --output /app/output
```

Retain each `/app/output/query-NN.json` and `query-results.json`. Every per-query file contains the original query, a result subgraph, exact supporting evidence, related merge/conflict records, status, and uncertainty. `query-results.json` reports whether at least three queries ran; fewer than three does not satisfy the case even if the CLI exits successfully.

Export the still-editable graph and a readable evidence ledger:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py export \
  --material /input/material.json \
  --graph /app/work/graph.json \
  --output /app/output
```

`export` writes both the editable `/app/output/graph.json` and the readable `/app/output/graph-export.json`; it never replaces the working graph or merges source-specific attributes.

For an incremental addition, preserve all prior IDs, edge directions, and evidence; append additions/merges/conflicts/change records, then also run:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py validate \
  --material /input/material.json \
  --graph /app/work/graph.json \
  --previous-graph /app/work/graph.previous.json \
  --output /app/output
```

## 5. Finalize the actual result without hiding limits

Update every original `output_contract` field in `/app/output/result.json`, including `case_id`, status, structured graph/results, sources/evidence, uncertainties/gaps/conflicts, executed-query artifacts, and change records as required by that contract. Include both papers in the same graph and verify both occur in substantive evidence. Link `graph.json`, `graph-export.json`, `validation.json`, `material-index.json`, and all query result files using the actual output conventions.

After updating the result, run the small non-rewriting closure check:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py check-result \
  --case /input/case.json \
  --result /app/output/result.json \
  --query-summary /app/output/query-results.json \
  --output /app/output
```

`check-result` reads the actual case and result, recursively checks original `properties`/`fields` nesting and types, requires the exact `case_id`, and requires explicit remaining limits for `partial`. `--query-summary` is optional; when supplied, the command only checks the saved summary's at-least-three-queries declaration and that every declared result file exists and parses. It **does not rerun queries, add hash bindings, rewrite the result, or generate scientific answers**. It writes only `/app/output/result-check.json`; inspect and repair the actual work yourself. Passing is mechanical closure, not proof of scientific correctness or complete reading.

Before finishing, check: no secondary metadata came from the root; no PDF page was invented; every substantive node/edge passes exact source/paragraph/quote/hash validation; author statements are distinguished from reviewed reports; no generic alias was auto-merged; conditions and numbers were not pooled; at least three queries actually executed and returned evidence-bearing files, including honest empty/uncertain outcomes where applicable; and any partial result says exactly what remains unread, unreported, unresolved, or failed. GraphML is not required and is intentionally not claimed.
