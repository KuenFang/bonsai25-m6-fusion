import concurrent.futures
import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from run_aa300_m5 import ask_with_conn_retry
from run_ood200_ab_m5_vs_m52 import build_ood_prompt, grade_ood
from run_overnight_suite import build_prompt_for, grade_extra_item

PLAIN_SYSTEM_PROMPT = "You are a helpful, accurate assistant."


def wait_server(timeout_s: int = 30):
    for _ in range(timeout_s):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise RuntimeError("ninfer-serve not ready on 8080")


def load_jsonl(p: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in open(p, encoding="utf-8") if ln.strip()]


def pick_10_high_discrimination() -> List[Dict[str, Any]]:
    root = Path(r"C:\llm\bench-two-pass-aa300")
    ood_items = {int(d["ood_idx"]): d for d in load_jsonl(root / "datasets_ood/ood_100.jsonl")}
    ood_m5 = {int(d["ood_idx"]): d for d in load_jsonl(root / "results_ood100_ab/bonsai25_ood100_m5.jsonl")}
    ood_m52 = {int(d["ood_idx"]): d for d in load_jsonl(root / "results_ood100_ab/bonsai25_ood100_m52.jsonl")}

    aime_items = {int(d["idx"]): d for d in load_jsonl(root / "datasets_extra/aime_2425.jsonl")}
    aime_m52 = {int(d["idx"]): d for d in load_jsonl(root / "results_m52_full/bonsai25_m52_aime_2425.jsonl")}

    he_items = {int(d["idx"]): d for d in load_jsonl(root / "datasets_extra/humaneval_plus.jsonl")}
    he_m52 = {int(d["idx"]): d for d in load_jsonl(root / "results_m52_full/bonsai25_m52_humaneval_plus.jsonl")}

    selected = []

    # 1. SimpleQA (3): 1 wrong->correct rescued by M5.2 + 2 wrong->abstained caught by M5.2
    sq_w2c = [k for k, v in ood_m52.items() if v["source"] == "SimpleQA" and v["transition"] == "wrong->correct"]
    sq_w2a = [k for k, v in ood_m52.items() if v["source"] == "SimpleQA" and v["transition"] == "wrong->abstained"]
    for k in (sq_w2c[:1] + sq_w2a[:2]):
        selected.append({
            "slot": f"SimpleQA/{ood_items[k]['id']}",
            "kind": "ood",
            "item": ood_items[k],
            "prev_r1": ood_m52[k]["r1"]["status"],
            "prev_m5": ood_m5[k]["final"]["status"],
            "prev_m52": ood_m52[k]["final"]["status"],
            "prev_m52_s": ood_m52[k]["final"]["total_elapsed_s"],
            "why": f"M5.2 {ood_m52[k]['transition']}",
        })

    # 2. SuperGPQA (2): 1 where M5 collapsed (c->w) & M5.2 held (c->c) + 1 hard wrong->wrong
    sg_diff = [k for k, v in ood_m52.items() if v["source"] == "SuperGPQA" and v["final"]["status"] == "correct" and ood_m5[k]["final"]["status"] != "correct"]
    sg_ww = [k for k, v in ood_m52.items() if v["source"] == "SuperGPQA" and v["transition"] == "wrong->wrong"]
    for k in (sg_diff[:1] + sg_ww[:1]):
        selected.append({
            "slot": f"SuperGPQA/{ood_items[k]['id']}",
            "kind": "ood",
            "item": ood_items[k],
            "prev_r1": ood_m52[k]["r1"]["status"],
            "prev_m5": ood_m5[k]["final"]["status"],
            "prev_m52": ood_m52[k]["final"]["status"],
            "prev_m52_s": ood_m52[k]["final"]["total_elapsed_s"],
            "why": f"M5={ood_m5[k]['final']['status']}, M5.2={ood_m52[k]['final']['status']}",
        })

    # 3. AIME 24+25 (2): 1 rescued by M5.2 (w->c) + 1 hard wrong->wrong
    ai_w2c = [k for k, v in aime_m52.items() if v["transition"] == "wrong->correct"]
    ai_ww = [k for k, v in aime_m52.items() if v["transition"] == "wrong->wrong"]
    for k in (ai_w2c[:1] + ai_ww[:1]):
        selected.append({
            "slot": f"AIME/{aime_items[k]['id']}",
            "kind": "extra",
            "item": aime_items[k],
            "prev_r1": aime_m52[k]["r1"]["status"],
            "prev_m5": "n/a",
            "prev_m52": aime_m52[k]["m52"]["status"],
            "prev_m52_s": aime_m52[k]["m52"]["total_elapsed_s"],
            "why": f"M5.2 {aime_m52[k]['transition']}",
        })

    # 4. Coding (2): 1 HumanEval+ rescued by M5.2 (w->c) + 1 MBPP+ hard wrong->wrong
    he_w2c = [k for k, v in he_m52.items() if v["transition"] == "wrong->correct"]
    for k in he_w2c[:1]:
        selected.append({
            "slot": f"HumanEval+/{he_items[k]['id']}",
            "kind": "extra",
            "item": he_items[k],
            "prev_r1": he_m52[k]["r1"]["status"],
            "prev_m5": "n/a",
            "prev_m52": he_m52[k]["m52"]["status"],
            "prev_m52_s": he_m52[k]["m52"]["total_elapsed_s"],
            "why": f"M5.2 {he_m52[k]['transition']}",
        })
    mb_ww = [k for k, v in ood_m52.items() if v["source"] == "MBPPPlus" and v["transition"] == "wrong->wrong"]
    for k in mb_ww[:1]:
        selected.append({
            "slot": f"MBPP+/{ood_items[k]['id']}",
            "kind": "ood",
            "item": ood_items[k],
            "prev_r1": ood_m52[k]["r1"]["status"],
            "prev_m5": ood_m5[k]["final"]["status"],
            "prev_m52": ood_m52[k]["final"]["status"],
            "prev_m52_s": ood_m52[k]["final"]["total_elapsed_s"],
            "why": "hard coding fail",
        })

    # 5. IFEval (1): 1 hard wrong->wrong constraint problem
    if_ww = [k for k, v in ood_m52.items() if v["source"] == "IFEval" and v["transition"] == "wrong->wrong"]
    for k in if_ww[:1]:
        selected.append({
            "slot": f"IFEval/{ood_items[k]['id']}",
            "kind": "ood",
            "item": ood_items[k],
            "prev_r1": ood_m52[k]["r1"]["status"],
            "prev_m5": ood_m5[k]["final"]["status"],
            "prev_m52": ood_m52[k]["final"]["status"],
            "prev_m52_s": ood_m52[k]["final"]["total_elapsed_s"],
            "why": "hard constraint fail",
        })

    assert len(selected) == 10, f"Expected 10 items, got {len(selected)}"
    return selected


