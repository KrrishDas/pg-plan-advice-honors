from pathlib import Path
import csv
import re
import subprocess
import sys
import statistics
from datetime import datetime

# This script lives at:
# benchmarks/tpch/scripts/run_baseline.py
TPCH_ROOT = Path(__file__).resolve().parent.parent

# Z. Postgre
POSTGRES_ROOT = TPCH_ROOT.parent.parent

PSQL = POSTGRES_ROOT / "pg-install" / "bin" / "psql"

QUERY_DIR = TPCH_ROOT / "queries" / "sf1"
RESULTS_DIR = TPCH_ROOT / "results" / "sf1" / "baseline"

DATABASE = "tpch_sf1"

NUM_RUNS = 3
NUM_WARMUP_RUNS = 1 

def run_psql(sql:str) -> subprocess.CompletedProcess:
    """
    Run SQL in a fresh psql session using the locally compiled PostgreSQL.
    """
    return subprocess.run(
        [
            str(PSQL),
            "-X",                   # Ignore ~/.psqlrc for reproducibility
            "-v", "ON_ERROR_STOP=1",
            "-d", DATABASE
        ],
        input=sql,
        text=True,
        capture_output=True
    )

def extract_execution_time(psql_output:str):
    """
    Extract the execution time from psql output.
    """
    match = re.search(r"Execution Time:\s+([\d.]+)\s+ms", psql_output)

    if match:
        return float(match.group(1))

    return None

def save_output(path:Path, content:str):
    """
    Save the output to a file.
    """
    path.write_text(content, encoding="utf-8")


def normalize_query_sql(sql: str) -> str:
    """
    Fix qgen PostgreSQL output where a LIMIT clause is emitted as a
    separate statement:

        ORDER BY ...;
        LIMIT 20;

    becomes:

        ORDER BY ...
        LIMIT 20;

    The original generated query files are left unchanged.
    """
    return re.sub(
        r";\s*\n\s*(limit\s+\d+\s*;)",
        r"\n\1",
        sql,
        flags=re.IGNORECASE,
    )

def prepare_explain_sql(query_name: str, query_sql: str, explain_clause: str) -> str:
    """
    Construct SQL for EXPLAIN.

    Q15 requires CREATE VIEW -> EXPLAIN SELECT -> DROP VIEW.
    Other TPC-H queries contain a single SELECT.
    """

    if query_name != "q15":
        return f"""
            {explain_clause}
            {query_sql}
            """

    # Q15 consists of:
    #   CREATE VIEW ...;
    #   SELECT ...;
    #   DROP VIEW ...;

    statements = [
        statement.strip()
        for statement in query_sql.split(";")
        if statement.strip()
    ]

    if len(statements) != 3:
        raise ValueError(
            f"Expected Q15 to contain 3 statements, found {len(statements)}"
        )

    create_view = statements[0] + ";"
    main_query = statements[1] + ";"
    drop_view = statements[2] + ";"

    return f"""
        {create_view}

        {explain_clause}
        {main_query}

        {drop_view}
        """


RESULTS_DIR.mkdir(parents=True, exist_ok=True)

if not PSQL.exists():
    print(f"ERROR: compiled psql not found at:\n{PSQL}")
    sys.exit(1)

print(f"Using psql: {PSQL}")
print(f"Database: {DATABASE}")
print(f"Query directory: {QUERY_DIR}")
print(f"Results: {RESULTS_DIR}")
print()

summary_rows = []

