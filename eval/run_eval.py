"""Evaluate the mapper end to end in silent (--yes) mode.

For every dataset x mangle seed: mangle the clean sample, write it as a CSV, run the
full pipeline with `auto_yes=True`, and compare against the ground truth.

Metrics (per backend, over all columns of all runs):
  auto_accepted     columns the agent decided on its own (score >= threshold)
  auto_correct      ...of which the decision equals the ground truth
  to_human          columns left pending for a reviewer
  suggestion_acc    top suggestion == truth, regardless of threshold
  silent_errors     auto-accepted but wrong - the costly case, nobody looks at them

    python eval/run_eval.py --backend heuristic --seeds 5
    python eval/run_eval.py --backend claude-code --seeds 5
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.parsing import normalize_name  # noqa: E402
from agent.pipeline import run  # noqa: E402
from agent.review import DEFAULT_THRESHOLD  # noqa: E402
from agent.schema import default_schema  # noqa: E402
from eval.datasets import LOADERS, TRUTH  # noqa: E402
from eval.mangle import HEADER_VARIANTS, mangle  # noqa: E402

RESULTS = Path(__file__).parent / "results"


def synonym_overlap(headers: list[str]) -> float:
    """Share of mangled headers that appear verbatim (normalised) in the schema synonyms."""
    syn = {
        normalize_name(s)
        for name, f in default_schema().fields.items()
        for s in [name, *f.synonyms.all()]
    }
    return sum(normalize_name(h) in syn for h in headers) / max(len(headers), 1)


def evaluate_one(name, clean, seed, backend, threshold, workdir: Path) -> dict:
    messy, truth, info = mangle(clean, TRUTH[name], seed)
    path = workdir / f"{name}_seed{seed}.csv"
    messy.to_csv(path, index=False)
    t0 = time.time()
    res = run(
        path,
        out_dir=workdir / "out",
        mapping_path=workdir / f"mapping_{name}_{seed}.yaml",  # fresh: never reuse
        backend=backend,
        threshold=threshold,
        auto_yes=True,
        say=lambda s: None,
    )
    secs = time.time() - t0
    cols = []
    for c, t in truth.items():
        d = res.final.columns[c]
        cols.append(
            {
                "column": c,
                "truth": t,
                "suggested": d.suggested,
                "confidence": d.confidence,
                "status": d.status,
                "auto_correct": d.status == "auto" and d.target == t,
                "suggestion_correct": d.suggested == t,
            }
        )
    return {
        "dataset": name,
        "seed": seed,
        "info": info,
        "seconds": round(secs, 1),
        "synonym_overlap": round(synonym_overlap(list(truth)), 3),
        "columns": cols,
        "findings": [f.rule for f in res.quality.findings],
        "model": res.proposal.model if res.proposal else None,
        "llm_calls": res.proposal.llm_calls if res.proposal else 0,
    }


def summarise(runs: list[dict]) -> dict:
    cols = [c for r in runs for c in r["columns"]]
    auto = [c for c in cols if c["status"] == "auto"]
    out = {
        "runs": len(runs),
        "columns": len(cols),
        "auto_accepted": len(auto),
        "auto_correct": sum(c["auto_correct"] for c in auto),
        "to_human": sum(c["status"] == "pending" for c in cols),
        "suggestion_correct": sum(c["suggestion_correct"] for c in cols),
        "silent_errors": sum(not c["auto_correct"] for c in auto),
        "llm_calls": sum(r.get("llm_calls", 0) for r in runs),
        "models": sorted({r["model"] for r in runs if r.get("model")}),
    }
    out["auto_precision"] = round(out["auto_correct"] / max(out["auto_accepted"], 1), 3)
    out["suggestion_acc"] = round(out["suggestion_correct"] / max(out["columns"], 1), 3)
    out["human_share"] = round(out["to_human"] / max(out["columns"], 1), 3)
    return out


def markdown_table(summary: dict, backend: str, threshold: float) -> str:
    head = (
        f"Backend `{backend}`, threshold {threshold}"
        + (f", model `{', '.join(summary['ALL']['models'])}`" if summary["ALL"]["models"] else "")
        + f", {summary['ALL']['llm_calls']} LLM calls\n\n"
        "| Dataset | Runs | Columns | Auto-accepted | Auto correct | Silent errors | "
        "To human | Top suggestion correct |\n|---|---|---|---|---|---|---|---|\n"
    )
    rows = []
    for name, s in summary.items():
        rows.append(
            f"| {name} | {s['runs']} | {s['columns']} | {s['auto_accepted']} | "
            f"{s['auto_correct']} ({s['auto_precision']:.1%}) | {s['silent_errors']} | "
            f"{s['to_human']} ({s['human_share']:.1%}) | "
            f"{s['suggestion_correct']} ({s['suggestion_acc']:.1%}) |"
        )
    return head + "\n".join(rows) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="heuristic")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    ap.add_argument("--datasets", nargs="*", default=list(LOADERS))
    args = ap.parse_args(argv)

    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        for name in args.datasets:
            clean = LOADERS[name]()
            for seed in range(args.seeds):
                r = evaluate_one(name, clean, seed, args.backend, args.threshold, Path(tmp))
                s = summarise([r])
                print(
                    f"{name:26} seed {seed}: {s['auto_correct']}/{s['auto_accepted']} auto correct, "
                    f"{s['to_human']} to human, {s['columns']} cols ({r['seconds']}s)",
                    flush=True,
                )
                runs.append(r)

    summary = {n: summarise([r for r in runs if r["dataset"] == n]) for n in args.datasets}
    summary["ALL"] = summarise(runs)
    RESULTS.mkdir(exist_ok=True)
    stem = f"{args.backend}_t{args.threshold}"
    (RESULTS / f"{stem}.json").write_text(
        json.dumps({"summary": summary, "runs": runs, "header_variants": HEADER_VARIANTS}, indent=1)
    )
    table = markdown_table(summary, args.backend, args.threshold)
    (RESULTS / f"{stem}.md").write_text(table)
    print()
    print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
