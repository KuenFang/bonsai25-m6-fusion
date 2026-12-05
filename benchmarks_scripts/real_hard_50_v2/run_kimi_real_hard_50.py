"""Run Kimi K3.1 Pro (moonshotai/kimi-k3.1-pro via dsh headless nvidia-nim, pure model / tools disabled)
on Real-Hard-50 v2 with resumable JSONL checkpointing and 429 exponential backoff."""

from __future__ import annotations
import argparse
import concurrent.futures
import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from grader_real_hard_50 import grade_item

DSH_CMD = r"C:\llm\tools\npm-global\dsh.cmd"

PATCH_YAML = """- id: authorization
  disabled: false
- id: credentials
  disabled: false
- id: agent-default-model
  config:
    provider: nvidia-nim
    model: moonshotai/kimi-k3.1-pro
    reasoningEffort: high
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


def call_kimi(prompt: str, patch_path: Path, timeout_s: int = 420) -> Dict[str, Any]:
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
        err = "" if (proc.returncode == 0 and out) else f"rc={proc.returncode}:{(proc.stderr or '')[-220:]}"
        return {"content": out, "elapsed_s": elapsed, "timed_out": False, "error": err}
    except subprocess.TimeoutExpired:
        return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "timed_out": True, "error": "timeout"}
    except Exception as e:
        return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "timed_out": False, "error": str(e)[:200]}


def summarize(recs: List[Dict[str, Any]]) -> Dict[str, Any]:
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
    return {
        "n": len(recs),
        "correct": ok_all,
        "acc_pct": round(100.0 * ok_all / len(recs), 2) if recs else 0.0,
        "penalized_pct": round(100.0 * (ok_all - 0.5 * to_all) / len(recs), 2) if recs else 0.0,
        "timeouts": to_all,
        "avg_s": round(sum(x["elapsed_s"] for x in recs) / len(recs), 2) if recs else 0.0,
        "by_domain": dom_stats,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "real_hard_50_v2.jsonl"))
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "results"))
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=420)
    ap.add_argument("--retry-timeouts", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_path = out_dir / "_kimi_rh50_patch.yml"
    patch_path.write_text(PATCH_YAML, encoding="utf-8")

    jsonl_path = out_dir / "rh50_kimi_k31_pro.jsonl"
    prog_path = out_dir / "rh50_kimi_k31_pro_progress.json"

    items = [json.loads(ln) for ln in Path(args.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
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

    pending = [it for it in items if int(it["idx"]) not in done_map]
    print(f"[kimi_k31_pro] total={len(items)} done={len(done_map)} pending={len(pending)} workers={args.workers}", flush=True)

    lock = threading.Lock()
    rate_lock = threading.Lock()
    last_launch = [0.0]

    def run_one(it: Dict[str, Any]) -> None:
        # Stagger launches by at least 8s to avoid NVIDIA NIM 429 burst throttling
        with rate_lock:
            now = time.monotonic()
            wait = max(0.0, 8.0 - (now - last_launch[0]))
            if wait > 0:
                time.sleep(wait)
            last_launch[0] = time.monotonic()

        r = {"content": "", "elapsed_s": 0.0, "timed_out": False, "error": "not_run"}
        st, det = "wrong", "not_run"
        for attempt in range(1, 5):
            r = call_kimi(it["prompt"], patch_path, timeout_s=args.timeout)
            if r["timed_out"]:
                st, det = "timeout", "timeout"
                break
            if r["error"]:
                # Retry on 429 / transient API error
                wait_s = 25 * attempt
                print(f"  [kimi retry {attempt}/4] #{it['idx']:02d} {r['error'][:80]} -> sleep {wait_s}s", flush=True)
                time.sleep(wait_s)
                st, det = "wrong", f"api_err:{r['error'][:160]}"
                continue
            st, det = grade_item(it, r["content"])
            break

        rec = {
            "idx": it["idx"],
            "id": it["id"],
            "domain": it["domain"],
            "type": it["type"],
            "model": "moonshotai/kimi-k3.1-pro",
            "status": st,
            "detail": det,
            "elapsed_s": r["elapsed_s"],
            "content_len": len(r["content"]),
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
        with lock:
            done_map[int(it["idx"])] = rec
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ordered = [done_map[k] for k in sorted(done_map)]
            summary = summarize(ordered)
            prog_path.write_text(json.dumps({"name": "kimi_k31_pro", "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  [KIMI] #{it['idx']:02d} {it['id']:38s} -> {st:7s} ({r['elapsed_s']:5.1f}s) "
                f"| cum={summary['correct']}/{summary['n']} ({summary['acc_pct']:.1f}%) | {det[:65]}",
                flush=True,
            )

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            list(ex.map(run_one, pending))
        final = summarize([done_map[k] for k in sorted(done_map)])
        print("\n=== FINAL [kimi_k31_pro] ===", flush=True)
        print(json.dumps(final, ensure_ascii=False, indent=2), flush=True)
    finally:
        if patch_path.exists():
            try:
                patch_path.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
