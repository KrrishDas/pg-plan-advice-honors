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

> **Post-validation note:** The subsequent validation
> experiment did not reproduce the initial Q18 median
> runtime improvements. The measurements above are retained
> as historical exploratory results. See Sections 8.9 and
> 8.10 for the validated performance comparison and revised
> conclusions.

### Query 07 — Access-Path Selection and Parallel Hash Joins

#### Goal

Investigate whether an alternative access path and join strategy
can improve the performance of TPC-H Query 07.

Unlike Q18, the cardinality estimates at the main execution
bottleneck are relatively accurate. This provides an opportunity
to investigate performance discrepancies that may arise from
access-path costing, join selection, and parallel execution
rather than substantial cardinality estimation errors alone.

#### Baseline Plan

Q07 calculates trade revenue between France and Germany during
1995 and 1996 using six relation instances.

The default PostgreSQL plan consists of two main join branches:

- Customer branch: Parallel Seq Scan on `customer`, Hash Join
  with `nation n2`, and indexed Nested Loop with `orders`.
- Supplier branch: Index Scan on `supplier`, memoized Nested
  Loop with `nation n1`, and indexed Nested Loop with `lineitem`.

The two branches are combined through a Hash Join, followed
by sorting, Gather Merge, and final aggregation.

The baseline median execution time is **8931.804 ms**.

#### Relevant Generated Advice

```text
JOIN_ORDER(customer n2 orders (supplier n1 lineitem))
NESTED_LOOP_PLAIN(orders lineitem)
NESTED_LOOP_MEMOIZE(n1)
HASH_JOIN(n2 (supplier lineitem n1))
SEQ_SCAN(customer n2)
INDEX_SCAN(orders public.idx_orders_custkey
           supplier public.supplier_pkey
           n1 public.nation_pkey
           lineitem public.idx_lineitem_suppkey)
GATHER_MERGE((supplier lineitem orders customer n1 n2))
```

[Original plan advice](tpch/experiments/q07/baseline_advice.txt)

#### Baseline Bottleneck

The supplier branch is independently executed by each of the
three participating processes.

Each process identifies 798 qualifying suppliers and performs
798 index searches on `lineitem`.

This results in 2,394 total supplier-driven index searches.

The representative measured execution reports:

```text
Index Scan using idx_lineitem_suppkey on lineitem
Actual Rows: 182.59
Loops: 2394
Index Searches: 2394
Rows Removed by Filter: 417
Buffers: shared hit=1017441 read=422681
```

This operation accounts for approximately 89.9% of the
query's total shared-buffer accesses.

The supplier branch completes in approximately 9454.780 ms
per participating process in the representative execution.

The main cardinality estimates are relatively accurate:

| Plan Node | Estimated Rows | Actual Rows |
|---|---:|---:|
| Supplier-nation join | 800 | 798 |
| Lineitem index lookup | 184 | 182.59 |
| Supplier branch | 147022 | 145703 |
| Gather Merge | 6118 | 5924 |

The final aggregation substantially overestimates the number
of result groups, predicting 6,118 instead of four.

However, the final aggregation is not the primary execution
bottleneck.

The Memoize operation also performs as expected, achieving
an estimated and actual cache hit rate of 99.75%, with
no evictions or overflows.

[Representative baseline plan](tpch/results/sf1/baseline/q07/representative_plan.txt)

---

#### Experiment 1 — Lineitem-Driven Hash Join

##### Planner Decision Under Test

Replace supplier-driven indexed access to `lineitem` with a
sequential scan and an alternative Hash Join strategy.

The proposed strategy:

- places `lineitem` first in the join order;
- replaces the supplier-lineitem Nested Loop with a Hash Join;
- replaces indexed lineitem access with sequential access;
- reverses the inputs of the top-level Hash Join;
- retains the customer-orders Nested Loop;
- retains the supplier-nation memoization strategy;
- leaves parallelism unconstrained.

##### Alternative Advice

```text
JOIN_ORDER(lineitem (supplier n1) (customer n2 orders))
HASH_JOIN((supplier n1) n2 (customer n2 orders))
NESTED_LOOP_PLAIN(orders)
NESTED_LOOP_MEMOIZE(n1)
SEQ_SCAN(lineitem customer n2)
INDEX_SCAN(orders public.idx_orders_custkey
           supplier public.supplier_pkey
           n1 public.nation_pkey)
```

All 12 supplied advice constraints matched successfully.

[Alternative advice](tpch/experiments/q07/lineitem_hash_join/advice.txt)

##### Hypothesis

Sequentially scanning `lineitem` and joining it against a small
hash table of qualifying suppliers may outperform repeated
supplier-driven index searches.

Although the alternative examines more tuples, improved access
locality and a more effective distribution of parallel work
may reduce overall execution costs.

##### Runtime Results

| Measurement | Execution Time (ms) |
|---|---:|
| Run 1 | 1004.838 |
| Run 2 | 990.790 |
| Run 3 | 996.315 |
| Median | 996.315 |
| Runtime reduction against baseline | 88.85% |
| Speedup against baseline | 8.96x |

[Experiment results](tpch/results/sf1/experiments/q07/lineitem_hash_join/)

##### Actual Execution Behavior

The modified plan uses:

- a Parallel Seq Scan on `lineitem`;
- a Hash Join against qualifying suppliers;
- a Parallel Hash over the customer-orders branch;
- a Parallel Hash Join combining both branches;
- the original Gather Merge and final aggregation strategy.

The expensive supplier-driven lineitem index searches are
completely eliminated.

Each participating process still independently constructs a
small supplier hash table:

```text
Buckets: 1024
Batches: 1
Memory Usage: 57kB
Actual Rows: 798
```

The customer-orders hash table is constructed cooperatively
using Parallel Hash:

```text
Buckets: 131072
Batches: 1
Memory Usage: 8672kB
```

The alternative distributes the lineitem scan across the
participating processes rather than independently repeating
the expensive supplier-driven branch.

Approximately six million lineitem tuples are examined,
compared with approximately 1.44 million candidate tuple
visits in the original indexed execution strategy.

Despite examining more tuples, the alternative reduces total
shared-buffer accesses by approximately 82.9%.

No temporary block activity is reported.

##### Cost and Cardinality Estimates

| Metric | Default | Modified |
|---|---:|---:|
| Estimated total cost | 71032.60 | 169872.89 |
| Estimated rows entering final aggregation | 6118 | 6118 |
| Actual rows entering final aggregation | 5924 | 5924 |
| Final result rows | 4 | 4 |

The alternative has an estimated total cost approximately
139% higher than the default plan.

Despite this higher estimated cost, its measured runtime
is approximately 88.85% lower.

##### Interpretation and Conclusion

The alternative produces a substantial performance improvement
while retaining parallel execution.

Potential contributors include:

