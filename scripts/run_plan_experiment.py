from pathlib import Path
import argparse
import csv
import re
import statistics
import subprocess
from datetime import datetime


# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

TPCH_ROOT = Path(__file__).resolve().parent.parent
POSTGRES_ROOT = TPCH_ROOT.parent.parent

PSQL = POSTGRES_ROOT / "pg-install" / "bin" / "psql"

QUERY_DIR = TPCH_ROOT / "queries" / "sf1"
EXPERIMENTS_DIR = TPCH_ROOT / "experiments"

RESULTS_DIR = TPCH_ROOT / "results" / "sf1" / "experiments"

DATABASE = "tpch_sf1"

NUM_WARMUP_RUNS = 1
NUM_RUNS = 3


# ---------------------------------------------------------------------
# Command-line arguments
# ---------------------------------------------------------------------

parser = argparse.ArgumentParser()

parser.add_argument("query")
parser.add_argument("experiment")
parser.add_argument("--check-only", action="store_true")

args = parser.parse_args()

query_name = args.query.lower()
experiment_name = args.experiment

query_file = QUERY_DIR / f"{query_name}.sql"

experiment_dir = EXPERIMENTS_DIR / query_name / experiment_name
advice_file = experiment_dir / "advice.txt"

results_dir = RESULTS_DIR / query_name / experiment_name
results_dir.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------
# Query and advice preparation
# ---------------------------------------------------------------------

def normalize_query_sql(sql: str) -> str:
    """
    Fix positive LIMIT clauses emitted after a semicolon by qgen.
    """
    return re.sub(
        r";\s*\n\s*(limit\s+\d+\s*;)",
        r"\n\1",
        sql,
        flags=re.IGNORECASE,
    )


def prepare_explain_sql(query_name, query_sql, explain_clause):
    """
    Handle standard queries and Q15's multi-statement structure.
    """

    if query_name != "q15":
        return f"{explain_clause}\n{query_sql}"

    statements = [
        statement.strip()
        for statement in query_sql.split(";")
        if statement.strip()
    ]

    if len(statements) != 3:
        raise ValueError("Expected exactly three Q15 statements")

    return f"""
BEGIN;

{statements[0]};

{explain_clause}
{statements[1]};

{statements[2]};

COMMIT;
"""


query_sql = normalize_query_sql(
    query_file.read_text(encoding="utf-8")
)

advice = advice_file.read_text(encoding="utf-8").strip()

if not advice:
    raise ValueError("Advice file is empty")


# ---------------------------------------------------------------------
# PostgreSQL execution
# ---------------------------------------------------------------------

def run_psql(sql):
    return subprocess.run(
        [
            str(PSQL),
            "-X",
            "-v", "ON_ERROR_STOP=1",
            "-P", "pager=off",
            "-d", DATABASE,
        ],
        input=sql,
        text=True,
        capture_output=True,
    )


def extract_execution_time(output):
    match = re.search(
        r"Execution Time:\s+([\d.]+)\s+ms",
        output,
    )

    if match:
        return float(match.group(1))

    return None


def build_experiment_sql(analyze=True, use_advice=True):

    selected_advice = advice if use_advice else ""
    escaped_advice = selected_advice.replace("'", "''")

    if analyze:
        explain_clause = (
            "EXPLAIN (ANALYZE, COSTS ON, BUFFERS, PLAN_ADVICE)"
        )
    else:
        explain_clause = "EXPLAIN (COSTS ON, PLAN_ADVICE)"

    return f"""
LOAD 'pg_plan_advice';

SET pg_plan_advice.advice = '{escaped_advice}';

{prepare_explain_sql(query_name, query_sql, explain_clause)}
"""


def execute_and_save(sql, output_file):

    result = run_psql(sql)

    output = result.stdout

    if result.stderr:
        output += "\n--- STDERR ---\n" + result.stderr

    output_file.write_text(output, encoding="utf-8")

    if result.returncode != 0:
        raise RuntimeError(
            f"PostgreSQL execution failed. See {output_file}"
        )

    return result.stdout


# ---------------------------------------------------------------------
# Advice validation
# ---------------------------------------------------------------------

def validate_advice(output):

    if not advice:
        return

    marker = "Supplied Plan Advice:"

    if marker not in output:
        raise RuntimeError("No supplied advice feedback found")

    feedback = output.split(marker, 1)[1]
    feedback = feedback.split("Generated Plan Advice:", 1)[0]

    statuses = re.findall(
        r"/\*\s*(.*?)\s*\*/",
        feedback,
        flags=re.DOTALL,
    )

    if not statuses:
        raise RuntimeError("No advice validation statuses found")

    for status in statuses:
        if status.strip().lower() != "matched":
            raise RuntimeError(
                f"Advice did not fully match: {status}"
            )


