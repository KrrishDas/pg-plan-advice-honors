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

This section contains the main experimental case studies.

Each experiment modifies selected planner decisions using
`pg_plan_advice` and compares the resulting execution plan against
PostgreSQL's default plan.

### Query 18 — Access Paths, Join Strategies, and Parallel Execution

#### Goal

Investigate whether alternative execution strategies can improve
the performance of TPC-H Query 18, and identify the planner
decisions responsible for any observed performance differences.

Q18 was selected because of its relatively high baseline runtime,
complex join structure, aggregate subquery, and variety of planner
decisions exposed by `pg_plan_advice`.

#### Baseline Plan

The default PostgreSQL execution plan uses:

- an Index Scan using `lineitem_pkey` inside the subquery;
- a GroupAggregate on `l_orderkey`;
- a Hash Join with `orders`;
- a Merge Join with `customer`;
- a Nested Loop with the outer `lineitem` relation;
- parallel execution with two workers and the participating leader.

The primary-key index provides ordered input for the subquery
aggregation, avoiding an explicit sorting operation.

However, parallel execution occurs outside the subquery.
Each of the three participating processes independently scans
and aggregates the entire `lineitem` relation.

This results in approximately 18 million subquery scan row visits,
despite the relation containing only 6,001,215 rows.

The baseline median execution time is **10302.192 ms**.

#### Relevant Generated Advice

```text
JOIN_ORDER(orders unnamed_subquery customer lineitem)
MERGE_JOIN_PLAIN(customer)
NESTED_LOOP_PLAIN(lineitem)
HASH_JOIN(unnamed_subquery)
SEQ_SCAN(orders customer)
INDEX_SCAN(lineitem@unnamed_subquery public.lineitem_pkey
           lineitem public.lineitem_pkey)
GATHER_MERGE((customer orders lineitem unnamed_subquery))
```

[Original plan advice](tpch/experiments/q18/baseline_advice.txt)

#### Experimental Methodology

All configurations use:

- the same TPC-H SF1 database, schema, indexes, and statistics;
- one warm-up execution;
- three measured executions;
- median execution time for performance comparison;
- `EXPLAIN (ANALYZE, COSTS ON, BUFFERS)` for execution analysis.

Alternative plans additionally use `PLAN_ADVICE` to validate
the supplied planner constraints.

The experiments are executed using:

[`run_plan_experiment.py`](scripts/run_plan_experiment.py)

Before execution, the runner generates a combined preflight
comparison of the original and modified execution plans.

---

#### Experiment 1 — Subquery Access Path Modification

##### Planner Decision Under Test

Replace the full primary-key index scan inside the subquery
with a sequential scan while retaining the original join
order, join methods, and outer `lineitem` index scan.

The initial modification produced partially failed advice for
the original `GATHER_MERGE` directive.

The parallelism constraint was therefore removed, allowing
PostgreSQL to choose a compatible execution strategy.

##### Alternative Advice

```text
JOIN_ORDER(orders unnamed_subquery customer lineitem)
MERGE_JOIN_PLAIN(customer)
NESTED_LOOP_PLAIN(lineitem)
HASH_JOIN(unnamed_subquery)
SEQ_SCAN(orders customer lineitem@unnamed_subquery)
INDEX_SCAN(lineitem public.lineitem_pkey)
```

All eight supplied advice constraints matched successfully.

[Alternative advice](tpch/experiments/q18/subquery_seq_scan/advice.txt)

##### Hypothesis

Sequential access may be more efficient when the entire
relation must be processed.

Moving parallelism inside the subquery may also eliminate
redundant full-table scans and aggregation.

However, losing the ordering provided by the primary-key
index may introduce additional aggregation and sorting costs.

##### Runtime Results

| Measurement | Execution Time (ms) |
|---|---:|
| Run 1 | 10280.287 |
| Run 2 | 10715.896 |
| Run 3 | 10378.474 |
| Median | 10378.474 |
| Runtime change against baseline | +0.74% |

[Experiment results](tpch/results/sf1/experiments/q18/subquery_seq_scan/)

