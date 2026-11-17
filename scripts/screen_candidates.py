from pathlib import Path
import csv
import re
import sys


# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

# This script lives at:
# benchmarks/tpch/scripts/screen_candidates.py
TPCH_ROOT = Path(__file__).resolve().parent.parent

BASELINE_DIR = TPCH_ROOT / "results" / "sf1" / "baseline"
BASELINE_SUMMARY = BASELINE_DIR / "baseline_summary.csv"

OUTPUT_FILE = TPCH_ROOT / "results" / "sf1" / "candidate_screening.csv"


# ---------------------------------------------------------------------
# Planner directive patterns
# ---------------------------------------------------------------------

DIRECTIVE_PATTERNS = {
    "join_order_count": r"\bJOIN_ORDER\(",
    "hash_join_count": r"\bHASH_JOIN\(",
    "merge_join_count": r"\bMERGE_JOIN",
    "nested_loop_count": r"\bNESTED_LOOP",
    "seq_scan_count": r"\bSEQ_SCAN\(",
    "index_scan_count": r"\bINDEX_SCAN\(",
    "index_only_scan_count": r"\bINDEX_ONLY_SCAN\(",
    "bitmap_heap_scan_count": r"\bBITMAP_HEAP_SCAN\(",
    "gather_count": r"\bGATHER\(",
    "gather_merge_count": r"\bGATHER_MERGE\(",
    "no_gather_count": r"\bNO_GATHER\(",
    "semijoin_count": r"\bSEMIJOIN",
}


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def load_baseline_summary():
    """
    Load baseline_summary.csv and return rows keyed by query name.
    """
    if not BASELINE_SUMMARY.exists():
        print(f"ERROR: baseline summary not found:\n{BASELINE_SUMMARY}")
        sys.exit(1)

    rows = {}

    with BASELINE_SUMMARY.open(newline="", encoding="utf-8") as csvfile:
        reader = csv.DictReader(csvfile)

        for row in reader:
            query = row["query"].strip().lower()
            rows[query] = row

    return rows


def extract_generated_advice(output: str) -> str:
    """
    Extract only the Generated Plan Advice section from advice.txt.

    Everything before 'Generated Plan Advice:' is the normal EXPLAIN plan.
    """
    marker = "Generated Plan Advice:"

    if marker not in output:
        return ""

    return output.split(marker, 1)[1]


def count_directives(advice: str):
    """
    Count planner directive types in the generated advice section.
    """
    counts = {}

    for column_name, pattern in DIRECTIVE_PATTERNS.items():
        counts[column_name] = len(
            re.findall(pattern, advice, flags=re.IGNORECASE)
        )

    return counts


def count_total_directives(advice: str):
    """
    Count logical advice directives.

    A directive begins with an uppercase planner command followed by '('.
    Continuation lines are not counted separately.
    """
    return len(
        re.findall(
            r"^\s+[A-Z][A-Z0-9_]*\(",
            advice,
            flags=re.MULTILINE,
        )
    )


def detect_subquery(advice: str):
    """
    Detect whether generated advice refers to a subquery/expression relation.
    """
    lower = advice.lower()

    return (
        "subquery" in lower
        or "@expr_" in lower
    )


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

baseline_rows = load_baseline_summary()

screening_rows = []

for query_number in range(1, 23):

    query_name = f"q{query_number:02d}"
    advice_file = BASELINE_DIR / query_name / "advice.txt"

    print(f"Processing {query_name.upper()}...", end=" ")

    if query_name not in baseline_rows:
        print("missing baseline summary row")
        continue

    if not advice_file.exists():
        print("missing advice.txt")
        continue

    advice_output = advice_file.read_text(encoding="utf-8")
    advice = extract_generated_advice(advice_output)

    if not advice:
        print("no generated advice found")
        continue

    counts = count_directives(advice)

    baseline = baseline_rows[query_name]

    row = {
        "query": query_name,
        "median_ms": baseline["median_ms"],

        "join_order_count": counts["join_order_count"],
        "hash_join_count": counts["hash_join_count"],
        "merge_join_count": counts["merge_join_count"],
        "nested_loop_count": counts["nested_loop_count"],

        "seq_scan_count": counts["seq_scan_count"],
        "index_scan_count": counts["index_scan_count"],
        "index_only_scan_count": counts["index_only_scan_count"],
        "bitmap_heap_scan_count": counts["bitmap_heap_scan_count"],

        "gather_count": counts["gather_count"],
        "gather_merge_count": counts["gather_merge_count"],
        "no_gather_count": counts["no_gather_count"],

        "semijoin_count": counts["semijoin_count"],

        "has_subquery_or_expr": "yes" if detect_subquery(advice) else "no",

        "advice_directive_count": count_total_directives(advice),
    }

    screening_rows.append(row)

    print("done")


# ---------------------------------------------------------------------
# Write CSV
# ---------------------------------------------------------------------

OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

fieldnames = [
    "query",
    "median_ms",

    "join_order_count",
    "hash_join_count",
    "merge_join_count",
    "nested_loop_count",

    "seq_scan_count",
    "index_scan_count",
    "index_only_scan_count",
    "bitmap_heap_scan_count",

    "gather_count",
    "gather_merge_count",
    "no_gather_count",

    "semijoin_count",

    "has_subquery_or_expr",

    "advice_directive_count",
]

with OUTPUT_FILE.open("w", newline="", encoding="utf-8") as csvfile:
    writer = csv.DictWriter(csvfile, fieldnames=fieldnames)

    writer.writeheader()
    writer.writerows(screening_rows)


print()
print("=" * 60)
print("Candidate screening complete")
print(f"Output: {OUTPUT_FILE}")
print("=" * 60)