- elimination of repeated supplier-driven index searches;
- reduced shared-buffer accesses;
- improved data-access locality;
- parallel scanning of the largest relation;
- cooperative construction of the customer-orders hash table;
- elimination of temporary-file activity.

Unlike Q18, the original cardinality estimates at the main
execution bottleneck are relatively accurate.

The observed cost-performance discrepancy therefore cannot
be explained solely by a large cardinality estimation error
at that bottleneck.

However, the experiment changes several related planner
decisions simultaneously, preventing attribution of the
improvement to an individual decision.

A controlled serial execution of the original join strategy
is required to investigate the contribution of repeated
parallel computation.

---

#### Experiment 2 — Original Join Strategy Without Parallelism

##### Planner Decision Under Test

Retain the original join order, join methods, access paths,
and memoization strategy while disabling parallel execution.

Only the parallelism advice is modified.

##### Alternative Advice

```text
JOIN_ORDER(customer n2 orders (supplier n1 lineitem))
NESTED_LOOP_PLAIN(orders lineitem)
NESTED_LOOP_MEMOIZE(n1)
HASH_JOIN(n2 (supplier lineitem n1))
SEQ_SCAN(customer n2)
INDEX_SCAN(orders public.idx_orders_custkey
           supplier public.supplier_pkey
           n1 public.nation_pkey
           lineitem public.idx_lineitem_suppkey)
NO_GATHER(supplier lineitem orders customer n1 n2)
```

All 18 supplied advice constraints matched successfully.

[Alternative advice](tpch/experiments/q07/serial_original_joins/advice.txt)

##### Hypothesis

If repeated parallel computation is the dominant contributor
to the default plan's inefficiency, serial execution should
recover a substantial fraction of the improvement observed
in Experiment 1.

Otherwise, the modified access path and join strategy may
be necessary to achieve the larger improvement.

##### Runtime Results

| Measurement | Execution Time (ms) |
|---|---:|
| Run 1 | 7794.789 |
| Run 2 | 7514.679 |
| Run 3 | 7914.641 |
| Median | 7794.789 |
| Runtime reduction against baseline | 12.73% |
| Speedup against baseline | 1.15x |

[Experiment results](tpch/results/sf1/experiments/q07/serial_original_joins/)

##### Actual Execution Behavior

The original supplier branch executes once rather than
three times.

The number of lineitem index searches decreases from 2,394
to 798.

However, the supplier-driven Index Scan remains expensive:

```text
Index Scan using idx_lineitem_suppkey on lineitem
Actual Rows: 182.59
Loops: 798
Index Searches: 798
Buffers: shared hit=67579 read=412461
```

The supplier branch completes in approximately 6377.369 ms.

The top-level Hash Join still uses a two-batch hash table
and reports temporary-file activity.

| Lineitem Index Scan Metric | Default | Serial |
|---|---:|---:|
| Index searches | 2394 | 798 |
| Shared buffer hits | 1017441 | 67579 |
| Shared buffer reads | 422681 | 412461 |
| Total shared buffer accesses | 1440122 | 480040 |

Although index searches decrease by approximately 66.7%,
shared-buffer reads at this operation decrease by only
approximately 2.4%.

This suggests that repeated accesses in the original
parallel plan benefited substantially from shared-buffer
reuse.

Shared-buffer reads do not necessarily correspond to
physical disk reads because of operating-system caching.

##### Interpretation and Conclusion

Disabling parallelism produces a modest runtime improvement,
but does not approach the performance of Experiment 1.

The serial configuration recovers approximately 14.3% of
the absolute runtime savings observed in Experiment 1.

The lineitem-driven Hash Join alternative remains approximately
7.82 times faster than the serial original plan.

Unlike Q18, eliminating repeated parallel computation alone
does not recover most of the observed performance improvement.

The results suggest that the interaction between access-path
selection, join strategy, and parallel execution is particularly
important for Q07.

---

#### Combined Q07 Findings

##### Runtime and Cost Comparison

| Configuration | Estimated Cost | Median Runtime (ms) | Runtime Reduction |
|---|---:|---:|---:|
| Default PostgreSQL plan | 71032.60 | 8931.804 | -- |
| Exp. 1: Lineitem-driven Hash Join | 169872.89 | 996.315 | 88.85% |
| Exp. 2: Serial original joins | 83517.73 | 7794.789 | 12.73% |

Both alternative plans have higher estimated costs than
the default plan, despite achieving lower measured runtimes.

##### Execution Behavior Comparison

| Metric | Default | Exp. 1 | Exp. 2 |
|---|---:|---:|---:|
| Workers launched | 2 | 2 | 0 |
| Lineitem index searches | 2394 | 0 | 798 |
| Orders index searches | 12008 | 12008 | 12008 |
| Shared buffer hits | 1114738 | 102926 | 165712 |
| Shared buffer reads | 487270 | 171486 | 475538 |
| Total shared buffer accesses | 1602008 | 274412 | 641250 |
| Temporary blocks read | 2220 | 0 | 987 |
| Temporary blocks written | 2220 | 0 | 987 |
| Rows entering final aggregation | 5924 | 5924 | 5924 |
| Final result rows | 4 | 4 | 4 |

Runtime values represent medians of three measured executions.
Execution behavior metrics are obtained from individual
representative measured plans.

The representative baseline execution took 10653.759 ms,
while the historical baseline median was 8931.804 ms.

##### Key Findings

1. Sequential access can substantially outperform selective
   indexed access despite examining more tuples.

2. Relatively accurate cardinality estimates do not guarantee
   that the selected execution plan is the fastest available
   alternative.

3. Parallel execution is highly effective when expensive work
   is distributed rather than independently repeated.

4. Eliminating redundant parallel computation alone does not
   explain the full improvement observed in Q07.

5. PostgreSQL's memoization strategy performs as predicted
   and is successfully retained across all configurations.

##### Limitations and Next Steps

The comparison currently uses a historical baseline.

The effects of access-path selection, join ordering, join
methods, and parallel hash-table construction have not been
independently isolated.

Complete result equivalence must also be verified beyond
matching result cardinalities.

Further investigation will focus on fresh performance
measurements, result equivalence, index and sequential scan
costing, and the costing of parallel join strategies.

> **Post-validation note:** Fresh interleaved measurements
> reproduced the substantial performance improvement of
> the lineitem-driven Hash Join alternative, achieving an
> 88.19% runtime reduction and an 8.47x speedup.
> Complete result equivalence was also verified.
> See Sections 8.9 and 8.10.

---

## 8. Cross-Query Findings

This section synthesizes observations from the five alternative
execution configurations evaluated across TPC-H Queries 18 and 07.

Sections 8.1–8.8 document findings from the initial exploratory
experiments, which compared alternative configurations against
previously collected baseline measurements.

