# Experiment Log

This document records the main experimental decisions, methodology, observations, and conclusions for the CS 564 Honors project investigating PostgreSQL query-planner behavior using `pg_plan_advice`.

Detailed implementation artifacts, SQL files, scripts, and benchmark results are stored separately in the repository. The purpose of this log is to preserve the reasoning behind the experiments, important setup decisions, observed behavior, and the progression of the investigation.

---

## 1. PostgreSQL Environment and `pg_plan_advice` Validation

### Goal

Establish a working local PostgreSQL development environment and verify that `pg_plan_advice` can successfully expose and modify PostgreSQL planner decisions before moving to a standardized benchmark workload.

### Environment

- PostgreSQL version: `20devel`
- PostgreSQL source branch: `master`
- PostgreSQL source commit: `590b8e89a53a4637b07cf5f4ccb290d4c29ec3b7`
- Platform: Apple Silicon macOS
- `pg_plan_advice` source: `postgres/contrib/pg_plan_advice`

The PostgreSQL source tree was compiled locally and installed into a separate local installation directory.

### Controlled Validation Experiment

A small two-table join experiment was created to verify the intended workflow.

The relations contained:

- `join_fact`: 10,000 rows
- `join_dim`: 100 rows

The default PostgreSQL plan used a Hash Join.

`pg_plan_advice` generated advice corresponding to the default plan, including the join order, join method, scan methods, and parallelism decisions.

The join method was then deliberately changed from the default Hash Join to a plain Nested Loop while leaving the remaining planner decisions unchanged.

### Result

The forced Nested Loop executed substantially slower than PostgreSQL's default Hash Join.

Approximate execution times:

- Default Hash Join: `11.2 ms`
- Forced Nested Loop: `167.2 ms`

The Nested Loop repeatedly scanned the inner relation and removed approximately 495,000 rows through the join filter.

### Interpretation

The experiment confirmed that `pg_plan_advice` can be used to:

1. obtain advice corresponding to PostgreSQL's default plan;
2. modify a specific planner decision;
3. force PostgreSQL to use the modified plan;
4. compare planner estimates against actual execution behavior.

The default planner decision was clearly preferable in this controlled example.

This experiment was intended as a methodology validation rather than as evidence of a planner mistake.

### Experimental Workflow Established

The validated workflow is:

```text
Query
→ PostgreSQL default plan
→ generated plan advice
→ modify selected planner decision
→ execute alternative plan
→ compare estimates and actual performance
```

### Next Step

Move from a toy workload to a standardized analytical benchmark with more complex joins and planner choices.

---

## 2. TPC-H Benchmark Setup

### Goal

Create a reproducible analytical workload for systematically evaluating PostgreSQL query-planner decisions.

TPC-H was selected as the primary benchmark because it provides a standardized schema, deterministic data generation, and a set of analytical queries containing joins, filtering, sorting, aggregation, subqueries, and parallel execution opportunities.

The benchmark is being used as an experimental workload rather than for producing an official audited TPC-H performance result.

### Benchmark Configuration

- Benchmark: TPC-H
- Scale Factor: `1`
- Relations: `8`
- Total generated rows: `8,661,245`
- Query workload: `22` standard analytical queries

Generated relation sizes:

| Relation | Rows |
|---|---:|
| `region` | 5 |
| `nation` | 25 |
| `supplier` | 10,000 |
| `customer` | 150,000 |
| `part` | 200,000 |
| `partsupp` | 800,000 |
| `orders` | 1,500,000 |
| `lineitem` | 6,001,215 |

### TPC-H Tooling

The official TPC-H 3.0.1 package is retained as the specification and reference material.

The original generator code did not compile cleanly on the Apple Silicon macOS environment because of older platform-specific build assumptions.

The project therefore uses the maintained `gregrahn/tpch-kit` repository for data and query generation.

Upstream toolkit commit:

```text
852ad0a5ee31ebefeed884cea4188781dd9613a3
```

A local patch was committed as:

```text
9788f04fb3bfa369dd75fd5639f75d30918bfd0f
```

The patch prevents PostgreSQL `qgen` output from generating invalid `LIMIT -1` clauses when a query has no row-count limit.

