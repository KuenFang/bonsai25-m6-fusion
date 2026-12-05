"""Run DeepSeek-V4.1-Flash Max (deepseek-account / deepseek-flash / reasoningEffort: max
via dsh headless, pure model / tools disabled) on Real-Hard-50 v2 in 2 priority waves:
  - Wave 1: Union of ALL indices where ANY prior model (B2.5, Kimi, GLM-5.3, MiniMax M3.1) failed
  - Wave 2: Remaining unanimous-pass indices (runs automatically if quota remains)

Stops cleanly if account quota/balance exhaustion is detected, preserving all checkpoints.
"""

from __future__ import annotations
import argparse
import concurrent.futures
import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Set

from grader_real_hard_50 import grade_item

DSH_CMD = r"C:\llm\tools\npm-global\dsh.cmd"

PATCH_YAML = """- id: authorization
  disabled: false
- id: credentials
  disabled: false
- id: deepseek-account
  disabled: false
- id: agent-default-model
  config:
    provider: deepseek-account
    model: {model}
    reasoningEffort: {effort}
- id: tool-pwsh
  disabled: true
- id: tool-fs
  disabled: true
- id: tool-fs-search
  disabled: true
- id: tool-web
  disabled: true
- id: tool-subagent
  disabled: true
- id: tool-subagent-fork
  disabled: true
- id: tool-agent-team
  disabled: true
"""

QUOTA_KEYWORDS = (
    "insufficient",
    "quota",
    "balance",
    "credit",
    "payment required",
    "402",
    "exceeded",
    "usage limit",
)


def is_quota_error(err: str) -> bool:
    low = (err or "").lower()
    return any(k in low for k in QUOTA_KEYWORDS)


def call_ds(prompt: str, patch_path: Path, timeout_s: int = 360) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [DSH_CMD, "headless", "--patch", str(patch_path), "-"],
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        elapsed = round(time.perf_counter() - t0, 2)
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and not out and "```" in (proc.stderr or ""):
            out = (proc.stderr or "").strip()
        err = "" if (proc.returncode == 0 and out) else f"rc={proc.returncode}:{(proc.stderr or '')[-240:]}"
        return {"content": out, "elapsed_s": elapsed, "timed_out": False, "error": err}
    except subprocess.TimeoutExpired:
        return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "timed_out": True, "error": "timeout"}
    except Exception as e:
        return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "timed_out": False, "error": str(e)[:200]}


def compute_priority_union(results_dir: Path, peer_names: List[str]) -> Set[int]:
    failed_union: Set[int] = set()
    for name in peer_names:
        p = results_dir / f"rh50_{name}.jsonl"
        if not p.exists():
            continue
        latest: Dict[int, Dict[str, Any]] = {}
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rec = json.loads(ln)
                latest[int(rec["idx"])] = rec
        for idx, rec in latest.items():
            if rec.get("status") != "correct":
                failed_union.add(idx)
    return failed_union