Section 8.9 presents subsequent performance validation and
result-equivalence verification, while Section 8.10 revises the
overall conclusions in light of the validation results.

### 8.1. Estimated Cost and Actual Performance

| Query | Configuration | Estimated Cost | Median Runtime (ms) | Runtime Reduction |
|---|---|---:|---:|---:|
| Q18 | Default | 673454.54 | 10302.192 | -- |
| Q18 | Sequential subquery scan | 770168.10 | 10378.474 | -0.74% |
| Q18 | Subquery-first indexed joins | 889761.04 | 6394.593 | 37.93% |
| Q18 | Serial original joins | 731177.41 | 6609.878 | 35.84% |
| Q07 | Default | 71032.60 | 8931.804 | -- |
| Q07 | Lineitem-driven Hash Join | 169872.89 | 996.315 | 88.85% |
| Q07 | Serial original joins | 83517.73 | 7794.789 | 12.73% |

Four of the five alternative configurations produced lower
median execution times than their corresponding default plans.

Three configurations exceeded the project's initial 20%
runtime-improvement threshold for deeper investigation.

The best observed speedups were:

- Q18: approximately 1.61x.
- Q07: approximately 8.96x.

In both queries, the best-performing alternative received a
higher estimated cost than the default plan.

PostgreSQL's cost units are not equivalent to milliseconds.
The relevant observation is that the estimated relative
ordering of these plans differs from their measured runtime
ordering under the tested conditions.

### 8.2. Cardinality Estimation

Q18 exhibits a substantial cardinality estimation error in
its aggregate subquery.

| Metric | Estimated Rows | Actual Rows |
|---|---:|---:|
| Q18 qualifying subquery groups | 125605 | 57 |
| Q07 supplier-nation join | 800 | 798 |
| Q07 lineitem index lookup | 184 | 182.59 |
| Q07 supplier branch | 147022 | 145703 |

Q18 overestimates the number of groups satisfying its
aggregate predicate by approximately 2,204 times.

This error persists across all tested Q18 execution strategies
and may influence subsequent join and access-path costing.

In contrast, Q07's estimates at the original execution
bottleneck are relatively accurate.

Nevertheless, Q07 exhibits a substantially larger observed
performance discrepancy.

These observations suggest that large cardinality estimation
errors are not a necessary condition for substantial
cost-performance discrepancies.

The respective contributions of statistics, data distribution,
selectivity estimation, and cost-model assumptions require
further implementation-level investigation.

### 8.3. Parallel Execution and Redundant Computation

Both default plans contain expensive inner branches that
are independently executed by each participating process.

In Q18, each process independently scans and aggregates the
entire lineitem relation.

In Q07, each process independently performs supplier-driven
lineitem index searches and constructs a hash table.

Disabling parallelism while preserving the original join
strategies produces contrasting results:

| Metric | Q18 | Q07 |
|---|---:|---:|
| Default median runtime (ms) | 10302.192 | 8931.804 |
| Serial original runtime (ms) | 6609.878 | 7794.789 |
| Best alternative runtime (ms) | 6394.593 | 996.315 |
| Runtime reduction from serial execution | 35.84% | 12.73% |
| Fraction of best observed runtime savings recovered | 94.5% | 14.3% |

For Q18, serial execution recovers most of the observed
improvement achieved by the best alternative.

For Q07, serial execution recovers only a small fraction
of the observed improvement.

These fractions are descriptive comparisons of measured
runtime savings, not independent causal decompositions.

The results suggest that parallelism placement and the
distribution of expensive work are more important than
the presence or absence of parallelism alone.

Q18 benefits from eliminating repeated aggregation, whereas
Q07 achieves its best performance through parallel sequential
scanning and cooperative hash-table construction.

### 8.4. Access Paths and Join Strategies

The two case studies demonstrate contrasting trade-offs
between indexed and sequential access.

In Q18, replacing the ordered index scan with a sequential
scan substantially reduces scanning work but introduces
memory-intensive aggregation and sorting operations.

The resulting temporary-file activity appears to offset
the potential runtime improvement.

In Q07, replacing repeated indexed access with a parallel
sequential scan substantially reduces shared-buffer accesses,
despite examining more tuples.

The alternative join strategy also enables cooperative
hash-table construction and eliminates temporary-file
activity.

| Metric | Q18 Default | Q18 Best | Q07 Default | Q07 Best |
|---|---:|---:|---:|---:|
| Shared buffer accesses | 422971 | 129888 | 1602008 | 274412 |
| Temporary blocks read | 1875 | 0 | 2220 | 0 |
| Temporary blocks written | 1881 | 0 | 2220 | 0 |

These observations suggest that access-path selection should
be understood in the context of subsequent operators,
including joins, aggregation, sorting, and parallel execution.

Neither sequential scanning nor indexed access is universally
preferable.

### 8.5. Memory and Temporary-File Activity

The experiments expose the importance of memory-intensive
execution operators.

Q18's sequential-scan alternative introduces substantial
temporary-file activity through partial hash aggregation
and external merge sorting.

Q07's default and serial-original plans use two-batch hash
tables, while the lineitem-driven alternative uses single-batch
hash tables and reports no temporary-file activity.

Temporary-file activity is therefore a potentially important
contributor to performance differences in both queries.

However, memory settings were not independently varied during
these experiments.

The precise contribution of memory constraints cannot be
established from the current measurements.

Controlled experiments involving `work_mem` and
`hash_mem_multiplier` are deferred to future work.

### 8.6. Machine- and Cache-Dependent Behavior

The measurements were collected on a single machine and
PostgreSQL development build using TPC-H Scale Factor 1.

Observed performance depends on factors including:

- processor and memory characteristics;
- available PostgreSQL shared buffers;
- operating-system page caching;
- index and heap-page access patterns;
- parallel worker scheduling;
- available memory for individual execution operators.

Shared-buffer hits and reads provide evidence about database
block accesses, but do not directly quantify physical disk I/O.

The results should therefore not be generalized to all
hardware configurations, PostgreSQL versions, or dataset sizes.

### 8.7. Effectiveness of pg_plan_advice

The experiments demonstrate the usefulness of `pg_plan_advice`
as an investigative tool for PostgreSQL's optimizer.

The extension allows alternative execution strategies to be
evaluated without modifying the logical SQL query, schema,
indexes, or database contents.

Its generated advice exposes planner decisions involving:

- join ordering;
- join methods;
- access paths;
- memoization;
- parallel execution.

Advice feedback also provides a mechanism for detecting
incompatible or unsuccessful constraints.

For example, the initial Q18 access-path experiment exposed
an incompatibility with the original Gather Merge advice.

Removing that constraint allowed PostgreSQL to generate
a compatible alternative strategy.

All five final alternative configurations successfully
matched their supplied advice constraints.

The extension is therefore useful not only for constructing
alternative plans, but also for conducting systematic
comparisons of optimizer decisions.