def run_one(entry: Dict[str, Any]) -> Dict[str, Any]:
    it = entry["item"]
    if entry["kind"] == "ood":
        prompt, _ = build_ood_prompt(it)
        resp = ask_with_conn_retry(
            "http://127.0.0.1:8080/v1", "bonsai2.5-27b",
            PLAIN_SYSTEM_PROMPT, prompt, "max", 0.25, 40960, 1200,
        )
        st, parsed = grade_ood(it, resp["content"], resp["timed_out"], bool(resp["error"]))
    else:
        prompt = build_prompt_for(it)
        resp = ask_with_conn_retry(
            "http://127.0.0.1:8080/v1", "bonsai2.5-27b",
            PLAIN_SYSTEM_PROMPT, prompt, "max", 0.25, 40960, 1200,
        )
        st, parsed = grade_extra_item(it, resp["content"], resp["timed_out"], bool(resp["error"]))
    return {
        "slot": entry["slot"],
        "why": entry["why"],
        "prev_r1": entry["prev_r1"],
        "prev_m5": entry["prev_m5"],
        "prev_m52": entry["prev_m52"],
        "prev_m52_s": entry["prev_m52_s"],
        "single_max_status": st,
        "single_max_parsed": str(parsed)[:80],
        "single_max_s": resp["elapsed_s"],
        "single_max_tokens": resp["completion_tokens"],
        "finish_reason": resp["finish_reason"],
    }


def main():
    wait_server(30)
    picked = pick_10_high_discrimination()
    print(f"[10Q SINGLE-MAX ABLATION] Running {len(picked)} high-discrimination questions (reasoning_effort=max, 32K thinking, NO M5.2)...", flush=True)
    t0 = time.perf_counter()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(run_one, e) for e in picked]
        for f in concurrent.futures.as_completed(futs):
            r = f.result()
            results.append(r)
            print(
                f"  DONE {r['slot']:28s} | M5.2={r['prev_m52']:9s} ({r['prev_m52_s']:5.1f}s) vs SingleMAX={r['single_max_status']:9s} ({r['single_max_s']:5.1f}s, {r['single_max_tokens']:5d} tok)",
                flush=True,
            )
    order = {e["slot"]: i for i, e in enumerate(picked)}
    results.sort(key=lambda x: order[x["slot"]])
    out_p = Path(r"C:\llm\bench-two-pass-aa300\results_ood100_ab\single_max_10q_ablation.json")
    out_p.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"=== COMPLETE in {time.perf_counter()-t0:.1f}s | saved to {out_p} ===", flush=True)


if __name__ == "__main__":
    main()
