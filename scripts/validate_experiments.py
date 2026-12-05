
from pathlib import Path
from collections import Counter
from datetime import datetime
import subprocess
import statistics
import csv
import re

# Configuration

TPCH_ROOT = Path(__file__).resolve().parent.parent
POSTGRES_ROOT = TPCH_ROOT.parent.parent

PSQL = POSTGRES_ROOT / "pg-install" / "bin" / "psql"
DATABASE = "tpch_sf1"

QUERY_DIR = TPCH_ROOT / "queries" / "sf1"
EXPERIMENTS_DIR = TPCH_ROOT / "experiments"

RESULTS_DIR = TPCH_ROOT / "results" / "sf1" / "validation"
RESULTS_DIR.mkdir(parents=True, exist_ok=False)

NUM_RUNS = 3

CONFIGURATIONS = {
    "q18": {
        "default": 0,
        "subquery_seq_scan": 8,
        "subquery_first_join_order": 8,
        "serial_original_joins": 13,
    },
    "q07": {
        "default": 0,
        "lineitem_hash_join": 12,
        "serial_original_joins": 18,
    },
}

EXPECTED_ROWS = {
    "q18": 57,
    "q07": 4,
}


def run_psql(sql):
    result = subprocess.run(
        [
            str(PSQL),
            "-X",
            "-q",
            "-A",
            "-t",
            "-v", "ON_ERROR_STOP=1",
            "-P", "pager=off",
            "-d", DATABASE,
        ],
        input=sql,
        text=True,
        capture_output=True,
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr)

    if result.stderr:
        print(result.stderr, flush=True)

    return result.stdout


def load_query(query):
    sql = (QUERY_DIR / f"{query}.sql").read_text()

    # Fix the qgen semicolon before LIMIT.
    # Same normalization used in the original runner.
    sql = re.sub(
        r";\s*\n\s*(limit\s+\d+\s*;)",
        r"\n\1",
        sql,
        flags=re.IGNORECASE,
    )

    return sql


def load_advice(query, configuration):
    if configuration == "default":
        return ""

    path = (
        EXPERIMENTS_DIR
        / query
        / configuration
        / "advice.txt"
    )

    advice = path.read_text().strip()

    if not advice:
        raise ValueError(f"Empty advice file: {path}")

    return advice


def session_setup(query, configuration):
    advice = load_advice(query, configuration)
    advice = advice.replace("'", "''")

    return (
        "LOAD 'pg_plan_advice';\n"
        f"SET pg_plan_advice.advice = '{advice}';\n"
    )


def validate_advice(output, expected):
    if re.search(r"Disabled:\s*true", output, re.IGNORECASE):
        raise RuntimeError("Disabled plan node detected")

    if expected == 0:
        if "Supplied Plan Advice:" in output:
            raise RuntimeError("Unexpected advice in default plan")
        return

    if "Supplied Plan Advice:" not in output:
        raise RuntimeError("Supplied advice feedback missing")

    feedback = output.split(
        "Supplied Plan Advice:", 1
    )[1].split(
        "Generated Plan Advice:", 1
    )[0]

    statuses = re.findall(
        r"/\*\s*(.*?)\s*\*/",
        feedback,
        flags=re.DOTALL,
    )

    if len(statuses) != expected:
        raise RuntimeError(
            f"Expected {expected} advice statuses, got {len(statuses)}"
        )

    if any(status.strip() != "matched" for status in statuses):
        raise RuntimeError(f"Advice validation failed: {statuses}")


def measure(query, configuration, filename):
    sql = (
        session_setup(query, configuration)
        + "EXPLAIN (ANALYZE, COSTS ON, BUFFERS, PLAN_ADVICE)\n"
        + load_query(query)
    )

    output = run_psql(sql)

    directory = RESULTS_DIR / query / configuration
    directory.mkdir(parents=True, exist_ok=True)

    (directory / filename).write_text(output)

    validate_advice(
        output,
        CONFIGURATIONS[query][configuration],
    )

    match = re.search(
        r"Execution Time:\s+([\d.]+)\s+ms",
        output,
    )

    if not match:
        raise RuntimeError("Execution time missing")

    elapsed = float(match.group(1))

    print(
        f"{query} | {configuration} | "
        f"{filename} | {elapsed:.3f} ms",
        flush=True,
    )

    return elapsed


