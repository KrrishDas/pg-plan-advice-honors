# Investigating PostgreSQL Query Planner Decisions Using `pg_plan_advice`

**CS 564 Honors Project — Fall 2026**  
**Author:** Krrish Das  
**University:** University of Wisconsin–Madison  
**Supervisor:** Professor Paris Koutris

## Final Report

The completed technical report is available here:

**[Read the Final Research Report (PDF)](report/main.pdf)**

The detailed experimental history, implementation-level
investigation, and supporting observations are documented in:

**[Experiment Log](experiment_log.md)**

## Project Overview

This project investigates how PostgreSQL's query optimizer
selects execution plans and how `pg_plan_advice` can be used
to inspect, modify, and evaluate those planner decisions.

The primary research question is:

> How can `pg_plan_advice` be used to identify and analyze
> cases where PostgreSQL selects a slower execution plan
> than an available alternative, and what characteristics
> of PostgreSQL's statistics, cardinality estimates, or
> cost model contribute to those choices?

The investigation combines benchmark experimentation,
execution-plan analysis, performance validation, and
PostgreSQL source-code inspection.

All 22 TPC-H queries were evaluated at Scale Factor 1.
Two queries, Q07 and Q18, were selected for detailed
investigation, with five alternative execution
configurations evaluated in total.

The project is intended as an investigation of PostgreSQL
planner behavior rather than an official TPC-H performance
benchmark.

## Key Findings

### Q07 — Access-Path Selection and Parallel Hash Joins

Replacing repeated supplier-driven index scans with a
Parallel Seq Scan and Parallel Hash Join produced a
substantial and reproducible performance improvement.

- **8.47x validated speedup**
- **88.19% reduction in median execution time**
- Approximately 82.9% fewer shared-buffer accesses
  in the representative exploratory plans
- Elimination of temporary block activity
- Complete result equivalence with the default plan

Despite its improved performance, the alternative plan
received an estimated total cost approximately 139%
higher than the default plan.

The cardinality estimates at the original execution
bottleneck were relatively accurate, suggesting that
large cardinality estimation errors are not necessary
for substantial cost-performance discrepancies.

### Q18 — Cardinality Estimation and Parallel Execution

Q18 exhibited a substantial cardinality estimation error
within its aggregate subquery.

PostgreSQL estimated that 125,605 order groups would
satisfy the aggregate predicate, while only 57 groups
actually qualified.

- Approximately **2,204x cardinality overestimation**
- Repeated subquery execution across three participating
  processes in the default plan
- Initial runtime reduction of 37.93% for the
  subquery-first indexed join alternative
- Initial performance improvements did not reproduce
  during fresh validation
- Complete result equivalence across all tested plans

The results demonstrate that reducing total computational
work does not necessarily produce a reduction in
wall-clock execution time.

### Implementation-Level Investigation

The PostgreSQL source-code investigation examined:

- sequential and index scan costing;
- cache-aware page-fetch estimation;
- physical correlation and access locality;
- Nested Loop and Hash Join costing;
- parallel execution and shared hash-table construction;
- grouped-result cardinality estimation;
- aggregate-predicate selectivity.

Three plan-cost components were reconstructed exactly
at the precision displayed by `EXPLAIN`:

| Plan Node | Cost Component | Reconstructed Cost |
|---|---|---:|
| Q07 Parallel Seq Scan | Total cost | 150,104.15 |
| Q07 Supplier Hash Join | Startup cost | 754.96 |
| Q07 Parallel Hash Join | Startup cost | 13,963.63 |

A numerical reconstruction also provided a plausible
explanation for Q18's cardinality estimation error
through distinct-value estimation and PostgreSQL's
default scalar inequality selectivity.

The investigation identifies relevant implementation
mechanisms without claiming to establish a specific
PostgreSQL optimizer defect.

## Performance Results

The following results are from the fresh interleaved
validation experiment conducted on December 4, 2026.

Each configuration received one warm-up execution and
three measured executions.