##### Actual Execution Behavior

The subquery execution strategy changed from:

```text
Index Scan
    -> GroupAggregate
```

to:

```text
Parallel Seq Scan
    -> Partial HashAggregate
    -> Sort
    -> Gather Merge
    -> Finalize GroupAggregate
```

Parallel execution moved inside the subquery, reducing total
subquery scan row visits from approximately 18 million to
6 million.

However, the Partial HashAggregate reported:

```text
Planned Partitions: 16
Batches: 81
Memory Usage: 8337kB
Disk Usage: 80224kB
```

Similar disk spills occurred in both parallel workers.

The subsequent sorting operations also spilled to disk,
using approximately 37–38 MB per participating process.

Compared with the default plan:

- shared-buffer accesses decreased by approximately 66.3%;
- temporary blocks read increased approximately 26.7 times;
- temporary blocks written increased approximately 41.7 times.

##### Interpretation and Conclusion

The modified plan eliminated redundant full-table scanning,
but lost the ordering provided by the primary-key index.

The resulting hash aggregation and sorting spills provide
a plausible explanation for why the reduction in scanning
work did not translate into improved runtime.

The performance difference of 0.74% is small relative to
the observed runtime variability.

Neither configuration demonstrates a meaningful performance
advantage under the tested conditions.

Because parallelism was left unconstrained, the observed
differences cannot be attributed exclusively to the change
in access path.

---

#### Experiment 2 — Subquery-First Indexed Joins

##### Planner Decision Under Test

The first experiment revealed a substantial cardinality
estimation error in the subquery:

```sql
HAVING SUM(l_quantity) > 300
```

PostgreSQL estimates that 125,605 groups satisfy the predicate,
while only 57 groups actually qualify.

Given this small actual result, an alternative join strategy
was constructed that:

- places the subquery first in the join order;
- replaces the Hash Join and Merge Join with Nested Loops;
- replaces sequential scans on `orders` and `customer`
  with primary-key index scans;
- retains the original ordered subquery index scan;
- leaves parallelism unconstrained.

##### Alternative Advice

```text
JOIN_ORDER(unnamed_subquery orders customer lineitem)
NESTED_LOOP_PLAIN(orders customer lineitem)
INDEX_SCAN(orders public.orders_pkey
           customer public.customer_pkey
           lineitem public.lineitem_pkey
           lineitem@unnamed_subquery public.lineitem_pkey)
```

All eight supplied advice constraints matched successfully.

PostgreSQL selected a serial execution strategy.

[Alternative advice](tpch/experiments/q18/subquery_first_join_order/advice.txt)

##### Hypothesis

Indexed Nested Loop joins may be more efficient than scanning
entire relations when only 57 qualifying orders require lookups.

The substantial cardinality overestimation may cause PostgreSQL
to assign an excessively high estimated cost to this strategy.

##### Runtime Results

| Measurement | Execution Time (ms) |
|---|---:|
| Run 1 | 6394.593 |
| Run 2 | 6436.986 |
| Run 3 | 6114.574 |
| Median | 6394.593 |
| Runtime reduction against baseline | 37.93% |
| Speedup against baseline | 1.61x |

[Experiment results](tpch/results/sf1/experiments/q18/subquery_first_join_order/)

##### Actual Execution Behavior

The modified execution strategy is:

```text
Index Scan on subquery lineitem
    -> GroupAggregate
    -> Nested Loop with orders
    -> Nested Loop with customer
    -> Nested Loop with lineitem
    -> Incremental Sort
    -> GroupAggregate
    -> Sort
    -> Limit
```

The subquery executes once, processing all 6,001,215 rows
and producing 57 qualifying orders.

The subsequent joins perform:

- 57 index searches using `orders_pkey`;
- 57 index searches using `customer_pkey`;
- 57 index searches using `lineitem_pkey`.

The final Nested Loop produces 399 intermediate rows,
which are aggregated into 57 final result rows.

Total shared-buffer accesses decrease by approximately
69.3% compared with the baseline.

No temporary block activity is reported in the measured
execution plan.

