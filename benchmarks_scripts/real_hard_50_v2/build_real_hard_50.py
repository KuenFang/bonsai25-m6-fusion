"""Build Real-Hard-50 v2 datasets (public JSONL + golden JSONL for self-testing)."""

from __future__ import annotations
import json
from collections import Counter
from pathlib import Path

from cat1_multifile import build_cat1_multifile
from cat2_python_stress import build_cat2_python_stress
from cat3_ps51_hard import build_cat3_ps51_hard
from cat4_shell_protocol import build_cat4_shell_protocol
from cat5_long_forensics import build_cat5_long_forensics


def build_all() -> None:
    out_dir = Path(__file__).resolve().parent
    all_items = (
        build_cat1_multifile()
        + build_cat2_python_stress()
        + build_cat3_ps51_hard()
        + build_cat4_shell_protocol()
        + build_cat5_long_forensics()
    )
    assert len(all_items) == 50, f"Expected 50 items, got {len(all_items)}"
    ids = [x["id"] for x in all_items]
    assert len(set(ids)) == 50, "Duplicate task IDs!"

    golden_path = out_dir / "real_hard_50_v2_golden.jsonl"
    public_path = out_dir / "real_hard_50_v2.jsonl"

    with golden_path.open("w", encoding="utf-8", newline="\n") as fg, \
         public_path.open("w", encoding="utf-8", newline="\n") as fp:
        for idx, item in enumerate(all_items, start=1):
            rec = {"idx": idx, **item}
            fg.write(json.dumps(rec, ensure_ascii=False) + "\n")
            pub = {k: v for k, v in rec.items() if k != "golden_response"}
            fp.write(json.dumps(pub, ensure_ascii=False) + "\n")

    dom_counts = Counter(x["domain"] for x in all_items)
    print(f"Built {len(all_items)} tasks -> {public_path.name} ({public_path.stat().st_size:,} bytes)")
    for dom, cnt in dom_counts.items():
        lens = [len(x["prompt"]) for x in all_items if x["domain"] == dom]
        print(f"  - {dom:24s}: {cnt:2d} tasks | prompt chars min={min(lens):,} avg={sum(lens)//len(lens):,} max={max(lens):,}")


if __name__ == "__main__":
    build_all()