| Query | Configuration | Median (ms) | Speedup |
|---|---|---:|---:|
| Q07 | Default | 8,376.299 | 1.00x |
| Q07 | Lineitem-driven Hash Join | 989.212 | 8.47x |
| Q07 | Serial original joins | 6,867.575 | 1.22x |
| Q18 | Default | 7,960.348 | 1.00x |
| Q18 | Sequential subquery scan | 10,231.403 | 0.78x |
| Q18 | Subquery-first indexed joins | 8,814.826 | 0.90x |
| Q18 | Serial original joins | 8,612.747 | 0.92x |

Speedup is calculated relative to the corresponding
default plan's median execution time.

All five alternative configurations successfully matched
their supplied plan advice constraints and returned
complete query results equivalent to default execution.

The original exploratory results are preserved separately
from the fresh validation results, including performance
improvements that did not reproduce.

Supporting results:

- [Validation Performance Summary](tpch/results/sf1/validation/performance_summary.csv)
- [Result Verification Summary](tpch/results/sf1/validation/verification_summary.csv)
- [PostgreSQL Configuration Metadata](tpch/results/sf1/validation/metadata.txt)
- [Relation Statistics](tpch/results/sf1/source_analysis/relation_statistics.txt)

## Experimental Methodology

The investigation followed the workflow below:

```text
PostgreSQL development environment
    ↓
TPC-H data and query generation
    ↓
Baseline evaluation of all 22 queries
    ↓
Generated plan advice and candidate screening
    ↓
Alternative-plan experiments for Q07 and Q18
    ↓
Fresh performance validation
    ↓
Complete result-equivalence verification
    ↓
PostgreSQL source-code investigation
    ↓
Final technical report
```

The baseline schema, indexes, data, PostgreSQL revision,
and query definitions were kept fixed throughout the
alternative-plan experiments.

Performance comparisons examined estimated costs,
execution times, estimated and actual cardinalities,
buffer accesses, loop counts, temporary block activity,
and parallel execution behavior.

The validation phase used rotating execution orders
within each query to reduce systematic measurement-order
bias. This does not eliminate differences in cache
conditions or system load.

## PostgreSQL Environment

| Component | Configuration |
|---|---|
| PostgreSQL version | `20devel` |
| Source branch | `master` |
| Platform | Apple Silicon macOS |
| Benchmark database | `tpch_sf1` |

PostgreSQL source commit:

```text
590b8e89a53a4637b07cf5f4ccb290d4c29ec3b7
```

The PostgreSQL source tree was compiled and installed
locally.

`pg_plan_advice` is provided in the PostgreSQL source
tree under:

```text
postgres/contrib/pg_plan_advice
```

Selected PostgreSQL configuration parameters recorded
during validation:

| Parameter | Value |
|---|---:|
| `shared_buffers` | 128 MiB |
| `effective_cache_size` | 4 GiB |
| `work_mem` | 4 MiB |
| `hash_mem_multiplier` | 2 |
| `seq_page_cost` | 1.0 |
| `random_page_cost` | 4.0 |
| `cpu_tuple_cost` | 0.01 |
| `cpu_operator_cost` | 0.0025 |
| `max_parallel_workers_per_gather` | 2 |
| `parallel_leader_participation` | on |
| `jit` | off |

The complete recorded configuration is available in
the validation metadata.

`effective_cache_size` represents a planner assumption
about available caching rather than allocated memory.

## TPC-H Environment

TPC-H was selected as the primary analytical workload
because its queries expose a variety of access paths,
join methods, aggregation strategies, subqueries, and
parallel execution opportunities.

| Component | Configuration |
|---|---|
| Specification/reference | TPC-H 3.0.1 |
| Scale Factor | 1 |
| Relations | 8 |
| Total rows | 8,661,245 |
| Queries evaluated | 22 |