# ---------------------------------------------------------------------
# Experiment information
# ---------------------------------------------------------------------

print("=" * 60)
print(f"Query:      {query_name.upper()}")
print(f"Experiment: {experiment_name}")
print(f"Database:   {DATABASE}")
print(f"Results:    {results_dir}")

print("\nSupplied advice:")

if advice:
    print(advice)
else:
    print("None - default PostgreSQL planner")

print("=" * 60)


# ---------------------------------------------------------------------
# Preflight: compare original and modified plans
# ---------------------------------------------------------------------

print("\nChecking execution plans...", end=" ", flush=True)

original_result = run_psql(
    build_experiment_sql(
        analyze=False,
        use_advice=False,
    )
)

modified_result = run_psql(
    build_experiment_sql(
        analyze=False,
        use_advice=True,
    )
)

preflight_file = results_dir / "preflight.txt"

preflight_output = f"""
============================================================
ORIGINAL PLAN
============================================================

{original_result.stdout}
{original_result.stderr}

============================================================
MODIFIED PLAN
============================================================

{modified_result.stdout}
{modified_result.stderr}
"""

preflight_file.write_text(
    preflight_output,
    encoding="utf-8",
)

if original_result.returncode != 0:
    raise RuntimeError(
        f"Original plan generation failed. See {preflight_file}"
    )

if modified_result.returncode != 0:
    raise RuntimeError(
        f"Modified plan generation failed. See {preflight_file}"
    )

validate_advice(modified_result.stdout)

if "Disabled: true" in modified_result.stdout:
    raise RuntimeError(
        f"Modified plan contains disabled nodes. See {preflight_file}"
    )

print("DONE")
print(f"Plans saved to: {preflight_file}")

if args.check_only:
    raise SystemExit(0)


# ---------------------------------------------------------------------
# Warm-up execution
# ---------------------------------------------------------------------

for run_number in range(1, NUM_WARMUP_RUNS + 1):

    print(
        f"Warm-up {run_number}/{NUM_WARMUP_RUNS}...",
        end=" ",
        flush=True,
    )

    output = execute_and_save(
        build_experiment_sql(),
        results_dir / f"warmup{run_number}.txt",
    )

    validate_advice(output)

    execution_time = extract_execution_time(output)

    if execution_time is None:
        raise RuntimeError("No warm-up execution time found")

    print(f"{execution_time:.3f} ms (excluded)")


# ---------------------------------------------------------------------
# Measured executions
# ---------------------------------------------------------------------

execution_times = []

for run_number in range(1, NUM_RUNS + 1):

    print(
        f"Measured run {run_number}/{NUM_RUNS}...",
        end=" ",
        flush=True,
    )

    output = execute_and_save(
        build_experiment_sql(),
        results_dir / f"run{run_number}.txt",
    )

    validate_advice(output)

    execution_time = extract_execution_time(output)

    if execution_time is None:
        raise RuntimeError("No execution time found")

    execution_times.append(execution_time)

    print(f"{execution_time:.3f} ms")


median_ms = statistics.median(execution_times)


# ---------------------------------------------------------------------
# Save experiment summary
# ---------------------------------------------------------------------

summary_file = results_dir / "summary.csv"

with summary_file.open("w", newline="", encoding="utf-8") as csvfile:

    writer = csv.writer(csvfile)

    writer.writerow([
        "query",
        "experiment",
        "run1_ms",
        "run2_ms",
        "run3_ms",
        "median_ms",
        "status",
    ])

    writer.writerow([
        query_name,
        experiment_name,
        *execution_times,
        median_ms,
        "success",
    ])


# ---------------------------------------------------------------------
# Save experiment metadata
# ---------------------------------------------------------------------

metadata = f"""Query: {query_name}
Experiment: {experiment_name}
Timestamp: {datetime.now().isoformat()}
Database: {DATABASE}
Warm-up runs: {NUM_WARMUP_RUNS}
Measured runs: {NUM_RUNS}

Supplied Plan Advice:
{advice if advice else "None"}
"""

(results_dir / "metadata.txt").write_text(
    metadata,
    encoding="utf-8",
)


print()
print("=" * 60)
print("Experiment complete")
print(f"Median execution time: {median_ms:.3f} ms")
print(f"Summary: {summary_file}")
print("=" * 60)
