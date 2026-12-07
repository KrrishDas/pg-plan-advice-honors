
import csv
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter


REPORT_DIR = Path(__file__).resolve().parent
REPO_DIR = REPORT_DIR.parent
FIGURES_DIR = REPORT_DIR / "figures"

VALIDATION_FILE = (
    REPO_DIR
    / "tpch"
    / "results"
    / "sf1"
    / "validation"
    / "performance_summary.csv"
)

FIGURES_DIR.mkdir(exist_ok=True)

plt.rcParams.update({
    "font.family": "serif",
    "font.size": 10,
    "axes.labelsize": 10,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.axisbelow": True,
    "legend.fontsize": 8,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "pdf.fonttype": 42,
})

COLORS = {
    "historical": "#A8B2C1",
    "validation": "#365F91",
    "points": "#182B45",
}


def load_validation():
    with VALIDATION_FILE.open(newline="") as file:
        rows = csv.DictReader(file)

        return {
            (row["query"], row["configuration"]): row
            for row in rows
        }


def save_figure(fig, filename):
    fig.savefig(
        FIGURES_DIR / filename,
        bbox_inches="tight",
        pad_inches=0.05,
    )
    plt.close(fig)

    print(f"Generated: figures/{filename}")


def plot_q07_runtime(validation):
    configurations = [
        "default",
        "lineitem_hash_join",
        "serial_original_joins",
    ]

    labels = ["Default", "Hash Join", "Serial"]

    # Exploratory medians from experiment_log.md, in ms.
    historical = [
        8931.804,
        996.315,
        7794.789,
    ]

    historical = [value / 1000 for value in historical]

    fresh = [
        float(validation[("q07", config)]["median_ms"]) / 1000
        for config in configurations
    ]

    positions = list(range(len(configurations)))
    width = 0.32

    fig, ax = plt.subplots(figsize=(4.5, 3.4))

    ax.bar(
        [x - width / 2 for x in positions],
        historical,
        width,
        color=COLORS["historical"],
        label="Exploratory",
    )

    ax.bar(
        [x + width / 2 for x in positions],
        fresh,
        width,
        color=COLORS["validation"],
        label="Validation",
    )

    ax.set_xticks(positions, labels)
    ax.set_ylabel("Execution time (s)")
    ax.set_ylim(0, 10)
    ax.grid(axis="y", alpha=0.2)
    ax.legend(frameon=False, loc="upper right")

    fig.tight_layout()
    save_figure(fig, "q07_runtime.pdf")


def plot_q07_cost_runtime(validation):
    configurations = [
        "default",
        "lineitem_hash_join",
        "serial_original_joins",
    ]

    labels = ["Default", "Hash Join", "Serial"]

    # Estimated total costs from experiment_log.md.
    costs = [
        71032.60,
        169872.89,
        83517.73,
    ]

    runtimes = [
        float(validation[("q07", config)]["median_ms"]) / 1000
        for config in configurations
    ]

    fig, ax = plt.subplots(figsize=(4.5, 3.4))

    offsets = [
        (-6, 10),
        (-10, 10),
        (8, 5),
    ]

    for i, (cost, runtime, label) in enumerate(
        zip(costs, runtimes, labels)
    ):
        color = (
            COLORS["validation"]
            if i == 1
            else "#707984"
        )

        ax.scatter(
            cost,
            runtime,
            color=color,
            s=45,
            zorder=3,
        )

        ax.annotate(
            label,
            (cost, runtime),
            xytext=offsets[i],
            textcoords="offset points",
            ha="right" if i == 1 else "left",
            fontsize=9,
        )

    ax.set_xlabel("Estimated total planner cost")
    ax.set_ylabel("Median runtime (s)")

    ax.set_xlim(0, 200000)
    ax.set_ylim(0, 10)

    ax.xaxis.set_major_formatter(
        FuncFormatter(lambda x, _: f"{x / 1000:.0f}k")
    )

    ax.grid(alpha=0.2)

    fig.tight_layout()
    save_figure(fig, "q07_cost_runtime.pdf")


def plot_q18_runtime(validation):
    configurations = [
        "default",
        "subquery_seq_scan",
        "subquery_first_join_order",
        "serial_original_joins",
    ]

    labels = [
        "Default",
        "Sequential\nScan",
        "Indexed\nJoins",
        "Serial\nOriginal",
    ]

    # Exploratory medians from experiment_log.md, in ms.
    historical = [
        10302.192,
        10378.474,
        6394.593,
        6609.878,
    ]

    historical = [value / 1000 for value in historical]

    fresh = [
        float(validation[("q18", config)]["median_ms"]) / 1000
        for config in configurations
    ]

    positions = list(range(len(configurations)))
    width = 0.32

    fig, ax = plt.subplots(figsize=(5.8, 3.4))

    ax.bar(
        [x - width / 2 for x in positions],
        historical,
        width,
        color=COLORS["historical"],
        label="Exploratory",
    )

    ax.bar(
        [x + width / 2 for x in positions],
        fresh,
        width,
        color=COLORS["validation"],
        label="Validation",
    )

    ax.set_xticks(positions, labels)
    ax.set_ylabel("Execution time (s)")
    ax.set_ylim(0, 12)
    ax.grid(axis="y", alpha=0.2)
    ax.legend(frameon=False, loc="upper right")

    fig.tight_layout()
    save_figure(fig, "q18_runtime.pdf")


def main():
    validation = load_validation()

    plot_q07_runtime(validation)
    plot_q07_cost_runtime(validation)
    plot_q18_runtime(validation)

if __name__ == "__main__":
    main()