Data and query generation use the
[gregrahn/tpch-kit](https://github.com/gregrahn/tpch-kit)
repository.

### Toolkit Revisions

Upstream `tpch-kit` commit:

```text
852ad0a5ee31ebefeed884cea4188781dd9613a3
```

Local patch commit:

```text
9788f04fb3bfa369dd75fd5639f75d30918bfd0f
```

The local patch prevents PostgreSQL `qgen` output from
generating invalid `LIMIT -1` clauses when no row-count
limit is required.

The benchmark runner also performs a small compatibility
normalization for generated queries where a positive
`LIMIT` appears after a terminating semicolon.

Fixed query parameter substitutions were used throughout
the investigation.

## Baseline Database Configuration

The TPC-H SF1 data was loaded into a dedicated PostgreSQL
database named `tpch_sf1`.

The baseline uses structural B-tree indexes on primary
keys and selected join-key columns.

Examples include:

```text
customer(c_custkey)
orders(o_orderkey)
orders(o_custkey)
lineitem(l_orderkey, l_linenumber)
lineitem(l_partkey)
lineitem(l_suppkey)
partsupp(ps_partkey, ps_suppkey)
partsupp(ps_suppkey)
```

After loading the data and creating indexes, PostgreSQL
statistics were collected using:

```sql
ANALYZE;
```

No query-specific indexes were introduced during the
experiments.

The complete database definitions are available in:

- [TPC-H Schema](tpch/schema/tpch_schema.sql)
- [TPC-H Indexes](tpch/schema/tpch_indexes.sql)

## Repository Structure

```text
.
├── README.md
├── experiment_log.md
│
├── scripts/
│   ├── run_baseline.py
│   ├── screen_candidates.py
│   ├── run_plan_experiment.py
│   └── validate_experiments.py
│
├── tpch/
│   ├── schema/
│   │   ├── tpch_schema.sql
│   │   └── tpch_indexes.sql
│   │
│   ├── queries/
│   │   └── sf1/
│   │       ├── q01.sql
│   │       ├── ...
│   │       └── q22.sql
│   │
│   ├── experiments/
│   │   ├── q07/
│   │   │   ├── baseline_advice.txt
│   │   │   ├── lineitem_hash_join/
│   │   │   └── serial_original_joins/
│   │   │
│   │   └── q18/
│   │       ├── baseline_advice.txt
│   │       ├── subquery_seq_scan/
│   │       ├── subquery_first_join_order/
│   │       └── serial_original_joins/
│   │
│   └── results/
│       └── sf1/
│           ├── baseline/
│           ├── experiments/
│           ├── validation/
│           └── source_analysis/
│
└── report/
    ├── main.tex
    ├── main.pdf
    ├── references.bib
    ├── generate_figures.py
    ├── requirements.txt
    └── figures/
        ├── q07_runtime.pdf
        ├── q07_cost_runtime.pdf
        └── q18_runtime.pdf
```

This tree highlights the main research artifacts rather
than every individual result file.

## Experimental Scripts

### Baseline Evaluation

[`run_baseline.py`](scripts/run_baseline.py)

Automates the execution of the TPC-H workload using
the locally compiled PostgreSQL `psql` binary.

The script collects execution plans, execution times,
median runtimes, and generated planner advice.

It also handles TPC-H Query 15 separately because Q15
consists of a view creation statement, a main SELECT,
and a view removal statement. Only the main SELECT
is wrapped in `EXPLAIN`.

### Candidate Screening

[`screen_candidates.py`](scripts/screen_candidates.py)

Summarizes the planner decisions exposed by the generated
advice across the TPC-H workload.

Candidate selection considers query runtime, join
complexity, access paths, parallel execution, and
subquery behavior rather than runtime alone.

### Alternative-Plan Experiments

[`run_plan_experiment.py`](scripts/run_plan_experiment.py)

Evaluates modified plan advice configurations against
PostgreSQL's default execution strategies.

The script performs preflight plan checks, verifies
advice matching, collects repeated execution measurements,
and preserves the resulting execution plans and summaries.

### Performance Validation

[`validate_experiments.py`](scripts/validate_experiments.py)

Re-evaluates all seven default and alternative
configurations using interleaved execution orders.

The script also verifies complete result equivalence
by executing the original SQL queries and comparing
their CSV outputs against default execution.

Duplicate result rows are preserved while differences
in output ordering are ignored.

## Reproducibility

The repository preserves the experimental scripts,
schema definitions, query files, plan advice
configurations, selected execution plans, validation
measurements, and source-code findings.

Reproducing the database experiments requires:

1. Building PostgreSQL at the documented source revision.
2. Building the TPC-H generator at the documented toolkit
   revision and applying the compatibility patch.
3. Generating and loading the Scale Factor 1 data.
4. Applying the supplied schema and index definitions.
5. Collecting PostgreSQL planner statistics.
6. Configuring the experimental scripts for the local
   PostgreSQL installation and benchmark paths.

The scripts were originally developed within a separate
PostgreSQL development workspace. Local paths may require
adjustment before running them from a fresh clone.

Detailed experimental procedures and compatibility
decisions are documented in the
[experiment log](experiment_log.md).

### Rebuilding the Technical Report

The report was written in LaTeX. Its quantitative figures
are generated using Python and Matplotlib, while the
execution-plan diagram is generated using TikZ.

To regenerate the figures and compile the report:

```bash
cd report

python3 -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
python generate_figures.py

latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex
```

A LaTeX distribution with the required packages and
`latexmk` must be installed locally.

The compiled report is available at:

```text
report/main.pdf
```

## Experiment Log

The [experiment log](experiment_log.md) preserves the
complete progression of the investigation, including:

- PostgreSQL environment setup and initial validation;
- benchmark generation and compatibility handling;
- baseline evaluation and candidate screening;
- alternative-plan experiments for Q07 and Q18;
- exploratory cross-query findings;
- performance validation and result verification;
- PostgreSQL source-code investigation;
- final findings and open research questions.

The log serves as the detailed research record, while
the final technical report provides a focused presentation
of the methodology, findings, and implementation analysis.

## Limitations and Future Work

The experiments were conducted on one Apple Silicon
machine using a single PostgreSQL development revision
and TPC-H Scale Factor 1.

Only three measured executions were performed per
configuration in each measurement phase. Cache
conditions and system load were not independently
controlled, and statistical significance was not
established.

The source-code investigation does not establish a
specific optimizer defect or a complete causal
explanation for the observed performance differences.

Result equivalence was verified against PostgreSQL's
default execution rather than official TPC-H reference
answers.

Potential directions for future work include:

- investigating sensitivity to PostgreSQL cost-model
  parameters and memory settings;
- improving group count and aggregate-predicate
  selectivity estimation;
- tracing optimizer path generation and pruning;
- extending the evaluation to larger TPC-H scale
  factors and other workloads such as TPC-DS;
- automating the exploration of alternative plan advice
  configurations.

## Large Files and External Dependencies

This repository intentionally excludes large or
reproducible artifacts such as:

- PostgreSQL source code;
- PostgreSQL build and installation directories;
- PostgreSQL database clusters;
- TPC-H `.tbl` data files;
- official TPC-H archives;
- the cloned `tpch-kit` source tree;
- local Python virtual environments;
- unnecessary LaTeX build artifacts;
- exploratory raw outputs not required for the final
  analysis.

Selected experimental evidence and the complete validation
measurements are retained in the repository.

## References

- [PostgreSQL Documentation](https://www.postgresql.org/docs/)
- [PostgreSQL Source Code](https://github.com/postgres/postgres)
- [TPC-H Benchmark](https://www.tpc.org/tpch/)
- [TPC-H Data and Query Generator](https://github.com/gregrahn/tpch-kit)

Detailed references are included in the final technical
report.

## Project Status

**Completed — December 2026**

The experimental investigation, performance validation,
result verification, source-code analysis, and final
technical report have been completed as part of the
CS 564 Honors project at the University of
Wisconsin–Madison.

The repository is maintained as a record of the completed
research and as a foundation for further investigation
of PostgreSQL internals.