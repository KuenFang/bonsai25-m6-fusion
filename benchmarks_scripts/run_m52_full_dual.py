import argparse
import concurrent.futures
import json
import shutil
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from m52_cove_v2 import (
    M52_BLIND_CHECK_PROMPT,
    M52_FINAL_PROMPT,
    M52_PLAN_PROMPT,
    M52_SOLVER_PROMPT,
)
from run_aa300_glm53 import SafeRpmPacer, call_nim_chat, load_nvidia_api_key
from run_aa300_m5 import ask_with_conn_retry, query_gpu_snapshot
from run_overnight_suite import (
    build_prompt_for,
    extract_code_block,
    format_tail_for,
    grade_extra_item,
    score_extra,
)
from two_pass_engine import (
    FORMAT_INSTRUCTION,
    build_question_prompt,
    compute_scores,
    grade_aa_rule,
    load_aa_dataset,
    strip_to_clean_candidate,
)

# Full 5-benchmark order: prioritize the 4 benchmarks GLM hasn't measured yet, then full AA-300
FULL_5_ORDER = [
    ("aime_2425", "extra", r"C:\llm\bench-two-pass-aa300\datasets_extra\aime_2425.jsonl"),
    ("gpqa_diamond", "extra", r"C:\llm\bench-two-pass-aa300\datasets_extra\gpqa_diamond.jsonl"),
    ("humaneval_plus", "extra", r"C:\llm\bench-two-pass-aa300\datasets_extra\humaneval_plus.jsonl"),
    ("mmlu_pro_200", "extra", r"C:\llm\bench-two-pass-aa300\datasets_extra\mmlu_pro_200.jsonl"),
    ("aa300", "aa", r"C:\llm\bench-20-vs-25\datasets\raw\aa.csv"),
]


def probe_glm_ready(api_key: str, base_url: str, model: str) -> bool:
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": "Reply ok"}],
            "reasoning_effort": "low",
            "max_tokens": 32,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        print(f"[GLM PROBE] HTTP {e.code}", flush=True)
        return False
    except Exception as e:
        print(f"[GLM PROBE] {type(e).__name__}: {str(e)[:120]}", flush=True)
        return False


def wait_for_glm_unlock(api_key: str, base_url: str, model: str, check_every_s: int = 300):
    """Politely wait if NVIDIA NIM is still in 429 cooldown without hammering."""
    attempt = 0
    while True:
        attempt += 1
        if probe_glm_ready(api_key, base_url, model):
            print(f"[GLM UNLOCKED] HTTP 200 OK at {datetime.now().strftime('%H:%M:%S')} (probe #{attempt})", flush=True)
            return
        print(f"[GLM COOLDOWN] Still 429 at {datetime.now().strftime('%H:%M:%S')} (probe #{attempt}); waiting {check_every_s}s...", flush=True)
        time.sleep(check_every_s)