for query_number in range(1, 23):  # TPC-H has 22 queries

    query_name = f"q{query_number:02d}"
    query_file = QUERY_DIR / f"{query_name}.sql"
    query_result_dir = RESULTS_DIR / query_name

    query_result_dir.mkdir(parents=True, exist_ok=True)

    print(f"========={query_name.upper()}=========")

    if not query_file.exists():
        print(f"ERROR: query file not found: {query_file}")

        summary_rows.append({
            "query": query_name,
            "run1_ms": "",
            "run2_ms": "",
            "run3_ms": "",
            "median_ms": "",
            "status": "missing query file" 
        })

        continue

    query_sql = query_file.read_text(encoding="utf-8")
    query_sql = normalize_query_sql(query_sql)

    execution_times = []
    query_failed = False

    #-----------------
    # WARMUP RUNS
    #-----------------
    for warmup_number in range(1, NUM_WARMUP_RUNS + 1):

        print(
            f" WARMUP RUN {warmup_number}/{NUM_WARMUP_RUNS}...",
            end=" ",
            flush=True
        )

        warmup_sql = prepare_explain_sql(
            query_name,
            query_sql,
            "EXPLAIN (ANALYZE, COSTS OFF, BUFFERS OFF)"
        )

        warmup_result = run_psql(warmup_sql)
        warmup_file = query_result_dir / f"warmup{warmup_number}.txt"
        combined_warmup_output = warmup_result.stdout

        if warmup_result.stderr:
            combined_warmup_output += "\n---STDERR---\n" + warmup_result.stderr

        save_output(warmup_file, combined_warmup_output)

        if warmup_result.returncode != 0:
            print("FAILED")
            print(f"    See {warmup_file}")
            query_failed = True
            break

        warmup_execution_time = extract_execution_time(warmup_result.stdout)

        if warmup_execution_time is not None:
            print(f"{warmup_execution_time:.3f} ms (NOT MEASURED)")
        else:
            print("NO EXECUTION TIME FOUND (NOT MEASURED)")



    #-----------------
    # BASELINE MEASURED RUNS
    #-----------------
    for run_number in range(1, NUM_RUNS + 1):
        print(f"    Baseline run {run_number}/{NUM_RUNS}...", end=" ", flush=True)

        sql=prepare_explain_sql(query_name, query_sql, "EXPLAIN (ANALYZE, COSTS ON, BUFFERS)")

        result = run_psql(sql)

        output_file = query_result_dir / f"run{run_number}.txt"
        combined_output = result.stdout 

        if result.stderr:   
            combined_output += "\n---STDERR---\n" + result.stderr

        save_output(output_file, combined_output)

        if result.returncode != 0:
            print("FAILED")
            print(f"    See {output_file}")
            query_failed = True
            break

        execution_time = extract_execution_time(result.stdout)

        if execution_time is None:
            print("NO EXECUTION TIME FOUND")
            query_failed = True
            break

        execution_times.append(execution_time)

        print(f"{execution_time:.3f} ms")

    print("     Generating plan advice...", end=" ", flush=True)

    advice_sql = """
    LOAD 'pg_plan_advice';
    """ + prepare_explain_sql(
        query_name,
        query_sql,
        "EXPLAIN (PLAN_ADVICE)"
    )

    advice_result = run_psql(advice_sql)

    advice_file = query_result_dir / "advice.txt"
    combined_advice_output = advice_result.stdout

    if advice_result.stderr:
        combined_advice_output += "\n---STDERR---\n" + advice_result.stderr

    save_output(advice_file, combined_advice_output)

    if advice_result.returncode != 0:
        print("FAILED")
        print(f"    See {advice_file}")
        query_failed = True
    else:
        print("DONE")


    if len(execution_times) == NUM_RUNS:
        median_time = statistics.median(execution_times)
    else:
        median_time = None

    row = {
        "query": query_name,
        "run1_ms": execution_times[0] if len(execution_times) > 0 else "",
        "run2_ms": execution_times[1] if len(execution_times) > 1 else "",
        "run3_ms": execution_times[2] if len(execution_times) > 2 else "",
        "median_ms": median_time if median_time is not None else "",
        "status": "success" if not query_failed else "failed"
    }

    summary_rows.append(row)

    if median_time is not None:
        print(f"    Median : {median_time:.3f} ms")

    print()

summary_file = RESULTS_DIR / "baseline_summary.csv"

with summary_file.open("w", newline="", encoding="utf-8") as csvfile:
    fieldnames = ["query", "run1_ms", "run2_ms", "run3_ms", "median_ms", "status"]
    writer = csv.DictWriter(csvfile, fieldnames=fieldnames)

    writer.writeheader()
    writer.writerows(summary_rows)

metadata_file = RESULTS_DIR / "run_metadata.txt"
metadata = f"""TPC-H SF1 Baseline Run

Timestamp: {datetime.now().isoformat()}
Database: {DATABASE}
Number of measured runs per query: {NUM_RUNS}
Number of warmup runs per query: {NUM_WARMUP_RUNS}

psql:
{PSQL}

Query directory:
{QUERY_DIR}

Results directory:
{RESULTS_DIR}
"""

save_output(metadata_file, metadata)

print("=" * 60)
print("Baseline run complete")
print(f"Summary:  {summary_file}")
print(f"Metadata: {metadata_file}")
print("=" * 60)

