"""Command-line entry point.

onboard run   FILE [--yes] [--backend heuristic|claude-code|anthropic] ...
onboard profile FILE
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from agent.map_columns import BACKENDS
from agent.pipeline import run
from agent.profile import profile_file
from agent.review import DEFAULT_THRESHOLD


def _date(s: str) -> date:
    return date.fromisoformat(s)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="onboard", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="profile, map, review, validate and report one file")
    r.add_argument("file")
    r.add_argument("--out", default="out", help="output directory (default: out)")
    r.add_argument("--mapping", default="mapping.yaml", help="reviewed mappings file")
    r.add_argument(
        "--backend",
        default="heuristic",
        choices=BACKENDS,
        help="who proposes the mapping (default: heuristic, needs no API key); "
        "hybrid-* asks the LLM only about columns the heuristic is unsure of",
    )
    r.add_argument("--model", default=None, help="model id for LLM backends")
    r.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    r.add_argument(
        "--yes",
        action="store_true",
        help="silent mode: accept mappings above threshold, leave the rest pending",
    )
    r.add_argument("--stores", default=None, help="store master CSV/Excel for unknown_store_id")
    r.add_argument("--date-min", type=_date, default=None)
    r.add_argument("--date-max", type=_date, default=None)

    pr = sub.add_parser("profile", help="print the column profile as JSON")
    pr.add_argument("file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "profile":
        json.dump(profile_file(args.file), sys.stdout, indent=2, ensure_ascii=False, default=str)
        print()
        return 0
    res = run(
        args.file,
        out_dir=args.out,
        mapping_path=args.mapping,
        backend=args.backend,
        model=args.model,
        threshold=args.threshold,
        auto_yes=args.yes,
        stores_path=args.stores,
        date_min=args.date_min,
        date_max=args.date_max,
    )
    return 1 if any(f.severity == "error" for f in res.quality.findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
