"""Run z-ai/glm-5.3-flash (high reasoning, direct NVIDIA NIM HTTP with SafeRpmPacer)
on Real-Hard-50 v2 with resumable JSONL checkpointing and zero key leakage."""

from __future__ import annotations
import argparse
import concurrent.futures
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List

from grader_real_hard_50 import grade_item


def load_nvidia_api_key() -> str:
    env_k = os.environ.get("NVIDIA_API_KEY", "").strip()
    if env_k:
        return env_k
    cred_path = Path(os.environ["USERPROFILE"]) / ".dsh" / ".credentials.yaml"
    if cred_path.exists():
        text = cred_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^\s*NVIDIA_API_KEY\s*:\s*['\"]?([^\r\n'\"]+)['\"]?\s*$", text, re.M)
        if m:
            return m.group(1).strip()
    raise RuntimeError("NVIDIA_API_KEY not found")


class SafeRpmPacer:
    def __init__(self, rpm: int = 28, min_gap_s: float = 2.2):
        self.rpm = max(1, rpm)
        self.min_gap_s = min_gap_s
        self._lock = threading.Lock()
        self._timestamps: Deque[float] = deque()
        self._last_launch = 0.0
        self._cooldown_until = 0.0
        self.rate_limit_hits = 0

    def acquire(self) -> None:
        while True:
            wait_s = 0.0
            with self._lock:
                now = time.monotonic()
                if now < self._cooldown_until:
                    wait_s = self._cooldown_until - now
                else:
                    while self._timestamps and (now - self._timestamps[0]) >= 60.5:
                        self._timestamps.popleft()
                    if len(self._timestamps) >= self.rpm:
                        wait_s = 60.5 - (now - self._timestamps[0]) + 0.1
                    elif (now - self._last_launch) < self.min_gap_s:
                        wait_s = self.min_gap_s - (now - self._last_launch)
                    else:
                        self._timestamps.append(now)
                        self._last_launch = now
                        return
            time.sleep(min(max(wait_s, 0.05), 5.0))

    def trigger_cooldown(self, seconds: float) -> None:
        with self._lock:
            self.rate_limit_hits += 1
            until = time.monotonic() + seconds
            if until > self._cooldown_until:
                self._cooldown_until = until
            self.min_gap_s = min(4.0, self.min_gap_s + 0.3)


def sanitize_err(msg: str, api_key: str) -> str:
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "<REDACTED>")
    return msg[:220]