### Data Generation and Loading

TPC-H Scale Factor 1 data was generated using `dbgen`.

The generated `.tbl` files were loaded into a dedicated PostgreSQL database:

```text
tpch_sf1
```

The loaded row counts were verified against the generated files and matched exactly.

### Baseline Schema and Indexing

The initial tables were created without indexes so the data could be bulk-loaded efficiently.

After loading, structural B-tree indexes were created on primary keys and major join-key columns.

The goal was to provide realistic access paths without tuning individual TPC-H queries.

The baseline indexing definition is stored in:

```text
tpch/schema/tpch_indexes.sql
```

The schema definition is stored in:

```text
tpch/schema/tpch_schema.sql
```

The baseline includes primary-key indexes and selected indexes on major join columns such as:

```text
orders(o_custkey)
partsupp(ps_suppkey)
lineitem(l_partkey)
lineitem(l_suppkey)
```

Composite primary-key indexes are relied upon where their leading columns already support the corresponding lookup.

### Planner Statistics

After data loading and index creation, PostgreSQL statistics were collected using:

```sql
ANALYZE;
```

The schema, indexing configuration, statistics state, PostgreSQL revision, and generated query set are treated as fixed baseline conditions unless deliberately changed as part of a controlled experiment.

---

## 3. TPC-H Query Generation and Compatibility Handling

### Goal

Generate the standard TPC-H query workload in a deterministic form that can be reused across repeated experiments.

### Query Generation

The 22 TPC-H queries were generated using `qgen` and stored under:

```text
tpch/queries/sf1/
```

The generated queries use fixed/default substitutions so the same SQL text can be reused across experiments.

### `LIMIT -1` Issue

The PostgreSQL dialect in the maintained TPC-H toolkit emitted:

```sql
LIMIT -1;
```

when no explicit row-count limit was required.

PostgreSQL rejects a negative `LIMIT`.

The local `qgen.c` patch changed the row-count output logic so that a `LIMIT` clause is only emitted when the row-count value is nonnegative.

### Positive `LIMIT` Placement Issue

Several generated queries with valid positive limits were emitted in the form:

```sql
ORDER BY ...;
LIMIT 20;
```

The semicolon ended the SELECT before the `LIMIT`, causing PostgreSQL to interpret `LIMIT 20` as a separate statement.

Rather than manually modifying the generated query files, the benchmark runner performs a compatibility normalization in memory before execution:

```text
ORDER BY ...;
LIMIT N;
```

becomes:

```text
ORDER BY ...
LIMIT N;
```

The original generated SQL files remain unchanged.

### Query 15 Special Handling

TPC-H Query 15 is structurally different from the other queries because it consists of three statements:

```text
CREATE VIEW
→ SELECT
→ DROP VIEW
```

It cannot be directly wrapped as one `EXPLAIN` statement.

The benchmark runner therefore executes Q15 in one PostgreSQL session while wrapping only the central SELECT in `EXPLAIN`.

Conceptually:

```text
CREATE VIEW revenue0

EXPLAIN (...)
SELECT ...

DROP VIEW revenue0
```

The same handling is used when generating `pg_plan_advice`.

### Result

After the compatibility handling was added, all 22 TPC-H queries executed successfully.

---

## 4. Baseline Workload

### Goal

Establish PostgreSQL's default plans and execution performance before applying modified plan advice.

### Automation

The baseline workload is executed using:

```text
scripts/run_baseline.py
```

The script uses the locally compiled PostgreSQL `psql` binary.

For each query it:

1. executes `EXPLAIN (ANALYZE, COSTS ON, BUFFERS)`;
2. repeats the measured execution three times;
3. extracts the reported execution time;
4. computes the median runtime;
5. loads `pg_plan_advice`;
6. generates the default plan advice;
7. stores raw outputs for local analysis;
8. writes a compact CSV summary.

The benchmark summary is stored at:

```text
tpch/results/baseline_summary.csv
```

### Baseline Results

All 22 queries completed successfully.

Measured median runtimes from the initial three-run baseline sweep were:

| Query | Median Runtime (ms) |
|---|---:|
| Q01 | 7041.217 |
| Q02 | 895.729 |
| Q03 | 2254.923 |
| Q04 | 1414.387 |
| Q05 | 2370.225 |
| Q06 | 852.690 |
| Q07 | 7597.575 |
| Q08 | 653.090 |
| Q09 | 6704.363 |
| Q10 | 1484.298 |
| Q11 | 258.271 |
| Q12 | 1344.228 |
| Q13 | 1443.451 |
| Q14 | 784.291 |
| Q15 | 1711.221 |
| Q16 | 750.596 |
| Q17 | 2719.670 |
| Q18 | 9917.560 |
| Q19 | 80.511 |
| Q20 | 2689.174 |
| Q21 | 5046.360 |
| Q22 | 204.132 |

### Initial Observations

The workload spans a substantial runtime range, from under 100 ms to approximately 10 seconds.

Several queries showed noticeable first-run effects.

Examples include:

```text
Q02: 2233.976 → 883.663 → 895.729 ms
Q11: 669.177  → 258.271 → 248.827 ms
Q19: 123.354  → 80.511  → 62.602 ms
Q20: 3066.364 → 2689.174 → 2644.581 ms
```

This suggests that cache state materially affects some queries.

For the current stage, these measurements are sufficient for screening candidate queries.

Before final quantitative comparisons between default and alternative plans, the execution methodology should be tightened to control warm-up and repeated runs consistently.

A likely methodology is:

```text
1 warm-up execution
→ 3 measured executions
→ median measured runtime
```

This methodology will be finalized before the main alternative-plan experiments.

---

## 5. `pg_plan_advice` Baseline Coverage

### Goal

Verify that `pg_plan_advice` can expose relevant planner decisions across the complete TPC-H workload.

### Result

Plan advice was generated successfully for all 22 queries.

The generated advice includes combinations of:

- `JOIN_ORDER`
- `HASH_JOIN`
- `MERGE_JOIN_PLAIN`
- `NESTED_LOOP_PLAIN`
- `NESTED_LOOP_MEMOIZE`
- `NESTED_LOOP_MATERIALIZE`
- `SEQ_SCAN`
- `INDEX_SCAN`
- `INDEX_ONLY_SCAN`
- `BITMAP_HEAP_SCAN`
- `GATHER`
- `GATHER_MERGE`
- `NO_GATHER`
- semijoin directives

The complexity of the generated advice varies substantially across the workload.

Simple scan-heavy queries such as Q01 and Q06 expose relatively few planner decisions.

More complex join-heavy queries expose combinations of join ordering, join methods, scan methods, and parallelism.

No candidate ranking has yet been performed.

### Next Step

Screen the 22 queries and identify a smaller set of candidates for controlled plan-manipulation experiments.

---

## 6. Candidate Query Screening

### Goal

Identify a smaller subset of TPC-H queries that expose planner decisions suitable for deeper experimentation with `pg_plan_advice`.

The objective of this phase is not to choose queries based only on runtime. Instead, the goal is to find queries where PostgreSQL exposes enough planner decisions that individual choices can be modified and evaluated in a controlled way.

### Screening Method

A separate analysis script was created:

```text
scripts/screen_candidates.py
```

The script reads:

- the official baseline runtime summary;
- the generated `pg_plan_advice` output for each query.

It then produces a compact screening table containing features such as:

- median baseline runtime;
- number of join-order directives;
- hash join directives;
- merge join directives;
- nested-loop directives;
- sequential scan directives;
- index scan directives;
- index-only scan directives;
- bitmap heap scan directives;
- parallelism directives;
- semijoin directives;
- presence of subquery- or expression-related planner objects;
- total number of generated advice directives.

The resulting screening data is stored in:

```text
tpch/results/candidate_screening.csv
```

The script is intended as a structured analysis aid rather than an automatic ranking system. Final candidate selection remains a manual decision based on the complexity and interpretability of the planner choices exposed by each query.

### Screening Criteria

Candidate selection considers:

- number and complexity of joins;
- availability of multiple join strategies;
- join-order decisions;
- scan and access-path choices;
- parallel execution decisions;
- presence of subqueries or expression relations;
- execution time;
- number and variety of planner directives exposed by `pg_plan_advice`;
- ability to modify one planner decision while keeping the rest of the plan relatively stable;
- likelihood that resulting performance differences can be explained using estimates and execution behavior.