def run_m52_one(item: Dict[str, Any], kind: str, call_fn, is_glm: bool, max_tokens: int, timeout_s: int) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if kind == "aa":
        prompt = build_question_prompt(item)
        r1 = call_fn(M52_SOLVER_PROMPT, prompt, "high", 0.25, max_tokens, timeout_s)
        st1, ans1 = grade_aa_rule(r1["content"], item["answer"], r1["timed_out"], bool(r1["error"]))
        cand = strip_to_clean_candidate(r1["content"]) if not r1["timed_out"] and not r1["error"] else ""

        plan_user = (
            f"Original request:\nDomain: {item['domain']} / {item['subtopic']}\nQuestion: {item['question']}\n\n"
            f"Candidate answer:\n{cand or '(none)'}"
        )
        r_plan = call_fn(M52_PLAN_PROMPT, plan_user, "low", 0.1, 2048, timeout_s)
        plan_qs = (r_plan["content"] or "").strip()[:1500]

        check_user = f"Verification questions (answer each independently and honestly):\n{plan_qs or '1. Verify the exact factual entity or number requested.'}"
        r_check = call_fn(M52_BLIND_CHECK_PROMPT, check_user, ("high" if is_glm else "medium"), 0.1, 16384, timeout_s)
        check_notes = (r_check["content"] or "").strip()[:2200]

        final_user = (
            f"Original request:\nDomain: {item['domain']} / {item['subtopic']}\nQuestion: {item['question']}\n\n"
            f"Candidate answer (reasoning stripped):\n{cand or '(none)'}\n\n"
            f"Independent verification notes:\n{check_notes or '(none)'}"
            f"{FORMAT_INSTRUCTION}"
        )
        r_fin = call_fn(M52_FINAL_PROMPT, final_user, ("high" if is_glm else "medium"), 0.1, max_tokens, timeout_s)
        any_to = bool(r_plan["timed_out"] or r_check["timed_out"] or r_fin["timed_out"])
        any_err = bool(r_fin["error"]) and not any_to
        st2, ans2 = grade_aa_rule(r_fin["content"], item["answer"], any_to, any_err)

        return {
            "idx": item["idx"], "id": item["id"], "domain": item["domain"], "subtopic": item["subtopic"],
            "question": item["question"], "gold": item["answer"],
            "r1": {
                "status": st1, "answer": ans1, "clean_candidate": cand,
                "elapsed_s": r1["elapsed_s"], "tokens": r1["completion_tokens"],
                "finish_reason": r1["finish_reason"], "timed_out": r1["timed_out"],
                "error": r1["error"], "content": r1["content"][:1500],
            },
            "m52": {
                "status": st2, "answer": ans2,
                "verify_questions": plan_qs[:600], "verify_notes": check_notes[:800],
                "total_elapsed_s": round(time.perf_counter() - t0, 2),
                "total_tokens": r1["completion_tokens"] + r_plan["completion_tokens"] + r_check["completion_tokens"] + r_fin["completion_tokens"],
                "finish_reason": r_fin["finish_reason"], "timed_out": any_to,
                "error": r_fin["error"], "content": r_fin["content"][:1500],
            },
            "transition": f"{st1}->{st2}",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
    else:
        prompt = build_prompt_for(item)
        r1 = call_fn(M52_SOLVER_PROMPT, prompt, "high", 0.25, max_tokens, timeout_s)
        st1, ans1 = grade_extra_item(item, r1["content"], r1["timed_out"], bool(r1["error"]))
        if item["type"] == "python_code":
            cand = extract_code_block(r1["content"])[:4000] if not r1["timed_out"] and not r1["error"] else ""
        else:
            cand = strip_to_clean_candidate(r1["content"], max_chars=400) if not r1["timed_out"] and not r1["error"] else ""

        plan_user = f"Original request:\n{prompt}\n\nCandidate answer:\n{cand or '(none)'}"
        r_plan = call_fn(M52_PLAN_PROMPT, plan_user, "low", 0.1, 2048, timeout_s)
        plan_qs = (r_plan["content"] or "").strip()[:1500]

        check_user = f"Verification questions (answer each independently and rigorously):\n{plan_qs or '1. Independently verify the core derivation and edge cases.'}"
        r_check = call_fn(M52_BLIND_CHECK_PROMPT, check_user, ("high" if is_glm else "medium"), 0.1, 16384, timeout_s)
        check_notes = (r_check["content"] or "").strip()[:2200]

        final_user = (
            f"Original request:\n{prompt}\n\n"
            f"Candidate answer (reasoning stripped):\n{cand or '(none)'}\n\n"
            f"Independent verification notes:\n{check_notes or '(none)'}"
            f"{format_tail_for(item)}"
        )
        r_fin = call_fn(M52_FINAL_PROMPT, final_user, ("high" if is_glm else "medium"), 0.1, max_tokens, timeout_s)
        any_to = bool(r_plan["timed_out"] or r_check["timed_out"] or r_fin["timed_out"])
        any_err = bool(r_fin["error"]) and not any_to
        st2, ans2 = grade_extra_item(item, r_fin["content"], any_to, any_err)

        return {
            "idx": item["idx"], "id": item["id"], "source": item["source"], "type": item["type"],
            "gold": item.get("answer") or item.get("entry_point"),
            "r1": {
                "status": st1, "parsed": ans1, "elapsed_s": r1["elapsed_s"],
                "tokens": r1["completion_tokens"], "finish_reason": r1["finish_reason"],
                "timed_out": r1["timed_out"], "error": r1["error"],
            },
            "m52": {
                "status": st2, "parsed": ans2,
                "total_elapsed_s": round(time.perf_counter() - t0, 2),
                "total_tokens": r1["completion_tokens"] + r_plan["completion_tokens"] + r_check["completion_tokens"] + r_fin["completion_tokens"],
                "finish_reason": r_fin["finish_reason"], "timed_out": any_to, "error": r_fin["error"],
            },
            "transition": f"{st1}->{st2}",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }


def backup_file_to_drive(path: Path):
    try:
        gd = Path(r"<BACKUP_DIR>\bench-two-pass-aa300\m52_full")
        gd.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, gd / path.name)
    except Exception:
        pass


