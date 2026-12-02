"""Threshold sweep from saved eval results (no model calls).

For each backend's results file, re-applies the decision rule "accept if confidence >=
threshold" at thresholds 0.50-0.95 and counts
  - silent errors: accepted but the suggestion is wrong
  - human share:   columns below the threshold, sent to a reviewer

Writes docs/threshold_sweep_{light,dark}.png and eval/results/threshold_sweep.md.

    pip install -e ".[eval]"
    python eval/threshold_sweep.py
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval" / "results"
DOCS = ROOT / "docs"
THRESHOLDS = [round(0.5 + 0.05 * i, 2) for i in range(10)]

# (results file stem, label) in fixed categorical order
BACKENDS = [
    ("heuristic_t0.8", "heuristic"),
    ("claude-code_t0.8", "claude-code"),
    ("hybrid-claude-code_t0.8", "hybrid"),
]

THEMES = {
    "light": {
        "surface": "#ffffff",
        "text": "#191919",
        "muted": "#666666",
        "grid": "#e6e6e6",
        "series": ["#257de0", "#f47230", "#00b894"],
    },
    "dark": {
        "surface": "#0d1117",  # GitHub dark page background
        "text": "#efefef",
        "muted": "#9c9c9c",
        "grid": "#30363d",
        "series": ["#338ced", "#e76624", "#00a888"],
    },
}
MARKERS = ["o", "s", "^"]  # secondary encoding, so identity is never color alone


def sweep(cols: list[dict]) -> list[dict]:
    out = []
    for t in THRESHOLDS:
        accepted = [c for c in cols if c["confidence"] >= t]
        out.append(
            {
                "threshold": t,
                "silent_errors": sum(not c["suggestion_correct"] for c in accepted),
                "human_share": 1 - len(accepted) / len(cols),
            }
        )
    return out


def load() -> dict[str, list[dict]]:
    data = {}
    for stem, label in BACKENDS:
        path = RESULTS / f"{stem}.json"
        if path.exists():
            runs = json.loads(path.read_text())["runs"]
            data[label] = sweep([c for r in runs for c in r["columns"]])
    return data


def plot(data: dict[str, list[dict]], mode: str) -> Path:
    th = THEMES[mode]
    labels = [label for _, label in BACKENDS]
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), dpi=150, sharex=True)
    fig.patch.set_facecolor(th["surface"])
    panels = [
        ("silent_errors", "Silent errors (accepted but wrong)", lambda v: v),
        ("human_share", "Columns sent to a human (%)", lambda v: 100 * v),
    ]
    for ax, (key, title, f) in zip(axes, panels, strict=True):
        ax.set_facecolor(th["surface"])
        for label, rows in data.items():
            i = labels.index(label)
            xs = [r["threshold"] for r in rows]
            ys = [f(r[key]) for r in rows]
            ax.plot(xs, ys, color=th["series"][i], lw=2, marker=MARKERS[i], ms=6,
                    mec=th["surface"], mew=1.5, label=label)  # fmt: skip
            if key == "human_share":  # lines overlap at 0 on the left panel
                ax.annotate(label, (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                            va="center", color=th["text"], fontsize=9)  # fmt: skip
        ax.axvline(0.8, color=th["muted"], lw=1, ls=(0, (3, 3)))
        ax.text(0.8, 1.02, "default 0.8", transform=ax.get_xaxis_transform(),
                ha="center", color=th["muted"], fontsize=8)  # fmt: skip
        ax.set_title(title, color=th["text"], loc="left", fontsize=11, pad=14)
        ax.set_xlabel("confidence threshold", color=th["muted"])
        ax.grid(axis="y", color=th["grid"], lw=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=th["muted"], length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(th["grid"])
        ax.set_xlim(0.48, 1.0)
    axes[0].yaxis.get_major_locator().set_params(integer=True)
    flat = [lbl for lbl, rows in data.items() if all(r["silent_errors"] == 0 for r in rows)]
    if flat:
        axes[0].text(0.98, 0.1, f"{' and '.join(flat)}:\n0 at every threshold",
                     transform=axes[0].transAxes, ha="right", color=th["muted"],
                     fontsize=9)  # fmt: skip
    handles, names = axes[1].get_legend_handles_labels()
    leg = fig.legend(handles, names, frameon=False, loc="upper center", ncol=len(names),
                     fontsize=9, bbox_to_anchor=(0.5, 1.0))  # fmt: skip
    for t in leg.get_texts():
        t.set_color(th["text"])
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    DOCS.mkdir(exist_ok=True)
    out = DOCS / f"threshold_sweep_{mode}.png"
    fig.savefig(out, facecolor=th["surface"])
    plt.close(fig)
    return out


def table(data: dict[str, list[dict]]) -> str:
    names = list(data)
    head = "| Threshold | " + " | ".join(f"{n} silent errors | {n} to human" for n in names)
    sep = "|---|" + "---|---|" * len(names)
    rows = []
    for i, t in enumerate(THRESHOLDS):
        cells = []
        for n in names:
            r = data[n][i]
            cells += [str(r["silent_errors"]), f"{r['human_share']:.1%}"]
        rows.append(f"| {t:.2f} | " + " | ".join(cells) + " |")
    return "\n".join([head + " |", sep, *rows]) + "\n"


if __name__ == "__main__":
    data = load()
    for mode in THEMES:
        print(plot(data, mode))
    md = table(data)
    (RESULTS / "threshold_sweep.md").write_text(md)
    print(md)
