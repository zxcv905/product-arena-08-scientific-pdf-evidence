# Evidence Graph CLI guide

This guide describes `scripts/evidence_graph.py`, CLI workflow version `2.0` (backward-compatible graph schema `1.0`). The implementation uses only the Python 3.10+ standard library. It does not install packages, access a network, use credentials, extract facts, or infer alias identity. All scientific structuring is performed by the agent after reading the sources.

## 1. Invocation and files

Use the installed path `/skills/weekly-skill/scripts/evidence_graph.py`; in a working copy, replace it with the absolute path to this Skill's script. Every command takes explicit input and output paths, so the current working directory is irrelevant.

```bash
python /skills/weekly-skill/scripts/evidence_graph.py init-result \
  --case /input/case.json \
  --output /app/output

python /skills/weekly-skill/scripts/evidence_graph.py init \
  --material /input/material.json \
  --graph /app/work/graph.00.json \
  --output /app/output

python /skills/weekly-skill/scripts/evidence_graph.py apply \
  --material /input/material.json \
  --previous-graph /app/work/graph.00.json \
  --graph /app/work/graph.01.json \
  --patch /app/work/population.patch.json \
  --output /app/output

python /skills/weekly-skill/scripts/evidence_graph.py validate \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --output /app/output

python /skills/weekly-skill/scripts/evidence_graph.py query \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --query /app/work/queries.json \
  --output /app/output

python /skills/weekly-skill/scripts/evidence_graph.py finalize \
  --case /input/case.json \
  --material /input/material.json \
  --graph /app/work/graph.01.json \
  --result /app/output/result.json \
  --query-summary /app/output/query-results.json \
  --output /app/output
```

All paths may be absolute or relative, but absolute paths are recommended. `--material` is the actual supplied `material.json`; `--graph` is the editable graph; `--query` is a JSON list of queries; `--output` is a directory created as needed. `init-result` writes a non-overwriting partial `result.json` and `contract-report.json`. `init` writes `material-index.json`, `init-status.json` (including the base graph SHA-256), and the new graph. `apply` writes `apply-status.json`, `validation.json`, and a new graph only after successful validation. `validate` writes `validation.json`. `query` writes `query-results.json` and one hash-bound `query-NN.json` per query. `export` writes `graph-export.json`, `export-status.json`, and a delivery copy at `output/graph.json`. `finalize` rechecks the original result contract and current graph/query hashes, exports the same artifacts, and writes `finalization.json`.

`init`, `init-result`, and each `apply` target never overwrite existing files. Malformed JSON and file failures are reported rather than replaced with empty inputs. An unsuccessful finalization preserves the agent's partial `result.json`.

## 2. Accepted material structures and conservative indexing

The loader first follows existing JSON file references in `material.json`, then checks the same directory for `primary-material.json` and `secondary-material.json`. Reference keys are `path`, `file`, `file_path`, `filename`, `material_path`, or `material_file`. Relative references resolve against `material.json`. A descriptor can carry its own `source_id`, `role`, DOI, title, and authors. The two standard sidecar filenames also establish primary/secondary roles.

A source file can directly contain paragraph arrays:

```json
{
  "source_id": "synthetic-a",
  "doi": "10.0000/synthetic-a",
  "title": "Synthetic paper A",
  "authors": ["A. Example"],
  "paragraphs": [
    {"paragraph_id": "a-p1", "text": "Sample A was analyzed with Method M."}
  ]
}
```

Paragraph objects are recognized only when they contain literal text and either:

- `paragraph_id` or `jats_paragraph_id`; or
- `id` while the object is inside a `paragraphs`, `body_paragraphs`, `jats_paragraphs`, or `paragraph_objects` collection.

Accepted literal text keys are `text`, `paragraph_text`, `plain_text`, `text_content`, or string-valued `content`. Nested markup is not converted, strings are not split into paragraphs, and missing IDs are not generated. Repeated copies of the same source/paragraph/text are deduplicated; conflicting text for the same source and paragraph ID fails validation. Unsupported layouts fail honestly and require inspection, not fabricated paragraph objects.