def run_full_track(
    track_name: str,
    workers: int,
    call_fn,
    is_glm: bool,
    out_root: Path,
    max_tokens: int,
    timeout_s: int,
    pacer: SafeRpmPacer = None,
    glm_api_key: str = "",
    only_bench: str = "",
):
    if is_glm:
        wait_for_glm_unlock(glm_api_key, "https://integrate.api.nvidia.com/v1", "z-ai/glm-5.3-flash", check_every_s=300)

    for bench_name, kind, ds_path in FULL_5_ORDER:
        if only_bench and bench_name != only_bench:
            continue
        if kind == "aa":
            items = load_aa_dataset(ds_path)
        else:
            with open(ds_path, encoding="utf-8") as f:
                items = [json.loads(ln) for ln in f if ln.strip()]

        out_jsonl = out_root / f"{track_name}_m52_{bench_name}.jsonl"
        prog_json = out_root / f"{track_name}_m52_{bench_name}_progress.json"

        done_map: Dict[int, Dict[str, Any]] = {}
        if out_jsonl.exists():
            with open(out_jsonl, encoding="utf-8") as f:
                for ln in f:
                    if ln.strip():
                        try:
                            d = json.loads(ln)
                            # Skip failed 429 error records or length-truncated blank m52 records on resume so they get cleanly retried!
                            if is_glm and (d.get("r1", {}).get("error", "").startswith("HTTP 429") or d.get("m52", {}).get("error", "").startswith("HTTP 429")):
                                continue
                            if d.get("m52", {}).get("finish_reason") == "length" and d.get("m52", {}).get("status") == "error":
                                continue
                            done_map[int(d["idx"])] = d
                        except Exception:
                            pass

        pending = [it for it in items if it["idx"] not in done_map]
        print(f"[{track_name} M5.2] START {bench_name}: already={len(done_map)}, pending={len(pending)}/{len(items)}", flush=True)
        if not pending:
            continue

        lock = threading.Lock()
        q_iter = iter(pending)
        t_bench = time.perf_counter()
        sess_done = 0

        def worker():
            nonlocal sess_done
            while True:
                with lock:
                    try:
                        it = next(q_iter)
                    except StopIteration:
                        return
                # If GLM hits sustained 429 storm, pause cleanly until unlocked instead of burning errors
                if is_glm and pacer is not None and pacer.rate_limit_hits > 0 and pacer.rate_limit_hits % 12 == 0:
                    with lock:
                        wait_for_glm_unlock(glm_api_key, "https://integrate.api.nvidia.com/v1", "z-ai/glm-5.3-flash", check_every_s=300)
                        pacer.min_gap_s = max(pacer.min_gap_s, 4.5)

                rec = run_m52_one(it, kind, call_fn, is_glm, max_tokens, timeout_s)
                with lock:
                    # Do NOT permanently commit a pure 429 error item; keep progress clean
                    is_429_err = is_glm and ("HTTP 429" in str(rec["r1"].get("error", "")) or "HTTP 429" in str(rec["m52"].get("error", "")))
                    if is_429_err:
                        print(f"[{track_name} M5.2 | {bench_name}] idx={rec['idx']} hit sustained 429 -> waiting for cooldown & retrying once...", flush=True)
                        wait_for_glm_unlock(glm_api_key, "https://integrate.api.nvidia.com/v1", "z-ai/glm-5.3-flash", check_every_s=300)
                        rec = run_m52_one(it, kind, call_fn, is_glm, max_tokens, timeout_s)

                    done_map[int(rec["idx"])] = rec
                    sess_done += 1
                    with out_jsonl.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    recs = [done_map[k] for k in sorted(done_map.keys())]
                    if kind == "aa":
                        r1s = compute_scores([r["r1"]["status"] for r in recs])
                        m5s = compute_scores([r["m52"]["status"] for r in recs])
                        stat_str = f"R1={r1s['main_score_with_timeout_penalty']:+.2f} -> M5.2={m5s['main_score_with_timeout_penalty']:+.2f}"
                    else:
                        r1s = score_extra([r["r1"]["status"] for r in recs])
                        m5s = score_extra([r["m52"]["status"] for r in recs])
                        stat_str = f"R1={r1s['accuracy_pct']:5.1f}% -> M5.2={m5s['accuracy_pct']:5.1f}%"

                    el = time.perf_counter() - t_bench
                    rem = max(0, len(items) - len(recs))
                    eta_m = round((el / sess_done * rem) / 60.0, 1) if sess_done > 0 else 0.0
                    prog = {
                        "updated_at": datetime.now().isoformat(timespec="seconds"),
                        "track": track_name,
                        "benchmark": bench_name,
                        "done": len(recs),
                        "total": len(items),
                        "eta_min": eta_m,
                        "rate_limit_hits": pacer.rate_limit_hits if pacer else 0,
                        "r1": r1s,
                        "m52": m5s,
                        "gpu": query_gpu_snapshot() if not is_glm else {},
                    }
                    prog_json.write_text(json.dumps(prog, ensure_ascii=False, indent=2), encoding="utf-8")
                    if len(recs) % 10 == 0 or len(recs) == len(items):
                        print(f"[{track_name} M5.2 | {bench_name} {len(recs):3d}/{len(items)}] {stat_str} | ETA={eta_m}m", flush=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(worker) for _ in range(workers)]
            for f in futs:
                f.result()

        # Rewrite clean sorted jsonl and backup immediately to Google Drive
        recs = [done_map[k] for k in sorted(done_map.keys())]
        with out_jsonl.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        backup_file_to_drive(out_jsonl)
        backup_file_to_drive(prog_json)
        print(f"[{track_name} M5.2] FINISHED & BACKED UP {bench_name}: {len(recs)}/{len(items)}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", choices=["both", "bonsai", "glm"], default="both")
    ap.add_argument("--bonsai-workers", type=int, default=4)
    ap.add_argument("--glm-workers", type=int, default=3)
    ap.add_argument("--glm-rpm", type=int, default=16)
    ap.add_argument("--glm-min-gap", type=float, default=3.8)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--only-bench", default="")
    args = ap.parse_args()

    out_root = Path(r"C:\llm\bench-two-pass-aa300\results_m52_full")
    out_root.mkdir(parents=True, exist_ok=True)

    threads = []
    if args.track in ("both", "bonsai"):
        def call_b(sys_p, user_p, reasoning, temp, max_tok, to_s):
            return ask_with_conn_retry("http://127.0.0.1:8080/v1", "bonsai2.5-27b", sys_p, user_p, reasoning, temp, max_tok, to_s)
        threads.append(threading.Thread(
            target=run_full_track,
            args=("bonsai25", args.bonsai_workers, call_b, False, out_root, args.max_tokens, args.timeout, None, "", args.only_bench),
        ))

    if args.track in ("both", "glm"):
        api_key = load_nvidia_api_key()
        pacer = SafeRpmPacer(rpm=args.glm_rpm, min_gap_s=args.glm_min_gap)
        def call_g(sys_p, user_p, reasoning, temp, max_tok, to_s):
            return call_nim_chat(pacer, api_key, "https://integrate.api.nvidia.com/v1", "z-ai/glm-5.3-flash", sys_p, user_p, reasoning, temp, max_tok, to_s)
        threads.append(threading.Thread(
            target=run_full_track,
            args=("glm53", args.glm_workers, call_g, True, out_root, args.max_tokens, args.timeout, pacer, api_key, args.only_bench),
        ))

    print(f"[M5.2 FULL START] track={args.track} | max_tokens={args.max_tokens} | timeout={args.timeout}s", flush=True)
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"=== M5.2 FULL ({args.track}) ALL 5 BENCHMARKS COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