def call_nim_chat(
    pacer: SafeRpmPacer,
    api_key: str,
    base_url: str,
    model: str,
    prompt: str,
    reasoning_effort: str = "high",
    temperature: float = 0.2,
    max_tokens: int = 32768,
    timeout_s: int = 420,
    max_retries: int = 8,
    use_stream: bool = False,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": use_stream,
    }
    if use_stream:
        payload["stream_options"] = {"include_usage": True}
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort

    body_bytes = json.dumps(payload).encode("utf-8")
    url = f"{base_url.rstrip('/')}/chat/completions"

    last_err = ""
    for attempt in range(1, max_retries + 1):
        pacer.acquire()
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "Accept": "text/event-stream" if use_stream else "application/json",
            },
            method="POST",
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                if not use_stream:
                    raw = resp.read().decode("utf-8", errors="replace")
                    data = json.loads(raw)
                    choice = (data.get("choices") or [{}])[0]
                    msg = choice.get("message") or {}
                    content = msg.get("content") or ""
                    usage = data.get("usage") or {}
                    finish_reason = str(choice.get("finish_reason") or "")
                    tokens = int(usage.get("completion_tokens") or 0)
                else:
                    parts = []
                    finish_reason = ""
                    tokens = 0
                    for raw_line in resp:
                        if (time.perf_counter() - t0) > timeout_s:
                            raise TimeoutError("stream wall timeout")
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line.startswith("data:"):
                            continue
                        ds = line[5:].strip()
                        if ds == "[DONE]":
                            break
                        try:
                            ev = json.loads(ds)
                        except Exception:
                            continue
                        if ev.get("usage"):
                            tokens = int(ev["usage"].get("completion_tokens") or tokens)
                        choices = ev.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            if delta.get("content"):
                                parts.append(delta["content"])
                            if choices[0].get("finish_reason"):
                                finish_reason = str(choices[0]["finish_reason"])
                    content = "".join(parts)
            elapsed = round(time.perf_counter() - t0, 2)
            if not content.strip() and finish_reason != "length" and attempt < max_retries:
                backoff = min(45.0, 10.0 * attempt)
                time.sleep(backoff)
                last_err = f"empty_content_retry(fr={finish_reason},tok={tokens})"
                continue
            return {
                "content": content,
                "elapsed_s": elapsed,
                "tokens": tokens,
                "finish_reason": finish_reason,
                "timed_out": False,
                "error": "",
            }
        except urllib.error.HTTPError as e:
            code = e.code
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:180]
            except Exception:
                pass
            last_err = sanitize_err(f"HTTP {code}: {err_body}", api_key)
            if code in (429, 500, 502, 503, 504, 529) and attempt < max_retries:
                backoff = min(90.0, 15.0 * (1.5 ** (attempt - 1)))
                if code in (429, 529):
                    pacer.trigger_cooldown(backoff)
                time.sleep(backoff)
                continue
            return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "tokens": 0, "finish_reason": "error", "timed_out": False, "error": last_err}
        except (TimeoutError, socket.timeout):
            return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "tokens": 0, "finish_reason": "timeout", "timed_out": True, "error": "timeout"}
        except Exception as e:
            em = sanitize_err(str(e), api_key)
            if "timed out" in em.lower():
                return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "tokens": 0, "finish_reason": "timeout", "timed_out": True, "error": "timeout"}
            last_err = em
            if attempt < max_retries:
                time.sleep(min(60.0, 10.0 * attempt))
                continue
            return {"content": "", "elapsed_s": round(time.perf_counter() - t0, 2), "tokens": 0, "finish_reason": "error", "timed_out": False, "error": last_err}
    return {"content": "", "elapsed_s": 0.0, "tokens": 0, "finish_reason": "error", "timed_out": False, "error": last_err}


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
    ap.add_argument("--name", default="glm53_flash")
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "real_hard_50_v2.jsonl"))
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "results"))
    ap.add_argument("--base-url", default="https://integrate.api.nvidia.com/v1")
    ap.add_argument("--model", default="z-ai/glm-5.3-flash")
    ap.add_argument("--reasoning", default="high")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--rpm", type=int, default=26)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--timeout", type=int, default=420)
    ap.add_argument("--retry-timeouts", action="store_true")
    ap.add_argument("--retry-empty", action="store_true")
    ap.add_argument("--stream", action="store_true")
    args = ap.parse_args()

    api_key = load_nvidia_api_key()
    pacer = SafeRpmPacer(rpm=args.rpm, min_gap_s=2.2)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / f"rh50_{args.name}.jsonl"
    prog_path = out_dir / f"rh50_{args.name}_progress.json"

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
                if args.retry_empty and rec.get("detail") == "empty_response" and rec.get("finish_reason") != "length":
                    continue
                done_map[int(rec["idx"])] = rec

    pending = [it for it in items if int(it["idx"]) not in done_map]
    print(f"[{args.name}] total={len(items)} done={len(done_map)} pending={len(pending)} workers={args.workers}", flush=True)

    lock = threading.Lock()

    def run_one(it: Dict[str, Any]) -> None:
        r = call_nim_chat(
            pacer=pacer,
            api_key=api_key,
            base_url=args.base_url,
            model=args.model,
            prompt=it["prompt"],
            reasoning_effort=args.reasoning,
            max_tokens=args.max_tokens,
            timeout_s=args.timeout,
            use_stream=args.stream,
        )
        if r["timed_out"]:
            st, det = "timeout", "timeout"
        elif r["error"]:
            st, det = "wrong", f"api_err:{r['error'][:160]}"
        else:
            st, det = grade_item(it, r["content"])

        rec = {
            "idx": it["idx"],
            "id": it["id"],
            "domain": it["domain"],
            "type": it["type"],
            "model": args.model,
            "status": st,
            "detail": det,
            "elapsed_s": r["elapsed_s"],
            "tokens": r["tokens"],
            "finish_reason": r["finish_reason"],
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
        with lock:
            done_map[int(it["idx"])] = rec
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ordered = [done_map[k] for k in sorted(done_map)]
            summary = summarize(ordered)
            prog_path.write_text(json.dumps({"name": args.name, "rate_limit_hits": pacer.rate_limit_hits, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  [{args.name.upper()}] #{it['idx']:02d} {it['id']:38s} -> {st:7s} ({r['elapsed_s']:5.1f}s, {r['tokens']:5d}t) "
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