Source IDs come from the source file or its specific index descriptor. As a fallback, the standard primary/secondary role becomes `primary`/`secondary`. Root `source_id`, DOI, title, and authors can supplement the **primary only**. They are never used as secondary metadata. Primary and secondary cannot silently resolve to one source ID. Exactly two sources with literal paragraphs are required; sources with the same normalized DOI are rejected as duplicate-format evidence rather than treated as independent papers.

If `corpus-manifest.json` is beside `material.json`, its records are matched only by exact `source_id`, normalized exact DOI, or an explicit matching file path. The index preserves recognized manifest DOI, authors, license, and hash declarations. Explicit SHA-256 file declarations are checked when their target resolves; missing targets and unknown hash semantics remain `unverified`, and a verified mismatch fails. Missing/unmatched manifest fields are warnings, not invented licenses or authors.

Each `material-index.json` paragraph contains:

```json
{
  "source_id": "synthetic-a",
  "paragraph_id": "a-p1",
  "text": "Sample A was analyzed with Method M.",
  "paragraph_sha256": "SHA256_OF_EXACT_UTF8_TEXT",
  "file": "/absolute/source/path.json",
  "json_path": "$.paragraphs[0]"
}
```

The `paragraph_index_sha256` binds a graph to the exact ordered source-ID/paragraph-ID/text set. These identifiers are organizer/JATS positions, **not PDF pages**.

## 3. Evidence objects

Every substantive node and edge requires a non-empty `evidence` list. Alias merges and conflicts also require evidence. Each item has exactly these seven fields (no `page`, `pdf_page`, or other location field):

| Field | Requirement |
|---|---|
| `source_id` | One exact source ID in the material index. |
| `paragraph_id` | An actual paragraph ID paired with that source. |
| `quote` | One non-empty, verbatim substring of that exact paragraph, at most 500 Unicode characters. No whitespace normalization is used for containment or hashing. |
| `paragraph_sha256` | The indexed SHA-256 of the full exact paragraph text. |
| `quote_sha256` | Lowercase hexadecimal SHA-256 of the exact UTF-8 quote. |
| `attribution` | `author`, `reviewed_report`, or `uncertain`. |
| `strength` | `direct`, `indirect`, or `uncertain`. |

Create an item without hand-calculating hashes:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py evidence \
  --material /input/material.json \
  --output /app/work/evidence-a-p1 \
  --source-id synthetic-a \
  --paragraph-id a-p1 \
  --quote 'Sample A was analyzed with Method M.' \
  --attribution author \
  --strength direct