### 8.8. Overall Findings

The experimental results support three primary observations:

1. PostgreSQL's estimated plan-cost ordering can differ
   substantially from measured execution performance under
   the tested conditions.

2. The effectiveness of an execution strategy depends on
   interactions between cardinality estimates, access paths,
   join methods, memory-intensive operations, and the
   distribution of parallel work.

3. `pg_plan_advice` provides a practical mechanism for
   investigating these interactions through controlled
   modifications of planner decisions.

These experiments are exploratory case studies rather than
an exhaustive evaluation of PostgreSQL's optimizer.

The next phase will validate the observed performance
differences, verify complete result equivalence, and
investigate the PostgreSQL source code responsible for
the relevant planner decisions.

### 8.9. Performance Validation and Result Verification

#### Objective

The initial experiments compared alternative execution plans
against previously collected default baseline measurements.

Although this methodology identified promising alternative
configurations, differences in runtime conditions between
measurement sessions could influence the observed improvements.

A separate validation experiment was therefore conducted to:

- evaluate the reproducibility of the observed performance
  improvements;
- compare default and alternative plans under more comparable
  runtime conditions;
- verify complete query result equivalence;
- record relevant PostgreSQL configuration parameters.

The validation was conducted on December 4, 2026.

#### Validation Methodology

A dedicated validation script was developed:

[`validate_experiments.py`](scripts/validate_experiments.py)

All seven configurations were evaluated:

- Q18 default and three alternative configurations;
- Q07 default and two alternative configurations.

Each configuration received one warm-up execution followed
by three measured executions.

Unlike the initial experiments, measurements were interleaved
using rotating execution orders.

For example, Q07 used the following measured execution order:

| Round | First | Second | Third |
|---|---|---|---|
| 1 | Default | Hash Join | Serial original |
| 2 | Hash Join | Serial original | Default |
| 3 | Serial original | Default | Hash Join |

This methodology reduces systematic measurement-order bias
but does not eliminate differences in caching, system load,
or other runtime conditions.

For Q18, three measured rounds across four configurations
provide only a partial rotation of the execution order.

All measured configurations use identical instrumentation:

```sql
EXPLAIN (ANALYZE, COSTS ON, BUFFERS, PLAN_ADVICE)
```

The validation script checks:

- successful SQL execution;
- expected advice feedback counts;
- successful matching of all supplied advice constraints;
- absence of disabled plan nodes;
- availability of execution-time measurements.

Historical experimental results are preserved separately
from the validation results.

[Validation script](scripts/validate_experiments.py)

[Validation results](tpch/results/sf1/validation/)

#### PostgreSQL Configuration

The validation was performed using PostgreSQL 20devel
on an Apple Silicon ARM64 machine.

Relevant configuration parameters were recorded:

| Parameter | Value |
|---|---:|
| shared_buffers | 128 MiB |
| effective_cache_size | 4 GiB |
| work_mem | 4 MiB |
| hash_mem_multiplier | 2 |
| seq_page_cost | 1.0 |
| random_page_cost | 4.0 |
| cpu_tuple_cost | 0.01 |
| cpu_index_tuple_cost | 0.005 |
| cpu_operator_cost | 0.0025 |
| parallel_setup_cost | 1000 |
| parallel_tuple_cost | 0.1 |
| max_parallel_workers | 8 |
| max_parallel_workers_per_gather | 2 |
| parallel_leader_participation | on |
| jit | off |

The `effective_cache_size` parameter represents a planner
assumption about available caching rather than allocated
cache memory.

[Validation metadata](tpch/results/sf1/validation/metadata.txt)

#### Fresh Performance Measurements

| Query | Configuration | Run 1 (ms) | Run 2 (ms) | Run 3 (ms) | Median (ms) |
|---|---|---:|---:|---:|---:|
| Q18 | Default | 10648.174 | 7960.348 | 7925.855 | 7960.348 |
| Q18 | Sequential subquery scan | 10289.442 | 10231.403 | 7626.011 | 10231.403 |
| Q18 | Subquery-first indexed joins | 9153.300 | 8814.826 | 6930.620 | 8814.826 |
| Q18 | Serial original joins | 9633.466 | 8612.747 | 7193.864 | 8612.747 |
| Q07 | Default | 8376.299 | 12611.715 | 8188.304 | 8376.299 |
| Q07 | Lineitem-driven Hash Join | 989.212 | 1078.032 | 982.252 | 989.212 |
| Q07 | Serial original joins | 6867.575 | 7309.630 | 6237.227 | 6867.575 |

[Performance summary](tpch/results/sf1/validation/performance_summary.csv)

#### Historical and Fresh Performance Comparison

| Query | Configuration | Historical Median (ms) | Fresh Median (ms) | Historical Reduction | Fresh Reduction |
|---|---|---:|---:|---:|---:|
| Q18 | Default | 10302.192 | 7960.348 | -- | -- |
| Q18 | Sequential subquery scan | 10378.474 | 10231.403 | -0.74% | -28.53% |
| Q18 | Subquery-first indexed joins | 6394.593 | 8814.826 | 37.93% | -10.73% |
| Q18 | Serial original joins | 6609.878 | 8612.747 | 35.84% | -8.20% |
| Q07 | Default | 8931.804 | 8376.299 | -- | -- |
| Q07 | Lineitem-driven Hash Join | 996.315 | 989.212 | 88.85% | 88.19% |
| Q07 | Serial original joins | 7794.789 | 6867.575 | 12.73% | 18.01% |

Runtime reductions are calculated relative to the default
median within the corresponding measurement session.

Negative reductions indicate slower execution.

#### Q07: Reproducible Performance Improvement

The lineitem-driven Hash Join alternative reproduces the
substantial performance improvement observed during the
initial experiments.

| Metric | Historical | Fresh |
|---|---:|---:|
| Default median (ms) | 8931.804 | 8376.299 |
| Alternative median (ms) | 996.315 | 989.212 |
| Runtime reduction | 88.85% | 88.19% |
| Speedup | 8.96x | 8.47x |

The alternative median changes by less than 1% between
the two measurement sessions.

All three fresh executions of the alternative complete
in approximately one second, despite considerable
variability in default-plan execution times.

The serial original configuration also produces a lower
median runtime than the fresh default configuration,
but remains substantially slower than the lineitem-driven
Hash Join alternative.

These results provide evidence that the substantial Q07
performance improvement is reproducible under the tested
conditions.

The individual contributions of sequential access, join
selection, parallel execution, and hash-table construction
remain to be independently isolated.

Q07 therefore becomes the primary reproducible performance
case study of the investigation.

#### Q18: Performance Variability and Non-Reproduced Improvement

The substantial Q18 runtime improvements observed during
the initial experiments were not reproduced in the fresh
median-based comparison.

The default median decreased from 10302.192 ms to
7960.348 ms.