def summarize(recs: List[Dict[str, Any]], wave1_set: Set[int]) -> Dict[str, Any]:
    by_dom: Dict[str, List[Dict[str, Any]]] = {}
    for r in recs:
        by_dom.setdefault(r["domain"], []).append(r)
    dom_stats = {}
    for d, lst in sorted(by_dom.items()):
        ok = sum(1 for x in lst if x["status"] == "correct")
        to = sum(1 for x in lst if x["status"] == "timeout")
        dom_stats[d] = {
            "n": len(lst),
            "correct": ok,
            "acc_pct": round(100.0 * ok / len(lst), 2),
            "timeout": to,
            "avg_s": round(sum(x["elapsed_s"] for x in lst) / len(lst), 2),
        }
    ok_all = sum(1 for x in recs if x["status"] == "correct")
    to_all = sum(1 for x in recs if x["status"] == "timeout")
    w1_recs = [r for r in recs if r["idx"] in wave1_set]
    w1_ok = sum(1 for r in w1_recs if r["status"] == "correct")
    return {
        "n": len(recs),
        "correct": ok_all,
        "acc_pct": round(100.0 * ok_all / len(recs), 2) if recs else 0.0,
        "penalized_pct": round(100.0 * (ok_all - 0.5 * to_all) / len(recs), 2) if recs else 0.0,
        "timeouts": to_all,
        "avg_s": round(sum(x["elapsed_s"] for x in recs) / len(recs), 2) if recs else 0.0,
        "wave1_hard_done": len(w1_recs),
        "wave1_hard_total": len(wave1_set),
        "wave1_hard_correct": w1_ok,
        "by_domain": dom_stats,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--effort", default="max")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=360)
    ap.add_argument("--retry-timeouts", action="store_true")
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "real_hard_50_v2.jsonl"))
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "results"))
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_path = out_dir / "_ds_rh50_patch.yml"
    patch_path.write_text(PATCH_YAML.format(model=args.model, effort=args.effort), encoding="utf-8")

    jsonl_path = out_dir / "rh50_ds_v41_flash_max.jsonl"
    prog_path = out_dir / "rh50_ds_v41_flash_max_progress.json"

    peers = ["bonsai25_m6_nolora", "kimi_k31_pro", "glm53_flash", "minimax_m31_flash"]
    wave1_set = compute_priority_union(out_dir, peers)

    items = [json.loads(ln) for ln in Path(args.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_idx = {int(it["idx"]): it for it in items}

    done_map: Dict[int, Dict[str, Any]] = {}
    if jsonl_path.exists():
        for ln in jsonl_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rec = json.loads(ln)
                if str(rec.get("detail", "")).startswith("api_err:"):
                    continue
                if args.retry_timeouts and rec.get("status") == "timeout":
                    continue
                done_map[int(rec["idx"])] = rec

    w1_pending = [by_idx[i] for i in sorted(wave1_set) if i not in done_map]
    w2_pending = [by_idx[i] for i in sorted(by_idx) if i not in wave1_set and i not in done_map]
    print(
        f"[ds_v41_flash_max] wave1_union={len(wave1_set)} (pending={len(w1_pending)}) | "
        f"wave2_rest={50 - len(wave1_set)} (pending={len(w2_pending)}) | already_done={len(done_map)}",
        flush=True,
    )
    print(f"  Wave 1 priority indices: {sorted(wave1_set)}", flush=True)

    lock = threading.Lock()
    stop_event = threading.Event()
    consec_api_err = [0]

    def run_one(it: Dict[str, Any], wave_tag: str) -> None:
        if stop_event.is_set():
            return
        r = {"content": "", "elapsed_s": 0.0, "timed_out": False, "error": "not_run"}
        st, det = "wrong", "not_run"
        for attempt in range(1, 4):
            if stop_event.is_set():
                return
            r = call_ds(it["prompt"], patch_path, timeout_s=args.timeout)
            if r["timed_out"]:
                st, det = "timeout", "timeout"
                break
            if r["error"]:
                if is_quota_error(r["error"]):
                    print(f"  [QUOTA STOP] #{it['idx']:02d} detected quota/balance exhaustion: {r['error'][:120]}", flush=True)
                    stop_event.set()
                    return
                wait_s = 20 * attempt
                print(f"  [ds retry {attempt}/3] #{it['idx']:02d} {r['error'][:90]} -> sleep {wait_s}s", flush=True)
                time.sleep(wait_s)
                st, det = "wrong", f"api_err:{r['error'][:160]}"
                continue
            st, det = grade_item(it, r["content"])
            break

        if stop_event.is_set():
            return

        with lock:
            if det.startswith("api_err:"):
                consec_api_err[0] += 1
                if consec_api_err[0] >= 3:
                    print("  [STOP] 3 consecutive API errors -> pausing cleanly to protect quota.", flush=True)
                    stop_event.set()
                    return
            else:
                consec_api_err[0] = 0

            rec = {
                "idx": it["idx"],
                "id": it["id"],
                "domain": it["domain"],
                "type": it["type"],
                "wave": wave_tag,
                "model": f"{args.model}:{args.effort}",
                "status": st,
                "detail": det,
                "elapsed_s": r["elapsed_s"],
                "content_len": len(r["content"]),
                "finished_at": datetime.now().isoformat(timespec="seconds"),
            }
            done_map[int(it["idx"])] = rec
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ordered = [done_map[k] for k in sorted(done_map)]
            summary = summarize(ordered, wave1_set)
            prog_path.write_text(json.dumps({"name": "ds_v41_flash_max", "stopped_quota": stop_event.is_set(), "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  [DS-V4.1 {wave_tag}] #{it['idx']:02d} {it['id']:38s} -> {st:7s} ({r['elapsed_s']:5.1f}s) "
                f"| cum={summary['correct']}/{summary['n']} ({summary['acc_pct']:.1f}%) | {det[:60]}",
                flush=True,
            )

    try:
        if w1_pending and not stop_event.is_set():
            print(f"\n--- Starting WAVE 1 ({len(w1_pending)} priority hard items) ---", flush=True)
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
                list(ex.map(lambda it: run_one(it, "W1"), w1_pending))
        if w2_pending and not stop_event.is_set():
            print(f"\n--- Wave 1 complete! Quota still available -> Starting WAVE 2 ({len(w2_pending)} remaining items) ---", flush=True)
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
                list(ex.map(lambda it: run_one(it, "W2"), w2_pending))
        final = summarize([done_map[k] for k in sorted(done_map)], wave1_set)
        prog_path.write_text(json.dumps({"name": "ds_v41_flash_max", "stopped_quota": stop_event.is_set(), "summary": final}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n=== FINAL [ds_v41_flash_max] ===", flush=True)
        print(json.dumps({"stopped_quota": stop_event.is_set(), **final}, ensure_ascii=False, indent=2), flush=True)
    finally:
        if patch_path.exists():
            try:
                patch_path.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