Runtime alone is not used as the selection criterion.

For example, a long-running query with only a sequential-scan and parallelism decision may be less useful than a shorter query exposing multiple join methods, access paths, and join-order alternatives.

### Screening Results

The initial screening identified several queries with comparatively rich planner behavior.

The strongest initial candidates were:

- **Q18**  
  Baseline runtime of approximately 10.3 seconds.  
  Exposes join ordering, Hash Join, Merge Join, Nested Loop, sequential scan, index scan, parallelism, and subquery-related planner behavior.

- **Q07**  
  Baseline runtime of approximately 8.9 seconds.  
  Exposes multiple Nested Loop decisions, Hash Join, join ordering, index access paths, and parallel execution.

- **Q21**  
  Baseline runtime of approximately 7.2 seconds.  
  Contains a relatively complex join graph with Hash Join, Nested Loop, index scans, and parallelism decisions.

- **Q20**  
  Baseline runtime of approximately 2.9 seconds.  
  Exposes a broad variety of planner choices, including Hash Join, Nested Loop, sequential scan, index scan, bitmap heap scan, semijoin behavior, and parallelism.

Additional queries with potentially useful planner behavior include:

- Q08
- Q02
- Q17
- Q11

Queries such as Q01 and Q06 expose relatively few planner decisions and are therefore less attractive as primary case studies despite nontrivial runtimes.

Very short-running queries such as Q19 and Q22 may also be less useful for primary performance case studies because small absolute runtime differences can be more sensitive to measurement noise.

### Initial Candidate Set

The initial candidate set for deeper experimentation is:

```text
Primary:
Q18
Q07
Q21
Q20

Secondary:
Q08
Q02
Q17
Q11
```

This is a screening result rather than a final commitment to use all of these queries in the final report.

The next phase will begin with one primary candidate and modify individual planner decisions one at a time.

### Next Step

Inspect the baseline plan and generated advice for the first selected candidate in detail.

For each experiment:

1. identify one planner decision to modify;
2. keep the remaining advice fixed where possible;
3. execute the default and alternative configurations under the same warm-up and repeated-run methodology;
4. compare execution time, planner cost, cardinality estimates, buffers, loops, and plan structure;
5. determine whether the alternative plan is meaningfully faster or slower;
6. investigate why PostgreSQL preferred the original plan.

---

## 7. Planner Experiments

This section will contain the main case studies.

Each selected query will follow the same structure.

### Query XX — _Description_

#### Baseline Plan

_To be completed._

#### Relevant Generated Advice

_To be completed._

#### Planner Decision Under Test

_To be completed._

#### Alternative Advice

_To be completed._

#### Hypothesis

_To be completed._

#### Runtime Results

_To be completed._

#### Cost and Cardinality Estimates

_To be completed._

#### Actual Execution Behavior

_To be completed._

#### Interpretation

_To be completed._

#### Conclusion

_To be completed._

---

## 8. Cross-Query Findings

This section will collect findings that appear across multiple experiments.

Potential themes include:

- cardinality-estimation errors;
- statistics and data-distribution effects;
- cost-model assumptions;
- join ordering;
- join algorithm selection;
- index/access-path selection;
- parallelism;
- machine- and cache-dependent behavior.

_To be completed._

---

## 9. PostgreSQL Source-Code Investigation

Planner source code will be inspected when needed to connect observed experimental behavior to PostgreSQL's implementation.

Initial areas of interest include:

```text
set_base_rel_pathlist()
standard_join_search()
```

and related path-generation, costing, and join-search functions.

For each source-code investigation, this section will record:

- the planner behavior being investigated;
- the relevant source location;
- the role of the function or data structure;
- how the implementation relates to the observed execution plans.

_To be completed._

---

## 10. Final Findings and Open Questions

This section will summarize:

- the strongest planner case studies;
- cases where PostgreSQL selected a clearly reasonable plan;
- any cases where an alternative plan materially outperformed the default;
- likely causes of planner mistakes;
- limitations of the experimental setup;
- unresolved questions;
- potential future work.

_To be completed._