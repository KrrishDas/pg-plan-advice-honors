# Investigating PostgreSQL Query Planner Decisions Using `pg_plan_advice`

This repository contains the code, benchmark setup, experiment logs, and selected results for my CS 564 Honors project at the University of Wisconsin–Madison.

The project studies how PostgreSQL’s query optimizer selects execution plans and how `pg_plan_advice` can be used to reproduce, modify, and evaluate those planner decisions.

The primary goal is to identify cases where PostgreSQL selects a slower execution plan than an available alternative, then investigate what aspects of the planner — such as cardinality estimates, statistics, join ordering, access paths, parallelism, or the cost model — contributed to that choice.

## Project Scope

The current experimental workflow uses TPC-H as the primary OLAP benchmark.

The project involves:

- generating and loading a TPC-H Scale Factor 1 database;
- defining a fixed structural indexing baseline;
- collecting PostgreSQL planner statistics with `ANALYZE`;
- generating the standard TPC-H query workload;
- recording baseline execution plans and runtimes;
- generating planner advice using `pg_plan_advice`;
- modifying individual planner decisions;
- comparing alternative plans against PostgreSQL’s default choice;
- investigating meaningful performance differences using planner estimates, actual execution behavior, and PostgreSQL source code.

The project is intended as an investigation of PostgreSQL planner behavior rather than an official TPC-H performance benchmark.

## PostgreSQL Environment

The experiments currently use:

- **PostgreSQL version:** `20devel`
- **Source branch:** `master`
- **PostgreSQL source commit:** `590b8e89a53a4637b07cf5f4ccb290d4c29ec3b7`
- **Platform:** Apple Silicon macOS

The PostgreSQL source tree is compiled locally.

`pg_plan_advice` is provided in the PostgreSQL source tree under:

```text
postgres/contrib/pg_plan_advice
```

The full PostgreSQL source tree, build output, and test database cluster are intentionally not included in this repository.

## TPC-H Environment

TPC-H is used as the main benchmark workload.

Current configuration:

- **TPC-H version:** 3.0.1 specification/reference
- **Scale Factor:** 1
- **Total rows:** 8,661,245
- **Primary workload:** 22 standard TPC-H analytical queries

Data and query generation use the maintained `gregrahn/tpch-kit` repository.

### Toolkit revisions

Upstream `tpch-kit` commit:

```text
852ad0a5ee31ebefeed884cea4188781dd9613a3
```

Local patch commit:

```text
9788f04fb3bfa369dd75fd5639f75d30918bfd0f
```

The local patch prevents PostgreSQL `qgen` output from generating invalid `LIMIT -1` clauses when no row-count limit is required.

The benchmark runner also performs a small compatibility normalization for generated queries where `qgen` places a positive `LIMIT` after a terminating semicolon.

## Baseline Database Configuration

The TPC-H SF1 data is loaded into a dedicated PostgreSQL database:

```text
tpch_sf1
```

The baseline uses structural B-tree indexes on primary keys and major join-key columns.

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

After loading the data and creating indexes, `ANALYZE` is executed so PostgreSQL can collect statistics for the optimizer.

The schema, indexing configuration, statistics state, PostgreSQL revision, and generated query set are treated as fixed baseline conditions unless deliberately changed in a controlled experiment.

## Repository Structure

```text
.
├── README.md
├── experiment_log.md
├── scripts/
│   └── run_baseline.py
│
└── tpch/
    ├── schema/
    │   ├── tpch_schema.sql
    │   └── tpch_indexes.sql
    │
    ├── queries/
    │   └── sf1/
    │       ├── q01.sql
    │       ├── ...
    │       └── q22.sql
    │
    └── results/
        └── baseline_summary.csv
```

## Baseline Runner

The baseline workload is executed using:

```text
scripts/run_baseline.py
```

The script:

1. executes each TPC-H query multiple times using `EXPLAIN (ANALYZE, COSTS ON, BUFFERS)`;
2. records execution times;
3. computes a median runtime;
4. loads `pg_plan_advice`;
5. generates the planner advice for each query;
6. records failures without terminating the entire workload;
7. writes a compact summary to CSV.

The runner uses the locally compiled PostgreSQL `psql` binary rather than a Python PostgreSQL client library so that the benchmark automation follows the same execution path used during manual experiments.

The script also handles TPC-H Query 15 separately because Q15 consists of:

```text
CREATE VIEW
→ main SELECT
→ DROP VIEW
```

Only the main SELECT is wrapped in `EXPLAIN`.

## Current Progress

The following stages have been completed:

- PostgreSQL development environment compiled and validated;
- `pg_plan_advice` tested using a controlled toy join experiment;
- TPC-H SF1 data generated;
- all eight TPC-H relations loaded successfully;
- row counts verified;
- structural baseline indexes created;
- planner statistics collected with `ANALYZE`;
- all 22 TPC-H queries generated;
- PostgreSQL `qgen` compatibility issues handled;
- all 22 queries executed successfully;
- baseline runtime measurements collected;
- `pg_plan_advice` generated for all 22 queries.

The next phase focuses on identifying queries with interesting planner choices and systematically evaluating alternative execution plans.

## Experiment Log

Detailed setup notes, experimental decisions, observations, and results are maintained in:

```text
experiment_log.md
```

The log is intended to preserve the complete experimental history, including setup decisions, compatibility fixes, baseline methodology, planner observations, and later case-study analysis.

## Large Files and External Dependencies

This repository intentionally excludes large or reproducible artifacts such as:

- PostgreSQL source code;
- PostgreSQL build/install directories;
- PostgreSQL data directories;
- TPC-H `.tbl` data files;
- official TPC-H archives;
- the cloned `tpch-kit` source tree;
- raw benchmark outputs that are not needed for the final analysis.

These artifacts are reproducible from the documented source revisions and setup instructions.

## Project Status

This repository is currently under active development as part of the CS 564 Honors project.

The repository is private while the experiment methodology and analysis are still being developed.