Meanwhile, the median execution times of both serial
alternatives increased.

None of the three alternative configurations outperformed
the fresh default median.

However, examination of individual measurements reveals
that the indexed-join and serial-original alternatives
both outperform the default in rounds 1 and 3.

The relative performance ranking is therefore not stable
across individual rounds or measurement sessions.

Because execution order varies between rounds, these
observations should not be interpreted as fully controlled
paired comparisons.

#### Q18 Execution Plan Consistency

The measured validation plans were inspected to determine
whether changes in planner decisions explain the observed
runtime variability.

| Metric | Historical | Fresh |
|---|---:|---:|
| Default estimated total cost | 673454.54 | 673454.54 |
| Indexed joins estimated total cost | 889761.04 | 889761.04 |
| Serial original estimated total cost | 731177.41 | 731177.41 |
| Default workers launched | 2 | 2 |
| Default subquery loops | 3 | 3 |
| Serial subquery loops | 1 | 1 |
| Estimated qualifying subquery groups | 125605 | 125605 |
| Actual qualifying subquery groups | 57 | 57 |

The inspected plan structures, cost estimates, cardinalities,
and parallel worker participation remain consistent.

The default plan continues to independently execute the
expensive subquery across three participating processes.

Both serial alternatives continue to execute the subquery
only once.

Despite these consistent execution strategies, the underlying
index scan and aggregation completion times vary substantially.

##### Subquery Index Scan Completion Times

| Configuration | Historical Representative (ms) | Fresh Run 1 (ms) | Fresh Run 2 (ms) | Fresh Run 3 (ms) |
|---|---:|---:|---:|---:|
| Default | 5426.860 | 5722.332 | 4235.407 | 4239.733 |
| Indexed joins | 3270.868 | 4758.705 | 4488.072 | 3838.972 |
| Serial original | 3139.523 | 4634.014 | 4312.541 | 3619.548 |

##### Subquery GroupAggregate Completion Times

| Configuration | Historical Representative (ms) | Fresh Run 1 (ms) | Fresh Run 2 (ms) | Fresh Run 3 (ms) |
|---|---:|---:|---:|---:|
| Default | 9922.317 | 10243.040 | 7636.395 | 7620.471 |
| Indexed joins | 6345.200 | 9109.023 | 8768.109 | 6885.078 |
| Serial original | 6120.685 | 8943.608 | 8105.412 | 6675.781 |

These are inclusive node completion times, averaged across
execution loops where applicable. They are not independent
operator runtimes and should not be summed.

The observed variability is concentrated substantially
within the expensive subquery operations, despite consistent
row counts and execution strategies.

Potential contributors include:

- PostgreSQL shared-buffer cache conditions;
- operating-system page caching;
- CPU utilization and scheduling;
- memory pressure;
- background system activity;
- differences in measurement ordering.

These factors were not independently measured or controlled,
so the precise cause of the runtime variability remains
unresolved.

The Q18 results also demonstrate that reducing total
computational work does not necessarily reduce wall-clock
execution time.

Although the default plan performs approximately three
times as many subquery row visits, the participating
processes execute concurrently and may benefit from
shared cached pages.

The original observations about redundant computation,
aggregation spills, and cardinality estimation remain valid.

However, the validation does not establish a reproducible
runtime advantage for any Q18 alternative.

#### Complete Result-Equivalence Verification

Successful execution under `EXPLAIN ANALYZE` does not
independently establish the correctness of returned values,
because the query results are not returned to the client.

A separate result-verification procedure was therefore
implemented.

For each configuration:

1. Load `pg_plan_advice`.
2. Apply the corresponding advice, or empty advice for
   the default configuration.
3. Generate and validate the execution plan.
4. Execute the original SQL query without EXPLAIN.
5. Save the complete query output as CSV.
6. Compare the output against the corresponding default
   query result.

The comparison uses a multiset of result records, preserving
duplicate rows while ignoring differences in output ordering.

This line-based comparison is appropriate for the single-line
CSV records produced by the two tested queries.

Expected result cardinalities are also independently checked.

| Query | Configuration | Expected Rows | Actual Rows | Matches Default | Status |
|---|---|---:|---:|---|---|
| Q18 | Default | 57 | 57 | True | PASS |
| Q18 | Sequential subquery scan | 57 | 57 | True | PASS |
| Q18 | Subquery-first indexed joins | 57 | 57 | True | PASS |
| Q18 | Serial original joins | 57 | 57 | True | PASS |
| Q07 | Default | 4 | 4 | True | PASS |
| Q07 | Lineitem-driven Hash Join | 4 | 4 | True | PASS |
| Q07 | Serial original joins | 4 | 4 | True | PASS |

All seven configurations passed verification.

All five alternative configurations returned complete
query results equivalent to their corresponding default
configurations.

[Verification summary](tpch/results/sf1/validation/verification_summary.csv)

The complete result outputs and verification plans are
preserved within the corresponding validation directories.

This establishes result equivalence between the tested
execution strategies. It does not independently establish
correctness against official TPC-H reference answers.

The verification plan is generated immediately before
the result-producing SELECT in the same session with
identical advice settings.

#### Validation Limitations

- Only three measured executions per configuration were
  performed in each measurement session.
- The experiments do not establish statistical significance.
- Rotating execution order reduces but does not eliminate
  cache-related measurement bias.
- System load, CPU frequency, and physical I/O were not
  independently monitored.
- Experiments were conducted on a general-purpose machine
  rather than a dedicated benchmarking server.
- Complete result equivalence was checked against default
  execution rather than official reference answers.
- The experiments are limited to one PostgreSQL development
  build and TPC-H Scale Factor 1.
- The precise cause of Q18's runtime variability remains
  unresolved.

Both successful and unsuccessful validation outcomes are
retained to avoid selectively reporting favorable results.

---

### 8.10. Revised Cross-Query Conclusions

The validation results refine the findings from the initial
exploratory experiments.

| Finding | Q18 | Q07 |
|---|---|---|
| Initial best alternative speedup | 1.61x | 8.96x |
| Fresh best alternative speedup | 0.92x | 8.47x |
| Substantial improvement reproduced | No | Yes |
| Complete result equivalence | Verified | Verified |
| Cardinality estimates at original bottleneck | Highly inaccurate | Relatively accurate |
| Primary execution issue investigated | Repeated aggregation | Repeated indexed access |
| Final performance conclusion | Runtime-sensitive | Reproducible improvement |

The investigation supports the following conclusions:

1. **Estimated plan costs can disagree substantially with
   measured execution performance.**

   Q07 provides a reproducible example in which PostgreSQL
   assigns a substantially higher estimated cost to an
   alternative plan that executes more than eight times
   faster under the tested conditions.