##### Cost and Cardinality Estimates

| Plan Node | Estimated Rows | Actual Rows |
|---|---:|---:|
| Subquery GroupAggregate | 125605 | 57 |
| Nested Loop with orders | 125605 | 57 |
| Nested Loop with customer | 125605 | 57 |
| Nested Loop with lineitem | 502476 | 399 |

The modified plan has an estimated total cost of 889761.04,
approximately 32.12% higher than the default plan.

Despite this higher estimated cost, the modified plan
executes approximately 37.93% faster.

##### Interpretation and Conclusion

The alternative plan provides a substantial performance
improvement, exceeding the project's initial 20% threshold
for deeper investigation.

Potential contributors include:

- elimination of redundant subquery computation;
- indexed lookups instead of full relation scans;
- elimination of Merge Join sorting;
- elimination of temporary-file activity.

However, several related planner decisions changed
simultaneously.

The experiment therefore does not establish whether the
modified join strategy or the elimination of parallel
execution is primarily responsible for the improvement.

A further controlled experiment is required to distinguish
these effects.

---

#### Experiment 3 — Original Join Strategy Without Parallelism

##### Planner Decision Under Test

Isolate the effect of parallel execution by retaining the
original join order, join methods, access paths, and ordered
subquery aggregation strategy.

Only the parallelism advice is modified.

##### Alternative Advice

```text
JOIN_ORDER(orders unnamed_subquery customer lineitem)
MERGE_JOIN_PLAIN(customer)
NESTED_LOOP_PLAIN(lineitem)
HASH_JOIN(unnamed_subquery)
SEQ_SCAN(orders customer)
INDEX_SCAN(lineitem@unnamed_subquery public.lineitem_pkey
           lineitem public.lineitem_pkey)
NO_GATHER(customer orders lineitem unnamed_subquery
          lineitem@unnamed_subquery)
```

All 13 supplied advice constraints matched successfully.

[Alternative advice](tpch/experiments/q18/serial_original_joins/advice.txt)

##### Hypothesis

If redundant subquery computation is the dominant contributor
to the default plan's inefficiency, eliminating parallel
execution should substantially reduce runtime even when
the original join strategy is preserved.

If the indexed join strategy is the dominant contributor,
this configuration should perform substantially worse
than Experiment 2.

##### Runtime Results

| Measurement | Execution Time (ms) |
|---|---:|
| Run 1 | 6609.878 |
| Run 2 | 6745.547 |
| Run 3 | 6556.942 |
| Median | 6609.878 |
| Runtime reduction against baseline | 35.84% |
| Speedup against baseline | 1.56x |

[Experiment results](tpch/results/sf1/experiments/q18/serial_original_joins/)

##### Actual Execution Behavior

The original join strategy is preserved:

```text
Index Scan + GroupAggregate (subquery)
    -> Hash Join with orders
    -> Merge Join with customer
    -> Nested Loop with lineitem
    -> Incremental Sort
    -> GroupAggregate
    -> Sort
    -> Limit
```

The subquery Index Scan and GroupAggregate execute once
rather than three times.

The sequential scans on `orders` and `customer` remain
present.

The customer sorting operation still uses external merge
sorting, but executes only once.

Compared with the default plan:

- subquery scan row visits decrease by approximately 66.7%;
- total shared-buffer accesses decrease by approximately 62.4%;
- temporary block activity decreases by approximately 66.7%.

The cardinality estimation error remains unchanged.

##### Interpretation and Conclusion

Experiment 3 achieves approximately 94.5% of the absolute
runtime savings observed in Experiment 2.

The additional runtime reduction achieved by Experiment 2
relative to Experiment 3 is approximately 3.26%.

Because the original join order, join methods, and access
paths were preserved, this experiment provides stronger
evidence that redundant computation under the original
parallel execution strategy is a major contributor to
the observed performance difference.

The cardinality estimation error remains relevant to
planner costing and join selection, but the results do
not establish it as the primary cause of the runtime
improvement.

---

#### Combined Q18 Findings