```

This writes `/app/work/evidence-a-p1/evidence-item.json`. It exits nonzero if the source/paragraph pair is wrong or the quote is not exact. In an `apply` patch, the two hash fields may be omitted; the command computes them and rejects any supplied mismatch. `author` means the current paper authors' own work or claim. `reviewed_report` means a statement about other work; it must not be promoted to a current-paper result. `direct` means the quote itself supports the structured item, not merely that the terms co-occur. Use `indirect`/`uncertain` plus a gap or conflict when qualification is necessary. Alias merges are stricter: all their evidence must be `direct`.

## 4. Editable graph schema

The graph root is:

```json
{
  "schema_version": "1.0",
  "graph_id": "evidence-graph",
  "material": {
    "path": "/input/material.json",
    "sha256": "HASH_WRITTEN_BY_INIT",
    "paragraph_index_sha256": "HASH_WRITTEN_BY_INIT"
  },
  "sources": [],
  "node_types": {},
  "predicates": {},
  "nodes": [],
  "edges": [],
  "alias_merges": [],
  "conflicts": [],
  "gaps": [],
  "change_log": []
}
```

`init` fills `material`, `sources`, `node_types`, `predicates`, and an `h:init` change record. Do not replace those source records with root-level metadata. Node and edge lists start empty.

### Stable IDs and declarations

Record IDs match `kind:slug`, where the slug starts with a lowercase letter or digit and contains only lowercase letters, digits, `.`, `_`, `:`, or `-`, with at most 128 characters after the prefix. Prefixes are `n` (node), `e` (edge), `m` (alias merge), `c` (conflict), `g` (gap), and `h` (change). IDs must be unique across all record collections. Use descriptive source-qualified IDs such as `n:paper-a:sample-a`, not array positions.

`node_types` maps lowercase snake_case names to nonempty definitions. Defaults are `researcher`, `material`, `method`, `task`, `metric`, `conclusion`, `sample`, `model`, `dataset`, `condition`, `result`, and `other`. Add a declaration before using another type.

`predicates` maps lowercase snake_case names to:

```json
{
  "definition": "The subject explicitly produces the object result or output.",
  "direction": "subject_to_object",
  "subject_types": ["method", "model", "sample"],
  "object_types": ["result", "metric"]
}
```

Both endpoint-type lists must be nonempty and contain declared node types. The default declarations permit every default node type so that the agent can encode the actual case without weakening evidence rules; tighten them only with a documented scientific reason. All stored edges are directed `subject_to_object`. A reverse claim needs correctly reversed endpoints and its own supporting quote.

### Nodes

```json
{
  "id": "n:synthetic-a:sample-a",
  "type": "sample",
  "source_id": "synthetic-a",
  "label": "Sample A",
  "aliases": [],
  "attributes": {"scope": "synthetic paper A only"},
  "evidence": ["PASTE_THE_FULL_EVIDENCE_OBJECT_NOT_THIS_STRING"]
}
```

In a real graph, each `evidence` entry is the object defined above, not a string. `aliases` is always a list of strings; `attributes` is an optional object. Every v2 node has one explicit `source_id`, and all its evidence must be from that source. Keep source-specific values and scope in the source-specific node. Aliases do not affect identity. Validation can derive scope for legacy v1 fixtures, but `apply` and `finalize` require the explicit v2 field.

### Edges

```json
{
  "id": "e:synthetic-a:analysis",
  "type": "uses",
  "predicate": "uses",
  "source_id": "synthetic-a",
  "subject": "n:synthetic-a:sample-a",
  "object": "n:synthetic-a:method-m",
  "direction": "subject_to_object",
  "conditions": [],
  "evidence": []
}
```

The real edge's evidence list must be populated. Every v2 edge has one explicit `source_id`; its evidence, subject, object, and all conditions must stay in that source. `type` and `predicate` intentionally repeat and must match. Subject/object must be existing node IDs allowed by the declaration. `conditions` is a list of existing same-source node IDs of type `condition`; use `[]` when no explicit qualifier applies. A result under Condition B and a result under Condition C need separate edges/nodes and evidence. Cross-paper endpoints or conditions and combined numbers are rejected rather than pooled.

Default predicates are `uses`, `compares`, `outperforms`, `supports`, `contradicts`, `reports`, `measures`, `evaluates`, `produces`, `has_condition`, and `has_metric`. Their definitions are written into the graph by `init`. Direction follows the wording of the evidence; relation names do not license inference.

### Accepted alias merges

```json
{
  "id": "m:synthetic-a:metric-abbreviation",
  "canonical_node_id": "n:synthetic-a:metric-x",
  "alias_node_id": "n:synthetic-a:mx",
  "source_ids": ["synthetic-a"],
  "rationale": "The same paragraph explicitly introduces MX as the abbreviation for Metric X.",
  "evidence": []
}
```

Populate evidence before validation, with `strength=direct` on every item. `source_ids` is the explicit decision scope and must equal the sources of both involved nodes. The alias node must have `"merged_into": "n:synthetic-a:metric-x"`; the canonical node must not. Chained merges and type mismatches fail. Both nodes, their IDs, attributes, and evidence remain present. Queries return the complete merge record and its `decision_evidence` but do not concatenate attributes or pool values.

For a cross-paper candidate, merge evidence must cover every source represented by both nodes. A generic shared method/material word is insufficient. Different physical samples, model instances, datasets, or experimental conditions remain distinct unless the papers explicitly support identity. Multiple formats of one paper are not cross-paper evidence.

### Conflicts and non-merges

```json
{
  "id": "c:synthetic:method-m-not-merged",
  "kind": "alias_non_merge",
  "node_ids": ["n:synthetic-a:method-m", "n:synthetic-b:method-m"],
  "edge_ids": [],
  "source_ids": ["synthetic-a", "synthetic-b"],
  "description": "The generic name is shared, but object/model-instance identity is not established.",
  "status": "not_merged",
  "evidence": []
}
```

Populate evidence from every involved source. `source_ids` must exactly match the sources of all referenced nodes/edges, and one-sided conflict/non-merge evidence fails. Conflict kinds are `alias_non_merge`, `value_conflict`, `claim_conflict`, `condition_conflict`, and `other`. `status` is a descriptive nonempty string such as `not_merged`, `unresolved`, or `reported_source_conflict`. An accepted merge between nodes in an `alias_non_merge` record fails validation.

### Gaps and change records

A gap has `id`, `description`, `status`, `source_ids`, and optional `evidence`. Status is `not_reported`, `uncertain`, `missing_material`, or `unreadable_material`. Evidence may be empty for a genuine not-reported gap, but the description must identify the searched source scope; do not claim a scientific negative.

A change record has `id`, `action`, `target_ids`, and `description`; every target must be an existing record. Append additions, corrections, alias decisions, and conflicts. For increments, retain prior nodes/edges and their evidence, types, endpoints, predicates, directions, conditions, and scopes. Check a manual edit against a saved prior graph:

```bash
python /skills/weekly-skill/scripts/evidence_graph.py validate \
  --material /input/material.json \
  --graph /app/work/graph.next.json \
  --previous-graph /app/work/graph.previous.json \
  --output /app/output