2. **Cardinality estimation errors are not the only potential
   source of inefficient planner decisions.**

   Q18 exhibits approximately 2,204-fold overestimation
   of qualifying subquery groups.

   Q07 exhibits relatively accurate cardinality estimates
   at its original execution bottleneck, yet demonstrates
   a substantially larger reproducible performance discrepancy.

3. **Parallel execution must be evaluated in the context
   of the work being distributed or repeated.**

   Both default plans independently execute expensive
   inner branches across participating processes.

   However, reducing repeated work does not necessarily
   guarantee lower wall-clock execution time.

4. **Access-path and join decisions interact with subsequent
   execution operators.**

   Sequential access introduces expensive aggregation and
   sorting operations in Q18, while supporting a highly
   effective parallel Hash Join strategy in Q07.

5. **Performance validation is essential.**

   Q18 demonstrates that substantial improvements observed
   against historical baselines may not reproduce under
   fresh, more comparable measurements.

   The initial Q18 runtime reductions are therefore treated
   as exploratory observations rather than established
   performance improvements.

6. **pg_plan_advice is an effective tool for controlled
   optimizer investigation.**

   The extension enabled alternative physical execution
   strategies to be constructed, inspected, and evaluated
   without modifying the original SQL queries or database
   schema.

   All five tested alternative configurations successfully
   matched their supplied advice and produced equivalent
   query results.

#### Transition to Source-Code Investigation

The experimental phase is complete.

Further investigation will focus on the PostgreSQL
implementation responsible for the observed planner decisions:

- index scan and sequential scan costing;
- Nested Loop and Hash Join costing;
- parallel path costing and repeated inner-plan execution;
- grouped-result and aggregate-predicate selectivity
  estimation.

Q07 will serve as the primary reproducible performance
case study.

Q18 will serve as a complementary investigation of
cardinality estimation, parallel execution, aggregation
trade-offs, and performance variability.

No additional alternative execution configurations are
planned within the current project scope.

---

## 9. PostgreSQL Source-Code Investigation

### 9.1. Objective and Scope

Following the experimental and validation phases, the
PostgreSQL source code was examined to identify implementation
details relevant to the observed planner decisions.

The investigation focuses on:

- sequential and index scan costing;
- cache-aware page-fetch estimation;
- Nested Loop and Hash Join costing;
- parallel execution costing;
- aggregate cardinality and predicate selectivity estimation.

Q07 serves as the primary reproducible performance case
study, while Q18 provides a complementary investigation
of cardinality estimation and parallel execution.

The objective is to connect measured execution behavior
to the optimizer implementation, rather than modify
PostgreSQL or establish a complete causal explanation
for every performance discrepancy.

### 9.2. Relevant Source Files

All local source-code references correspond to PostgreSQL
20devel at commit:

590b8e89a53a4637b07cf5f4ccb290d4c29ec3b7

The source commit matches the version used for the
experimental environment. No tracked source modifications
were reported by `git diff --stat` during the final inspection.

Relevant implementation locations include:

- `planner.c`, lines 4005-4012: ordinary GROUP BY
  cardinality estimation.
- `costsize.c`, lines 2986-3002: application of HAVING
  predicate selectivity to aggregate output cardinality.
- `costsize.c`, lines 781-787: interpolation between
  correlated and uncorrelated index-access costs.

| Source File | Relevant Functions |
|---|---|
| `src/backend/optimizer/path/costsize.c` | `cost_seqscan`, `cost_index`, `index_pages_fetched`, `get_parallel_divisor`, `initial_cost_nestloop`, `initial_cost_hashjoin`, `cost_agg` |
| `src/backend/optimizer/plan/planner.c` | `get_number_of_groups` |
| `src/backend/utils/adt/selfuncs.c` | `estimate_num_groups`, `scalarineqsel_wrapper` |
| `src/include/utils/selfuncs.h` | `DEFAULT_INEQ_SEL` |

Public PostgreSQL source documentation is used as
supplementary evidence where necessary.

### 9.3. Relation Statistics

The PostgreSQL catalogs were inspected to retrieve relation
size estimates, distinct-value estimates, and physical
correlation statistics.

No statistics were modified during this investigation.

| Relation | Pages | Estimated Tuples |
|---|---:|---:|
| lineitem | 112600 | 6000664 |
| idx_lineitem_suppkey | 5203 | 6000664 |

| Column | Estimated Distinct Values | Correlation |
|---|---:|---:|
| l_orderkey | 376816 | 1.0 |
| l_suppkey | 10013 | -0.0013945384 |
| l_shipdate | 2507 | 0.0027030103 |

The lineitem relation exhibits strong physical correlation
with its order key but almost no correlation with its
supplier key.

These statistics are relevant to the ordered primary-key
scan in Q18 and the supplier-driven index scans in Q07.

[Relation statistics](tpch/results/sf1/source_analysis/relation_statistics.txt)

### 9.4. Sequential Scan Costing

#### Implementation

The `cost_seqscan()` function calculates sequential scan
cost using separate disk and CPU components.

The estimated disk cost is calculated as:

```c
disk_run_cost = spc_seq_page_cost * baserel->pages;
```

The CPU cost includes tuple processing and restriction
predicate evaluation:

```c
cpu_per_tuple = cpu_tuple_cost + qpqual_cost.per_tuple;
cpu_run_cost = cpu_per_tuple * baserel->tuples;
```

Target-list evaluation costs are additionally included
when applicable.

For parallel scans, CPU costs are divided by a parallel
divisor, but estimated disk costs remain unchanged.

The implementation assumes that existing operating-system
prefetching limits the additional amortization of I/O
costs through parallel execution.

#### Parallel Divisor

The `get_parallel_divisor()` function incorporates the
number of planned workers and an estimated contribution
from the leader process.

The leader contribution is calculated as:

```c
leader_contribution = 1.0 - (0.3 * path->parallel_workers);
```

With two parallel workers and leader participation enabled:

    parallel_divisor = 2 + (1 - 0.3 * 2)
                     = 2.4

#### Q07 Numerical Reconstruction

The alternative Q07 plan reports:

```text
Parallel Seq Scan on lineitem
(cost=0.00..150104.15 rows=766736 width=24)
```

Relevant statistics and configuration parameters:

| Parameter | Value |
|---|---:|
| Estimated relation pages | 112600 |
| Estimated relation tuples | 6000664 |
| seq_page_cost | 1.0 |
| cpu_tuple_cost | 0.01 |
| cpu_operator_cost | 0.0025 |
| Parallel divisor | 2.4 |

The shipping-date restriction contains two comparison
operations.

The estimated scan cost can therefore be reconstructed:

    Disk cost = 112600 * 1.0
              = 112600.00

    CPU cost per tuple = 0.01 + 2 * 0.0025
                       = 0.015

    Parallel CPU cost = (6000664 * 0.015) / 2.4
                      = 37504.15

    Total scan cost = 112600.00 + 37504.15
                    = 150104.15