##### Runtime and Cost Comparison

| Configuration | Estimated Cost | Median Runtime (ms) | Runtime Reduction |
|---|---:|---:|---:|
| Default PostgreSQL plan | 673454.54 | 10302.192 | -- |
| Exp. 1: Sequential subquery scan | 770168.10 | 10378.474 | -0.74% |
| Exp. 2: Subquery-first indexed joins | 889761.04 | 6394.593 | 37.93% |
| Exp. 3: Serial original joins | 731177.41 | 6609.878 | 35.84% |

Experiments 2 and 3 both produce runtime reductions exceeding
35%, despite having higher estimated plan costs.

This demonstrates a disagreement between the estimated
relative costs of the tested plans and their observed
execution performance.

##### Execution Behavior Comparison

| Metric | Default | Exp. 1 | Exp. 2 | Exp. 3 |
|---|---:|---:|---:|---:|
| Subquery scan row visits | 18003645 | 6001215 | 6001215 | 6001215 |
| Shared buffer hits | 264141 | 10043 | 656 | 342 |
| Shared buffer reads | 158830 | 132547 | 129232 | 158823 |
| Total shared buffer accesses | 422971 | 142590 | 129888 | 159165 |
| Temporary blocks read | 1875 | 50123 | 0 | 625 |
| Temporary blocks written | 1881 | 78410 | 0 | 627 |
| Final result rows | 57 | 57 | 57 | 57 |

Runtime values represent the medians of three measured
executions. Execution behavior metrics are obtained from
individual representative measured plans.

Buffer counts represent block accesses rather than
distinct pages or confirmed physical disk reads.

##### Cardinality Estimation

All four configurations exhibit the same substantial
subquery cardinality estimation error.

The underlying `lineitem` relation is estimated accurately:

| Metric | Estimated | Actual |
|---|---:|---:|
| Full lineitem scan rows | 6000664 | 6001215 |
| Qualifying subquery groups | 125605 | 57 |

The number of qualifying groups is overestimated by
approximately 2,204 times.

Of the 1,500,000 actual order groups, only 57 satisfy
the aggregate predicate.

This estimation error persists across different access
paths, join strategies, and parallel execution strategies.

The source of this error and its precise influence on
planner costing require further investigation.

##### Key Findings

1. **Ordered index access remains competitive for full scans.**

   Experiment 1 reduced scanning work but introduced
   substantial aggregation and sorting spills.

2. **Alternative plans can outperform PostgreSQL's default choice.**

   Experiments 2 and 3 achieved runtime reductions exceeding
   35%, despite receiving higher estimated plan costs.

3. **Parallelism placement materially affects performance.**

   Experiment 3 indicates that eliminating repeated
   subquery computation is likely a dominant contributor
   to the observed improvement.

4. **Cardinality estimation remains an important planner limitation.**

   The approximately 2,204-fold overestimation motivates
   further investigation into aggregate predicate
   selectivity estimation.

5. **pg_plan_advice enables controlled planner investigation.**

   Advice manipulation allows alternative execution
   strategies to be evaluated without changing the query,
   schema, or indexing configuration.

   Advice feedback also helps identify incompatible
   planner constraints before execution.

##### Limitations

- The alternative plans are compared against a previously
  collected default baseline.
- Three measured executions provide an exploratory
  comparison rather than a statistical significance test.
- Warm-up executions do not guarantee identical cache
  conditions across configurations.
- Experiment 2 modifies several related planner decisions.
- Matching final result row counts does not independently
  establish complete result equivalence.
- The internal implementation reasons for the observed
  costing and estimation behavior have not yet been
  established.

##### Next Steps

- Validate the observed performance improvements against
  fresh default-plan measurements.
- Investigate PostgreSQL's costing of parallel paths
  containing independently executed inner subplans.
- Investigate selectivity estimation for aggregate
  predicates.
- Connect relevant PostgreSQL planner source code to
  the experimental findings.
- Evaluate an additional TPC-H query.

Investigating increased working memory to reduce aggregation
and sorting spills is deferred to potential future work.

---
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