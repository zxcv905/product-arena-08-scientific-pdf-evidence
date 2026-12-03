---
name: evidence-graph
description: Build and query an agent-populated two-paper literature knowledge graph with source-scoped nodes/edges, exact JATS paragraph evidence, conservative alias decisions, graph-bound queries, append-only updates, and original-result-contract checks; use for evidence-bound entity relation extraction across papers, not for PDF page citation, image supplement or raw-data inference, automatic fact extraction, or summary-only requests.
---

# Evidence-bound literature graph

Use this Skill when the actual case asks to turn two independent papers into an editable, queryable graph whose nodes and edges can be checked against original paragraphs. **Nearby non-trigger:** do not use it for a summary without a graph, citation-page lookup, figure/pixel analysis, supplement/raw-data inference, or unsupervised co-occurrence extraction. The CLI indexes, patches, validates, queries, and checks delivery; **the agent reads the papers and supplies the scientific records**. It never auto-extracts facts or infers alias identity.

## 1. Read the real case and create an honest partial result

1. Read the actual `/input/case.json` and `/input/task.md`, including the case task and `output_contract`. Do not substitute the challenge overview or assume field names. Read `corpus-manifest.json`, `material.json`, `primary-material.json`, and `secondary-material.json` as supplied. Work under `/app/work`; deliver under `/app/output`.
2. Before expensive processing, run (installed script path shown):

   ```bash
   python /skills/weekly-skill/scripts/evidence_graph.py init-result \
     --case /input/case.json --output /app/output
   ```

   This creates `/app/output/result.json` and `contract-report.json` without overwriting an existing result. It retains every recognized original contract field, its nesting, and its expected container/scalar type; numeric placeholders remain `null` rather than invented zeroes. The initial status is `partial`. If the contract is missing/unsupported, the command writes an honest minimal partial plus errors and exits nonzero. Fill contract-specific fields from actual graph/query artifacts later; never drop or rename them.
3. Verify that the manifest distinguishes two independent redistributable papers by DOI, authors, source hashes, and licenses. `material.json` indexes both, while primary and secondary source objects remain distinct. Root DOI/title/authors belong only to the first paper. Missing, unreadable, ambiguous, or hash-mismatched material must remain a stated limitation, not fabricated content.

## 2. Index literal paragraphs once

```bash
python /skills/weekly-skill/scripts/evidence_graph.py init \
  --material /input/material.json \
  --graph /app/work/graph.00.json \
  --output /app/output
```

Read `/app/output/material-index.json`, then **read every indexed paragraph of both papers in full**, using each paper's own `source_id`, metadata, and paragraph objects. Inspect original JSON/source text when needed. `secondary-publisher.xml`, when supplied, is only for checking linearized inline formulas/subscripts in the secondary paper. `paragraph_id` is an organizer/JATS position, **not a PDF page**; this package has no PDF pages. Never infer numbers from pixels, unavailable supplements, or raw clinical/experimental data.

`init` refuses to overwrite a graph and `init-status.json` records its SHA-256. Keep versioned snapshots for all increments.

## 3. Populate through a source-scoped patch

Follow [references/guide.md](references/guide.md). Create `/app/work/population.patch.json` containing `base_graph_sha256` copied from `init-status.json` and additions under `nodes`, `edges`, `alias_merges`, `conflicts`, `gaps`, and optionally `change_log`. Then run:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py apply \
  --material /input/material.json \
  --previous-graph /app/work/graph.00.json \
  --graph /app/work/graph.01.json \
  --patch /app/work/population.patch.json \
  --output /app/output