| Metric | Cost |
|---|---:|
| Reconstructed total cost | 150104.15 |
| Reported total cost | 150104.15 |
| Difference at displayed precision | 0.00 |

Approximately 75% of the sequential scan's estimated cost
is attributable to the disk-cost component.

This reconstruction establishes a direct connection between
the PostgreSQL implementation and the observed Q07 plan cost.

It does not independently establish whether the underlying
disk-cost assumptions accurately represent runtime behavior
on the experimental machine.

### 9.5. Index Scan and Cache-Aware Costing

#### Repeated Index Scans

The `cost_index()` function accounts for repeated index
scans by estimating page fetches across multiple executions.

For the uncorrelated-access case, the estimated number of
tuple fetches is multiplied by the scan loop count before
calling `index_pages_fetched()`.

The resulting I/O cost is divided by the loop count to
obtain an average estimated cost per scan.

```c
pages_fetched = index_pages_fetched(
    tuples_fetched * loop_count,
    baserel->pages,
    (double) index->pages,
    root
);

max_IO_cost =
    (pages_fetched * spc_random_page_cost) / loop_count;
```

Source location: `costsize.c`, approximately lines 670-712
in the experimental source version.

This accounts for potential page reuse across repeated
index scans rather than treating every scan as an
independent uncached operation.

#### Page-Fetch Estimation

The `index_pages_fetched()` function implements a
Mackert-Lohman page-fetch estimation model.

The estimated cache capacity available to a relation is
calculated using its share of competing relation and
index pages:

    b = effective_cache_size * T / total_pages

Where:

- T is the relation size in pages;
- total_pages represents estimated competing pages;
- b represents the estimated cache allocation.

When the estimated cache allocation can accommodate the
relation, the page-fetch estimate is based on:

    pages_fetched = (2 * T * tuples_fetched)
                    / (2 * T + tuples_fetched)

The estimate is rounded and capped at the relation size
in this branch of the model.

A separate piecewise calculation is used when the relation
exceeds its estimated cache allocation.

Source location: `costsize.c`, lines 898-951.

The experimental configuration uses an effective cache
size of 4 GiB and PostgreSQL shared buffers of 128 MiB.

Effective cache size represents a planner assumption
about available caching, rather than allocated memory
or a measurement of the current cache state.

#### Physical Correlation

The index-costing implementation interpolates between
correlated and uncorrelated heap-access cost estimates:

    IO_cost = max_IO_cost
              + correlation^2
              * (min_IO_cost - max_IO_cost)

The supplier-key column has an observed correlation of
approximately -0.001395, making its squared correlation
approximately 0.000001945.

Its single-column B-tree index therefore corresponds
closely to the uncorrelated-access costing case.

The planner explicitly considers physical access locality.

#### Interpretation for Q07

The original Q07 plan estimates an individual supplier-driven
lineitem index scan at a total cost of 60.99.

The source inspection demonstrates that PostgreSQL accounts
for repeated scans, potential cache reuse, random page
costs, and physical correlation.

Consequently, the observed performance discrepancy cannot
be attributed simply to the absence of these mechanisms.

Instead, the results suggest a potential limitation in how
the combined estimation assumptions represent the workload
and its runtime conditions.

The experiments did not independently vary effective
cache size, random page cost, or other costing parameters.

The exact index scan cost and its individual components
were not fully reconstructed.

### 9.6. Nested Loop Costing

The `initial_cost_nestloop()` function includes repeated
execution of the inner path when estimating join costs.

For ordinary joins, the implementation includes:

```c
run_cost += inner_run_cost;

if (outer_path_rows > 1)
    run_cost += (outer_path_rows - 1)
                * inner_rescan_run_cost;
```

A simplified representation is:

    Join cost = outer path cost
                + inner path cost
                + repeated inner rescan costs
                + join processing costs

In the original Q07 supplier branch, PostgreSQL estimates:

| Component | Estimated Value |
|---|---:|
| Qualifying suppliers | 800 |
| Supplier-nation branch cost | 744.96 |
| Individual lineitem index scan cost | 60.99 |
| Complete supplier branch cost | 51008.94 |

Using displayed costs as an approximation:

    744.96 + 800 * 60.99 = 49536.96

This illustrates how the estimated individual index scan
cost contributes to the larger Nested Loop estimate.

It is not an exact cost reconstruction because rescan
costing and additional join CPU costs must also be
accounted for.

The implementation explicitly includes repeated inner
execution rather than ignoring it.

### 9.7. Hash Join and Parallel Hash Costing

#### Hash Construction

The `initial_cost_hashjoin()` function includes the cost
of producing the complete inner relation in the startup
cost of the join.

It additionally charges CPU costs for evaluating hash
functions and inserting tuples into the hash table.

```c
startup_cost += outer_path->startup_cost;
startup_cost += inner_path->total_cost;

startup_cost +=
    (cpu_operator_cost * num_hashclauses
     + cpu_tuple_cost)
    * inner_path_rows;
```

Source location: `costsize.c`, lines 4358-4375.

#### Q07 Supplier Hash Join Reconstruction

The alternative Q07 plan reports:

```text
Hash Join (cost=754.96..154346.96 rows=61259)
```

The estimated inner relation contains 800 rows and has
a total cost of 744.96.

There is one hash condition, while the outer sequential
scan has a startup cost of zero.

    Startup cost = 0 + 744.96
                   + 800 * (0.0025 + 0.01)

                 = 754.96

This exactly reproduces the reported startup cost.

#### Q07 Parallel Hash Join Reconstruction

The higher-level Parallel Hash Join reports:

```text
Parallel Hash Join
(cost=13963.63..167832.57 rows=2549)
```

The outer Hash Join has a startup cost of 754.96.

The customer-orders inner path has a total cost of
12583.67 and an estimated per-participant row count
of 50000.

    Startup cost = 754.96 + 12583.67
                   + 50000 * (0.0025 + 0.01)

                 = 13963.63

This also exactly reproduces the reported startup cost.

#### Parallel Hash-Table Sizing

For a shared parallel hash table, the implementation
recovers the estimated total inner cardinality by
reversing the parallel row-count adjustment:

```c
if (parallel_hash)
    inner_path_rows_total *=
        get_parallel_divisor(inner_path);
```

The resulting cardinality is used by
`ExecChooseHashTableSize()`.

The parallel hash flag allows combined hash memory
to be considered during sizing.

When multiple batches are estimated, the costing
implementation additionally charges for temporary
page reads and writes.

The observed Q07 execution behavior is consistent
with the importance of hash-table memory requirements.

| Metric | Default | Alternative |
|---|---:|---:|
| Main hash construction | Independent | Shared parallel |
| Actual hash batches | 2 | 1 |
| Temporary blocks read | 2220 | 0 |
| Temporary blocks written | 2220 | 0 |

