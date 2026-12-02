"""Build the example in examples/: a mangled 1,000-row UCI sample and its report."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.pipeline import run  # noqa: E402
from eval.datasets import TRUTH, load_uci  # noqa: E402
from eval.mangle import mangle  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "examples"

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    clean = load_uci().head(1000)
    messy, truth, info = mangle(clean, TRUTH["uci_online_retail_ii"], seed=0)
    src = OUT / "uci_retail_export.csv"
    messy.to_csv(src, index=False, sep=";")
    mapping = OUT / "mapping.yaml"
    mapping.unlink(missing_ok=True)
    run(src, out_dir=OUT, mapping_path=mapping, auto_yes=True)
    print("ground truth:", truth)
    print("mangling:", info)