```

The increment check rejects removed prior IDs, altered labels/aliases/attributes/scopes/declarations, changed edge identity/direction/conditions, changed merge/conflict/gap history, and removed/reordered/altered prior evidence. Evidence may only be appended. Every changed state must append a change record. A newly accepted merge may set a previously absent `merged_into`, with full direct scoped evidence; other semantic corrections require a new source-specific record and conflict/change record. Corpus/material replacement is not an in-place increment.

### Transactional `apply` patches

The normal population and increment path is `apply`, not hand-editing a live graph. A patch is an object with `base_graph_sha256` (the exact SHA-256 of `--previous-graph`) and any of the six record collections. Only additions are accepted; do not repeat `h:init` or any other existing ID. Evidence hashes may be omitted and are computed from exact text. A minimal shape is:

```json
{
  "base_graph_sha256": "SHA256_FROM_INIT_STATUS_OR_CURRENT_GRAPH_FILE",
  "nodes": [{"id": "n:synthetic-a:sample-a", "type": "sample", "source_id": "synthetic-a", "label": "Sample A", "aliases": [], "attributes": {"scope": "synthetic-a only"}, "evidence": [{"source_id": "synthetic-a", "paragraph_id": "a-p1", "quote": "Sample A", "attribution": "author", "strength": "direct"}]}],
  "edges": [],
  "alias_merges": [],
  "conflicts": [],
  "gaps": [],
  "change_log": []
}
```

The patch above illustrates syntax only; a final case also needs actual edges, both papers, decisions/gaps as applicable, and real queries. `apply` verifies the base and prior graph, adds a deterministic `h:apply-...` change record, validates the prospective graph against the prior snapshot, and only then writes the new target. It refuses identical previous/target paths, existing targets, stale hashes, duplicate IDs, missing v2 scopes, and invalid records. Failures are recorded in `apply-status.json`; no partially applied target is left behind. The same base bytes and patch produce the same graph bytes.

## 5. Query syntax

The query file is either a nonempty JSON array or `{"queries": [...]}`. Each query has an `id` matching `q:` plus a lowercase slug and a `type`. Queries run in file order. Output ordering is deterministic by IDs. Search matching is case-folded literal substring matching only; it never merges aliases.

### `neighbors`

```json
{
  "id": "q:paper-a-outgoing",
  "type": "neighbors",
  "node_id": "n:synthetic-a:sample-a",
  "direction": "outgoing",
  "predicates": ["uses", "produces"]
}
```

`direction` is `outgoing`, `incoming`, or `both` (default `both`). `predicates` is optional; omit it or use `[]` for all. The result includes the start node, matching edges, endpoint nodes, all condition nodes referenced by those edges, and their evidence. An absent start ID gives `uncertain`; an existing node with no matching edge gives `empty` and a non-absence caveat.

### `paths`

```json
{
  "id": "q:paper-b-path",
  "type": "paths",
  "from_node_id": "n:synthetic-b:method-m",
  "to_node_id": "n:synthetic-b:result-b",
  "max_depth": 4,
  "direction": "outgoing",
  "predicates": []
}
```

`max_depth` is an integer from 1 to 10 (default 4). `direction` is `outgoing` (default) or `both`; `both` only controls traversal and never changes stored edge direction. The deterministic result is the first shortest path in sorted node/edge ID order and includes `path.node_ids` and `path.edge_ids`. No path returns `empty`, not an inferred relation.

### `search`

```json
{
  "id": "q:absent-term",
  "type": "search",
  "text": "term that does not occur in any node label or alias",
  "node_types": [],
  "source_id": "synthetic-b"
}
```

`node_types` and `source_id` are optional filters. Matches are found in node ID, label, and aliases. The subgraph contains matching nodes and edges whose two endpoints both match. No match is a valid `empty` result with empty subgraph/evidence and an explicit statement that this does not prove the papers report no such relation. An unknown source filter is `uncertain`, never silently treated as an empty paper.

### `evidence`

```json
{
  "id": "q:paper-b-paragraph",
  "type": "evidence",
  "source_id": "synthetic-b",
  "paragraph_id": "b-p2"
}
```

`paragraph_id` is optional. This selects nodes and edges carrying evidence from that exact source/paragraph. Edge endpoints are included as context, and every returned object retains its own evidence. An unknown source gives `uncertain`; a known source with no matching graph evidence gives `empty`.

### Query result contract

Each `query-NN.json` includes `query_number`, `query_id`, the complete original `query`, `graph_id`, `status`, `uncertainties`, `subgraph.nodes`, `subgraph.edges`, flattened exact node/edge `evidence`, related `alias_merges`/`conflicts`, and a separate flattened `decision_evidence` ledger for those decisions. Condition nodes referenced by selected edges are included with their own evidence. Decision records do not broaden a source-filtered evidence response into another paper. Status is `ok`, `empty`, or `uncertain`. Empty and uncertain queries exit successfully because they are honest executed results. A result touching a conflict/non-merge or uncertain evidence is marked `uncertain`.

`query-results.json` includes the exact graph/material/query hashes, every result-file hash, `query_count`, `at_least_three_queries`, `evidence_bearing_query_count`, source coverage, per-query statuses, and `case_query_requirements_met`. The last flag is true only with at least three executed queries, at least two containing substantive node/edge evidence, and positive evidence covering both papers. The summary status is `incomplete_case_query_set` otherwise; honest empty output is preserved rather than replaced by guesses.

Run the queries only after the last graph edit. Include both papers and the actual case question. A negative probe is useful for demonstrating an honest empty result, but it does not replace substantive positive queries. `finalize` independently reloads the summary and result files and rejects missing hashes, stale graph/material bindings, too few queries, or incomplete two-paper evidence coverage.

## 6. Export and result integration

`export` validates first and writes editable `graph.json` plus readable, deterministically ordered `graph-export.json` (`evidence-graph-export-2.0`) with sources, declarations, nodes, edges, merges, conflicts, gaps, changes, and an `evidence_ledger`. Export fills derived `source_id`/`source_ids` only in its readable copy when a legacy record omitted them; it never rewrites the working graph or combines attributes. GraphML is intentionally not implemented.

### Original case/result contract

Run `init-result --case /input/case.json --output /app/output` before graph construction. The command accepts a plain output-field mapping (nested mappings included), JSON-Schema-like `type`/`properties`/`fields`/`items` descriptors, or a list of field names (presence only; such a list supplies no types to check). Recognized types are `string`, `object`, `array`, `boolean`, `number`, `integer`, and `null`, with common short aliases. It creates neutral empty containers/strings, `false` booleans, and `null` numeric placeholders; no scientific zero or example answer is invented. The initial `case_id` comes only from the actual case root, and status is `partial`. Missing/unsupported contracts produce an honest partial plus `contract-report.json` errors and exit 2.

The agent must replace placeholders with actual results while preserving every field, nested path, type, and exact `case_id`. Standard top-level `sources`, `uncertainties`, `errors`, `artifacts`, and `change_records` are maintained alongside the original fields. Contract-specific scientific content is never inferred from field names.

After real queries, `finalize` reloads everything and requires: valid nonempty source-scoped nodes and edges; explicit v2 scopes on nodes/edges/merges/conflicts; substantive and positive-query evidence from both papers; at least three graph-bound query files with hashes; and every original contract field/type. It exports final artifacts, refreshes standard source/artifact/change metadata, appends actual index warnings/gaps to uncertainties, and records the result hash in `finalization.json`. A `partial` status remains partial with visible limits. Any error returns 2 and leaves the prior partial result unchanged. Do not use this guide's synthetic examples as official answers.

## 7. Exit codes and limitations

| Code | Meaning |
|---|---|
| `0` | Requested operation completed. For `query`, this includes valid `empty`/`uncertain` results and an explicitly incomplete case query set; inspect `case_query_requirements_met`. For `init`, the graph is intentionally empty. For `finalize`, all checks passed, including an explicitly finalized `partial` result. |
| `2` | CLI usage or expected material/graph/query/contract/update validation failure. `validate`, failed `query`/`export`, and `finalize` write available validation reports; `apply` writes `apply-status.json` without a target graph. `init-result` may still write an honest partial with initialization errors. |
| `3` | Filesystem, UTF-8, malformed-JSON, or JSON read/write failure. |
| `1` | Unexpected uncaught internal error; inspect the traceback and preserve partial outputs. |

Limitations are deliberate:

- Only actual JSON paragraph objects are indexed; there is no PDF parser, OCR, XML fact extractor, formula renderer, supplement reader, image/pixel analysis, or raw-data inference.
- Exact evidence validation cannot judge whether the agent chose a semantically sufficient quote, nor can schema checks prove that free-form attributes or contract-specific prose are scientifically correct. Full reading and scientific judgment remain necessary.
- No co-occurrence fact extraction, fuzzy entity resolution, normalized-alias auto-merge, numeric pooling, or conflict auto-resolution occurs. Direct evidence coverage is necessary for a merge but does not replace the agent's identity judgment.
- `apply` handles append-only records within the fixed, hash-identical two-paper corpus. It does not migrate a graph to a changed material file or silently add a third paper.
- Validation alone can leave an initialized or one-paper graph structurally valid; `finalize` rejects empty graphs, missing explicit v2 scopes, and missing two-paper substantive/query coverage.
- No PDF page numbers are available or generated. Inline formulas/subscripts remain linearized; check `secondary-publisher.xml` when supplied.
- The CLI enforces hashes and graph invariants, not paper licenses by legal judgment. Manifest metadata and hash-check status remain visible for review.

## 8. Minimal synthetic two-paper example (not an official case)

This example uses invented papers and claims only to demonstrate mechanics. Create `primary-material.json` with source ID `synthetic-a`, paragraph `a-p1` = `Sample A was analyzed with Method M.` and `a-p2` = `Method M produced 10 units for Sample A.` Create the independent `secondary-material.json` with source ID `synthetic-b`, paragraph `b-p1` = `Sample B was analyzed with Method M.` and `b-p2` = `Method M produced 20 units for Sample B under Condition C.` Give each file distinct synthetic DOI/title/authors. Index both from `material.json`, and list each file's actual SHA-256, DOI, authors, and license in `corpus-manifest.json`.

Run `init-result` with a synthetic case contract and `init` for the materials, then create an `apply` patch with two source-specific sample nodes, two source-specific Method M nodes, two result nodes, and Condition C. Set each node/edge `source_id`; use exact evidence from the corresponding paragraph and omit hashes so `apply` computes them. Add `produces` edges A-method→A-result and B-method→B-result, with B's condition linked separately. Do **not** merge the two Method M nodes merely because their labels match; record a scoped `alias_non_merge` with evidence from both sources if instance identity is unresolved. Keep `10 units` and `20 units` on their own result nodes.

Example query file:

```json
{
  "queries": [
    {"id": "q:a-neighbors", "type": "neighbors", "node_id": "n:synthetic-a:method-m", "direction": "outgoing"},
    {"id": "q:b-evidence", "type": "evidence", "source_id": "synthetic-b", "paragraph_id": "b-p2"},
    {"id": "q:absent", "type": "search", "text": "No Such Synthetic Entity"}
  ]
}
```

After `query`, the illustrative expected statuses are `uncertain`, `uncertain`, and `empty` when the optional non-merge record touches both Method M nodes; without such a conflict, evidence-backed nonempty results can be `ok`. The first two result files contain source-specific subgraphs and exact quotes plus the related non-merge record; the third contains empty subgraph/evidence and a non-absence caveat. This is a synthetic interface example, not a supplied case result, precomputed answer, or scientific claim.
