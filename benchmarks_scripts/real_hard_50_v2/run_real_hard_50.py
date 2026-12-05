"""Universal resumable benchmark runner for Real-Hard-50 v2.

Supports:
  - OpenAI-compatible endpoints (Bonsai 2.5 Direct/M6, Qwen4 Direct 32K, future 27B+table)
  - Optional `dsh headless` cloud providers (DeepSeek V4.1-Flash Max, Kimi K3.1 Pro)

Examples:
  python run_real_hard_50.py --name bonsai25_m6_nolora --base-url http://127.0.0.1:8079/v1 --model bonsai2.5-27b-nolora --workers 2
  python run_real_hard_50.py --name qwen4_direct_32k --base-url http://127.0.0.1:8086/v1 --model qwen4-35b-a3b-direct --max-tokens 32768 --workers 2
"""

from __future__ import annotations
import argparse
import concurrent.futures
import json
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from grader_real_hard_50 import grade_item


def call_openai(base_url: str, model: str, prompt: str, max_tokens: int, timeout_s: int, temperature: float) -> Dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    if temperature >= 0:
        body["temperature"] = temperature
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer local-bench"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        headers = {k.lower(): v for k, v in resp.headers.items()}
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    content = msg.get("content") or ""
    usage = data.get("usage") or {}
    return {
        "content": content,
        "tokens": usage.get("completion_tokens") or usage.get("total_tokens") or 0,
        "route": headers.get("x-m6-route", "direct"),
        "lora_active": headers.get("x-bonsai-lora-active", "?"),
    }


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
    ap.add_argument("--name", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8079/v1")
    ap.add_argument("--model", required=True)
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "real_hard_50_v2.jsonl"))
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "results"))
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--indices", default="", help="Optional comma-separated 1-based idx subset")
    ap.add_argument("--retry-http-err", action="store_true", help="Retry previously failed http_err/timeout items")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / f"rh50_{args.name}.jsonl"
    prog_path = out_dir / f"rh50_{args.name}_progress.json"

    items = [json.loads(ln) for ln in Path(args.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if args.indices:
        want = {int(x.strip()) for x in args.indices.split(",") if x.strip()}
        items = [it for it in items if it["idx"] in want]

    done_map: Dict[int, Dict[str, Any]] = {}
    if jsonl_path.exists():
        for ln in jsonl_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rec = json.loads(ln)
                if args.retry_http_err and (
                    str(rec.get("detail", "")).startswith("http_err:") or rec.get("status") == "timeout"
                ):
                    done_map.pop(rec["idx"], None)
                    continue
                done_map[rec["idx"]] = rec

    pending = [it for it in items if it["idx"] not in done_map]
    print(f"[{args.name}] total={len(items)} already_done={len(done_map)} pending={len(pending)} workers={args.workers}", flush=True)

    lock = threading.Lock()

    def run_one(it: Dict[str, Any]) -> None:
        t0 = time.monotonic()
        try:
            resp = call_openai(args.base_url, args.model, it["prompt"], args.max_tokens, args.timeout, args.temperature)
            st, det = grade_item(it, resp["content"])
            toks = resp["tokens"]
            route = resp["route"]
            lora = resp["lora_active"]
        except TimeoutError:
            st, det, toks, route, lora = "timeout", "timeout", 0, "error", "?"
        except Exception as e:
            em = str(e)
            is_to = "timed out" in em.lower() or "timeout" in em.lower()
            st = "timeout" if is_to else "wrong"
            det = "timeout" if is_to else f"http_err:{em[:160]}"
            toks, route, lora = 0, "error", "?"
        elapsed = round(time.monotonic() - t0, 2)
        rec = {
            "idx": it["idx"],
            "id": it["id"],
            "domain": it["domain"],
            "type": it["type"],
            "model": args.model,
            "status": st,
            "detail": det,
            "elapsed_s": elapsed,
            "tokens": toks,
            "route": route,
            "lora_active": lora,
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
        with lock:
            done_map[it["idx"]] = rec
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ordered = [done_map[k] for k in sorted(done_map)]
            summary = summarize(ordered)
            prog_path.write_text(json.dumps({"name": args.name, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  #{it['idx']:02d} {it['id']:38s} -> {st:7s} ({elapsed:6.1f}s) "
                f"| cum={summary['correct']}/{summary['n']} ({summary['acc_pct']:.1f}%) | {det[:65]}",
                flush=True,
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(run_one, pending))

    final = summarize([done_map[k] for k in sorted(done_map)])
    print(f"\n=== FINAL [{args.name}] ===", flush=True)
    print(json.dumps(final, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