The source confirms that PostgreSQL explicitly models
hash-table batching and incorporates parallel hash-table
sizing.

The absence of batching in the alternative may contribute
to its improved runtime, but its independent contribution
was not measured.

### 9.8. Q18 Aggregate Cardinality Estimation

#### Group Count Estimation

The planner obtains estimated group counts through
`get_number_of_groups()` and `estimate_num_groups()`.

For Q18, the relevant grouping expression is `l_orderkey`.

The PostgreSQL catalog reports an estimated distinct-value
count of 376816, compared with 1500000 actual groups.

The base relation's tuple count is relatively accurate,
but the estimated number of distinct order groups is
substantially lower than the observed count.

#### HAVING Predicate Selectivity

The aggregate subquery contains the following restriction:

```sql
HAVING SUM(l_quantity) > 300
```

PostgreSQL's default scalar inequality selectivity is
defined in `src/include/utils/selfuncs.h`:

```c
#define DEFAULT_INEQ_SEL 0.3333333333333333
```

The `scalarineqsel_wrapper()` function uses this fallback
when suitable restriction information cannot be obtained.

The aggregation-costing implementation applies estimated
HAVING selectivity to the estimated number of groups.

The observed Q18 estimate can be reconstructed as:

    Estimated qualifying groups
        = round(376816 * 0.3333333333333333)
        = 125605

This matches the cardinality estimate reported by
all tested Q18 configurations.

| Component | Estimated | Actual |
|---|---:|---:|
| Input tuples | 6000664 | 6001215 |
| Distinct groups | 376816 | 1500000 |
| HAVING selectivity | 33.333% (inferred) | 0.0038% |
| Qualifying groups | 125605 | 57 |

The numerical reconstruction strongly suggests that
the observed cardinality error arises from a combination
of underestimated distinct group counts and default
aggregate-predicate selectivity.

The resulting qualifying-group estimate is approximately
2204 times larger than the actual result.

The exact runtime function-call sequence was not traced
using a debugger, so the specific fallback execution
path remains an inference supported by the source code
and matching numerical estimates.

#### Influence on Join Selection

The large overestimation of qualifying order groups may
make repeated indexed joins appear more expensive than
they would be with the actual cardinality.

This provides a plausible explanation for the high
estimated cost of the subquery-first indexed join
configuration.

However, the fresh performance measurements did not
establish a reproducible runtime improvement for Q18.

The cardinality estimation finding should therefore
be distinguished from the performance conclusions.

### 9.9. Parallel Execution and Repeated Inner Work

The source-code investigation confirms that PostgreSQL
adjusts parallel path costs and cardinalities using
an estimated parallel divisor.

It also distinguishes ordinary hash-table construction
from shared parallel hash construction.

Both original experimental plans contain expensive inner
branches that execute independently across participating
processes.

In Q18, the complete lineitem aggregation executes three
times in the original parallel plan.

In Q07, the supplier-driven index scans and hash-table
construction are repeated across participating processes.

The successful Q07 alternative distributes the expensive
lineitem scan while retaining parallel execution.

The estimated plan costs should not be interpreted as
aggregate resource consumption summed across all processes.

Concurrent execution and shared cache reuse can affect
wall-clock performance differently from total work.

The source inspection does not establish that PostgreSQL
incorrectly omits the cost of repeated inner execution.

It instead identifies the relevant costing mechanisms
and their simplifying assumptions.

### 9.10. Summary of Implementation-Level Findings

Three plan-cost components were exactly reconstructed
at the precision displayed by EXPLAIN:

| Plan Node | Cost Component | Reconstructed | Reported |
|---|---|---:|---:|
| Q07 Parallel Seq Scan | Total cost | 150104.15 | 150104.15 |
| Q07 supplier Hash Join | Startup cost | 754.96 | 754.96 |
| Q07 Parallel Hash Join | Startup cost | 13963.63 | 13963.63 |

A fourth numerical reconstruction provides strong evidence
for the observed Q18 cardinality estimate:

    376816 * DEFAULT_INEQ_SEL = 125605.33

The source-code investigation establishes that PostgreSQL
incorporates:

- relation size and tuple-processing costs;
- parallel CPU-cost adjustments;
- estimated cache reuse across repeated scans;
- physical correlation of indexed access;
- repeated inner-path execution costs;
- hash-table construction and batching;
- group cardinality and predicate selectivity estimation.

The observed performance discrepancies are therefore
not attributable simply to the absence of these mechanisms.

Q07 suggests that the combined cost-model and cardinality
assumptions may not adequately represent the relative
runtime performance of particular execution strategies
under the tested conditions.

Q18 demonstrates a substantial cardinality estimation
error and highlights the distinction between reducing
total execution work and improving measured wall-clock
runtime.

### 9.11. Limitations

The investigation does not claim to identify a specific
PostgreSQL optimizer bug.

The following limitations remain:

- No optimizer functions were instrumented or modified.
- The exact internal runtime call paths were not traced.
- Individual cost-model parameters were not independently
  varied.
- The complete Q07 index scan and join costs were not
  reconstructed.
- The individual contributions of access paths, join
  methods, caching, memory, and parallel execution remain
  incompletely isolated.
- The unrestricted planner's complete path search and
  pruning behavior was not traced.
- Q18's initial performance improvement did not reproduce
  during validation.

The source-code findings provide implementation-level
context and plausible mechanisms for the observations,
rather than a complete causal attribution.

The experimental and source-code investigations are
complete within the scope of the project.

The remaining work is the preparation of the final
technical report.

---

## 10. Final Findings and Open Questions

This investigation demonstrates that `pg_plan_advice` is an
effective tool for evaluating alternative PostgreSQL execution
strategies and investigating optimizer decisions without
modifying the original SQL queries.

Q07 provides a reproducible example of a substantial discrepancy
between estimated plan cost and actual execution performance,
achieving an 8.47x speedup with complete result equivalence.

Q18 highlights the importance of cardinality estimation,
parallel execution, and performance variability. Its initial
runtime improvements did not reproduce during validation,
emphasizing the need for careful experimental verification.

The source-code investigation identifies relevant costing and
estimation mechanisms but does not establish a specific
optimizer defect or definitive causal explanation.

### Open Questions and Future Work

- Which cost-model assumptions contribute most significantly
  to the Q07 performance discrepancy?
- How could aggregate-predicate selectivity and distinct-value
  estimation be improved for queries such as Q18?
- How sensitive are the observed results to memory settings,
  cache conditions, hardware, and dataset scale?
- How does the planner's path generation and pruning process
  influence the availability of alternative execution strategies?
- Can similar discrepancies be identified across larger
  TPC-H datasets and other workloads, such as TPC-DS?

These questions provide directions for further investigation
beyond the scope of the current project.

The experimental and implementation-level investigations
are concluded.