def verify_result(query, configuration):
    query_sql = load_query(query)

    # Check the plan and then execute the original SELECT
    # in the same session using the same advice.
    sql = (
        session_setup(query, configuration)
        + "EXPLAIN (COSTS ON, PLAN_ADVICE)\n"
        + query_sql
        + "\n\\echo __RESULT_START__\n"
        + "\\pset format csv\n"
        + query_sql
    )

    output = run_psql(sql)

    plan, marker, result = output.partition(
        "__RESULT_START__\n"
    )

    if not marker:
        raise RuntimeError("Result output missing")

    directory = RESULTS_DIR / query / configuration

    (directory / "verification_plan.txt").write_text(plan)
    (directory / "result.csv").write_text(result)

    validate_advice(
        plan,
        CONFIGURATIONS[query][configuration],
    )

    # Q07 and Q18 have single-line result records.
    # Counter preserves duplicate rows while ignoring ordering.
    rows = result.splitlines()

    return Counter(rows), len(rows)


# Record environment and relevant planner settings.

settings = run_psql("""
SELECT version();

SELECT name, setting, unit
FROM pg_settings
WHERE name IN (
    'work_mem',
    'hash_mem_multiplier',
    'shared_buffers',
    'effective_cache_size',
    'seq_page_cost',
    'random_page_cost',
    'cpu_tuple_cost',
    'cpu_index_tuple_cost',
    'cpu_operator_cost',
    'parallel_setup_cost',
    'parallel_tuple_cost',
    'max_parallel_workers',
    'max_parallel_workers_per_gather',
    'parallel_leader_participation',
    'jit'
)
ORDER BY name;
""")

(RESULTS_DIR / "metadata.txt").write_text(
    f"Timestamp: {datetime.now().astimezone().isoformat()}\n"
    f"Database: {DATABASE}\n"
    f"Warm-up runs: 1 per configuration\n"
    f"Measured runs: {NUM_RUNS} per configuration\n"
    f"Execution order: rotating interleaved rounds\n\n"
    + settings
)

performance_rows = []
verification_rows = []

# Performance validation

for query, configurations in CONFIGURATIONS.items():
    names = list(configurations)
    timings = {name: [] for name in names}

    print(f"\n=== {query.upper()} WARM-UP ===", flush=True)

    for name in names:
        measure(query, name, "warmup1.txt")

    for round_number in range(NUM_RUNS):
        print(
            f"\n=== {query.upper()} ROUND {round_number + 1} ===",
            flush=True,
        )

        # Rotate execution order each round.
        order = names[round_number:] + names[:round_number]

        for name in order:
            elapsed = measure(
                query,
                name,
                f"run{round_number + 1}.txt",
            )

            timings[name].append(elapsed)

    baseline = statistics.median(timings["default"])

    for name in names:
        median = statistics.median(timings[name])

        reduction = (1 - median / baseline) * 100
        speedup = baseline / median

        performance_rows.append([
            query,
            name,
            *timings[name],
            round(median, 3),
            round(reduction, 2),
            round(speedup, 3),
        ])


with (RESULTS_DIR / "performance_summary.csv").open(
    "w", newline=""
) as file:
    writer = csv.writer(file)

    writer.writerow([
        "query",
        "configuration",
        "run1_ms",
        "run2_ms",
        "run3_ms",
        "median_ms",
        "runtime_reduction_pct",
        "speedup",
    ])

    writer.writerows(performance_rows)


# Complete result-equivalence verification

print("\n=== RESULT VERIFICATION ===", flush=True)

for query, configurations in CONFIGURATIONS.items():
    baseline_result, baseline_count = verify_result(
        query, "default"
    )

    for name in configurations:
        if name == "default":
            result = baseline_result
            count = baseline_count
        else:
            result, count = verify_result(query, name)

        matches = result == baseline_result
        correct_count = count == EXPECTED_ROWS[query]

        passed = matches and correct_count
        status = "PASS" if passed else "FAIL"

        verification_rows.append([
            query,
            name,
            EXPECTED_ROWS[query],
            count,
            matches,
            status,
        ])

        print(
            f"{query} | {name} | "
            f"{count} rows | {status}",
            flush=True,
        )


with (RESULTS_DIR / "verification_summary.csv").open(
    "w", newline=""
) as file:
    writer = csv.writer(file)

    writer.writerow([
        "query",
        "configuration",
        "expected_rows",
        "actual_rows",
        "matches_default",
        "status",
    ])

    writer.writerows(verification_rows)


if any(row[-1] == "FAIL" for row in verification_rows):
    raise RuntimeError("Result verification failed")

print("\nValidation complete.")
print(f"Results saved to: {RESULTS_DIR}")