```

`apply` never overwrites the base or an existing target. It fills `paragraph_sha256` and `quote_sha256` from exact evidence substrings, rejects incorrect supplied hashes, validates the whole prospective graph, and writes the target only on success. `apply-status.json` and `validation.json` expose failures and added IDs. A stale base hash, duplicate ID, missing scope, invalid evidence, or invalid relation leaves no target graph.

For every substantive node and edge:

- Use stable descriptive IDs and declared types/predicates. Keep labels close to source wording. Set an explicit single `source_id`; every evidence item, endpoint, and condition on that node/edge must belong to that same paper. Evidence contains only `source_id`, `paragraph_id`, exact short `quote`, both hashes (the patch may omit hashes), `attribution`, and `strength`. Extra `page`/PDF-page fields are rejected.
- Use `attribution=author` only for the current authors' own methods/results/claims, `reviewed_report` for descriptions of other work, and `uncertain` when unclear. `strength=direct` only when the quote itself supports the structured item. Co-occurrence is not a relation.
- Store directed edges as `direction=subject_to_object`; reverse endpoints for a reverse claim. Attach applicable same-source condition-node IDs. Keep samples, model instances, datasets, conditions, metrics, and numeric results source-specific. **Never pool conditions, samples, or numbers across papers.** Put unresolved cross-paper comparisons in query output or conflict records, not synthetic edges.
- Record `not_reported`, source-internal conflicts, uncertainty, missing material, and search scope in `gaps`/`conflicts`. Absence from the graph is not a scientific negative.

### Scoped alias decisions and non-merges

Normalized spelling, shared aliases, and identical generic terms are only candidates. Every merge/conflict has explicit `source_ids` matching all involved nodes/edges, and evidence must cover every involved source. Every alias-merge evidence item must be `direct`; otherwise record an unresolved conflict/non-merge. A cross-paper merge needs direct evidence from every paper, not merely one quote from each containing a generic shared word.

The alias node retains its ID, attributes, and evidence and has `merged_into` set to the canonical ID. `apply` can set that pointer for a newly added merge. Both nodes remain separate records; no attributes, conditions, or values are concatenated. Add `alias_non_merge`, `value_conflict`, `claim_conflict`, or `condition_conflict` when identity or values are not established. Accepted merges that contradict a non-merge fail validation. Multiple formats of one paper are not cross-paper evidence.

The standalone `evidence` helper remains available for checking one exact item, but batch `apply` is the normal population path.

## 4. Validate and execute real, graph-bound queries

```bash
python /skills/weekly-skill/scripts/evidence_graph.py validate \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --output /app/output
```

Create `/app/work/queries.json` using IDs actually present in the populated graph, then run:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py query \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --query /app/work/queries.json \
  --output /app/output
```

Execute **at least three** meaningful queries answering the actual case. At least two must return substantive node/edge evidence, and positive query evidence must cover both papers. Useful patterns are source-specific `neighbors`/`paths`, `evidence` lookup, and one genuine absent-term `search` or unresolved path. A negative probe may remain `empty`; it does not replace positive queries or prove scientific absence.

Retain `query-results.json` and every `query-NN.json`. Each result has the original query, result subgraph, exact evidence, condition-node context, related merge/conflict records plus `decision_evidence`, status, and uncertainty. The summary binds the exact graph bytes, material hash, query file, and each result file by SHA-256. `case_query_requirements_met` must be true before finalization. Any graph edit requires rerunning queries; `finalize` rejects stale bindings.

## 5. Apply increments without rewriting history

To add the second paper's records, new evidence-backed relations, gaps, or an identity decision, copy neither IDs nor values into a pooled record. Create a new patch whose `base_graph_sha256` is the current graph file hash and run `apply` with that current graph as `--previous-graph` and a new target path. Prior nodes, edges, declarations, sources, alias/conflict/gap records, directions, conditions, and change history are preserved. Prior evidence is append-only; labels, attributes, types, scopes, and relation identity cannot be silently rewritten. Every changed state needs an appended change record (`apply` adds one deterministically).

The only permitted in-place identity annotation is a newly accepted merge setting a previously absent `merged_into`; it still needs full scoped direct evidence. For corrections that change meaning, add a new source-specific record and a conflict/change record. `apply` supports additions to the fixed two-paper corpus; it does not silently substitute a different corpus or material hash.

For a manually edited increment, `validate --previous-graph` performs the same preservation checks. Save partial deliverables before attempting risky changes.

## 6. Populate the original result and finalize

Update `/app/output/result.json` in place. Preserve the actual `case_id` and every original `output_contract` field/nesting/type. Populate contract-specific answer/graph/query fields from the real artifacts, retain honest `partial` status when appropriate, and state exactly what is unread, unreported, unresolved, or failed. Then run:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py finalize \
  --case /input/case.json \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --result /app/output/result.json \
  --query-summary /app/output/query-results.json \
  --output /app/output
```

`finalize` requires valid nonempty source-scoped nodes/edges, both-paper substantive and query coverage, three bound query results, and exact original contract fields/types. It writes `validation.json`, `material-index.json`, editable `graph.json`, readable `graph-export.json`, `export-status.json`, `finalization.json`, and artifact hashes. Standard `sources`, `artifacts`, and `change_records` metadata are refreshed from actual files. A failure writes `finalization.json` but leaves the partial result unchanged. A finalized `partial` result remains explicit; it is not promoted to success.

Standalone `export` is still available before finalization. GraphML is intentionally not claimed. Before finishing, verify that secondary metadata did not inherit root metadata, no PDF page was invented, every substantive item has exact source/paragraph/quote/hash evidence, reviewed reports are not author results, generic aliases were not auto-merged, no cross-paper conditions/numbers were pooled, and all delivered limitations are true.
