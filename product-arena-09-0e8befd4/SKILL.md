---
name: nanopublication-evidence
description: Extract atomic scientific assertions from supplied papers, bind exact source evidence and provenance, and export editable JSON and JSON-LD. Use for Nanopublication evidence packages, assertion splitting, evidence validation, and source traceability; do not use for a general paper summary or a claim without assertion/evidence output.
---

# Nanopublication evidence workflow

Use this Skill to turn the **actual supplied scientific material** into independently assessable assertions with auditable evidence. It is an evidence-package workflow, not a service that publishes or certifies Nanopublications.

## Non-negotiable input and output rules

1. Read the actual `/input/case.json`, `/input/task.md`, every supplied source/artifact, and the case's actual `output_contract` before extracting. Do not infer content from a filename, topic label, or a prepared answer. If the runtime uses different paths, locate the corresponding actual case and task inputs and record the paths used.
2. Read the full available source, including methods, results, tables, captions, appendices, and limitations relevant to the question. A PDF must be parsed from the actual PDF with the provided runtime tool; a label or abstract is not a substitute. If there is no text layer, use the supplied OCR route if available, otherwise save a partial result explaining the limitation.
3. Save an honest partial `/app/output/result.json` early, before a long extraction or a possible failure. Preserve every original `output_contract` field and `case_id`; use empty/null/unavailable values only as the contract permits and explain them in `nanopublication.uncertainties` and `issues`. Improve that file incrementally.
4. The final package must contain all original result fields in its `result_fields` object. The exporter copies them verbatim to the top level and adds the generated `nanopublication` object. Never silently drop a requested answer, translation, status, source, uncertainty, or change-record field. `nanopublication` is reserved and must not be an original field. For the final export, pass the actual case through `--case-json`; the validator then rejects every omitted contract key with `LOST_RESULT_FIELD`, including a key whose honest partial value is null or empty.
5. Do not invent paper title, authors, year, version, identifiers, data-source provenance, scientific values, or support. Omit unavailable source metadata and list it in `source.metadata_gaps`. A value supplied in metadata must have exact source-text evidence as described in the guide.

## Procedure

### 1. Establish the source and its index

Create a UTF-8 plain-text or Markdown representation under `/app/work`, preserving exact characters and line breaks. Form-feed characters (`\f`) delimit pages; without form feeds the source has one mechanically defined page. Keep the source file unchanged while validating. The CLI reads the entire file, hashes the original bytes and decoded text, and resolves exact quotes to page, global line, section, and Unicode character offsets. Do not normalize whitespace in a quote or replace words with ellipses.

Record the logical data-source name and extraction method. If a source is a scan, an inaccessible file, or an incomplete extraction, say so and retain a partial result rather than fabricating evidence.

### 2. Split into atomic assertions

Create `/app/work/assertion-package.json` using the schema in [references/guide.md](references/guide.md).

- Each assertion expresses **one proposition** that can be assessed on its own. Use `spo` with exactly one `subject`, one controlled `predicate`, and one `object`, or use a faithful single `proposition` when SPO would distort the science. Do not put a paragraph, a list of results, or an unanalyzed conjunction into one assertion.
- Split coordinated results, comparisons, causes, and “respectively” constructions. Preserve every condition, population, intervention/exposure, comparator, time, dose, scope, uncertainty, and negation in `qualifiers` or the faithful proposition. A group entity is allowed only when the source actually makes one group claim; review any ambiguous “and”.
- Keep author statements separate from reviewer synthesis. `author_assertion` and `author_inference` require `direct` evidence mode. `reviewer_inference` requires `indirect_inference`, an explicit `inference.explanation`, and any supporting `basis_assertion_ids`; never present a reviewer inference as an author result.
- Use `qualifiers.negation` explicitly for every record. Do not encode negation by inventing a second relation. Preserve asymmetric relation direction; do not swap subject and object. The validator normalizes only declared symmetric relations for duplicate checks.

### 3. Bind minimal, actual evidence

Every assertion needs at least one evidence binding with a unique id, an exact minimal sufficient `quote`, and its actual `locator` (`page`, `start_line`, `end_line`, plus section/offsets when needed). The quote must be a literal contiguous substring of the decoded source. Use the smallest span that supports the proposition and its qualifiers; do not attach a whole abstract or paragraph by default. Multiple bindings are appropriate for genuinely separate support, but are not proof of semantic sufficiency.

Set `claim_origin`, `evidence_mode`, `evidence_strength` (`strong`, `moderate`, `weak`, `insufficient`), `evidence_sufficiency`, and a concrete `evidence_rationale`. Distinguish direct support from indirect inference. If evidence is missing, insufficient, contradictory, or only in an unextracted figure/table, mark the assertion/result uncertain or partial; do not export it as supported. Record unresolved conflicts in `conflicts` with both assertion ids and a description rather than silently selecting one.

### 4. Validate and export

From the installed Skill, run (replace the input paths with the actual case paths):

```text
python /skills/weekly-skill/scripts/nanopublication_evidence.py --source-text /app/work/source.txt --assertion-package /app/work/assertion-package.json --case-json /input/case.json --output /app/output/result.json --jsonld-output /app/output/result.jsonld
```

The three original required path options are explicit and independent of the current working directory. This workflow also requires `--case-json` for the final case-aware export: it binds the package `case_id` to the actual case and checks every declared `output_contract` key without changing its value or imposing a new status vocabulary. The CLI accepts omission only for legacy replay, in which case original-contract coverage is not mechanically checked. `--jsonld-output` is optional and defaults to the `--output` basename with `.jsonld`. No package installation, network, credentials, publication, or submission step is needed.

- Exit `0`: JSON and JSON-LD were exported. `nanopublication.status` is `valid` or `needs_review`; review issues are still binding on the Agent.
- Exit `2`: input/schema/evidence validation failed. An editable diagnostic result JSON is saved, and JSON-LD is not exported as a validated graph. Fix the package or retain an honest partial result.
- Exit `3`: file/decoding or internal execution failure. Preserve the partial result and report the actual error.

Read back both output files after every successful run, parse JSON-LD with a JSON parser, inspect all issues and the case-aware `nanopublication.result_contract` (`missing_fields` must be empty), and rerun after corrections. Output is deterministic for identical source bytes, package JSON, and actual case JSON. A `valid` status means mechanical checks passed, not that the science is true or that a generic assertion is a valid Nanopublication.

## Honest boundary

This Skill exports an evidence graph with source, assertion, evidence, and conflict nodes. It does **not** create TriG named graphs, a trusty URI, a digital signature, or a publication act, and therefore does not claim the output is a trusty/valid Nanopublication. The JSON-LD is deliberately labelled `not-a-trusty-nanopublication`. Exact containment and locator checks cannot prove semantic entailment, atomicity, relation direction, or evidence minimality; those remain review tasks. No external identifier lookup or scientific fact completion is performed.
