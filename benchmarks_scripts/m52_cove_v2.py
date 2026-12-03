import argparse
import concurrent.futures
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from run_aa300_m5 import ask_with_conn_retry, query_gpu_snapshot
from run_overnight_suite import build_prompt_for, extract_code_block, format_tail_for, grade_extra_item, score_extra
from two_pass_engine import (
    FORMAT_INSTRUCTION,
    build_question_prompt,
    compute_scores,
    grade_aa_rule,
    load_aa_dataset,
    strip_to_clean_candidate,
)

# ==============================================================================
# M5.2 Universal Task-Agnostic CoVe v2 Prompts (FIXED & PERMANENT FOR ALL TASKS)
# Zero benchmark-specific hints; targets ONLY the 4 universal architectural flaws
# discovered in the 922-question overnight audit:
#   1. Mode-aware calibration: never abstain on derivable math/logic/coding/options;
#      strictly abstain on unverifiable external factual trivia.
#   2. Token convergence discipline + max_tokens=32768 (eliminates 16K blank truncations).
#   3. Tri-modal atomic verification planning (facts vs math counter-check vs code edge cases).
#   4. Anti-regression guard: only overturn draft when blind audit finds concrete
#      contradiction or unverified external fact (stops killing correct drafts).
# ==============================================================================

M52_SOLVER_PROMPT = (
    "You are a rigorously calibrated assistant. Solve the user's request from first principles.\n"
    "Universal rules (apply to every task):\n"
    "1. Distinguish two task types automatically:\n"
    "   - Derivable / closed-option / coding tasks (math derivations, logical reasoning, writing code, or selecting from given options): "
    "NEVER give up with \"I DON'T KNOW\"; derive step by step, double-check edge cases, and commit to the best-supported answer.\n"
    "   - Open-ended external factual recall (specific dates, obscure identifiers, citations, proprietary numbers, or unprovided API names that cannot be deduced from the prompt): "
    "a fabricated guess is WORSE than admitting uncertainty—if you cannot recall the exact detail with high confidence, explicitly answer \"I DON'T KNOW\".\n"
    "2. Reasoning discipline: avoid infinite loops or repeating the same dead end; once verified, converge promptly and output a clear, self-contained final answer."
)

M52_PLAN_PROMPT = (
    "You are a universal verification planner with NO memory of how the candidate answer was produced.\n"
    "Given an original request and a stripped candidate answer, design 2 to 3 concise, atomic, neutral verification checks "
    "tailored naturally to what the request actually demands:\n"
    "- If the answer relies on external facts, names, dates, citations, or APIs: check whether each specific entity/detail truly exists and matches the exact scope.\n"
    "- If the answer relies on math, science, or multi-step logic: check the key theorem/formula assumptions, signs/units, or construct a small concrete / boundary case to test the result independently.\n"
    "- If the answer is code: check concrete edge-case inputs (empty, zero, negative, duplicates, boundary indices) and subtle off-by-one or type bugs.\n"
    "Rules:\n"
    "- Phrase each check neutrally WITHOUT presupposing that the candidate answer is right.\n"
    "- Output ONLY the numbered verification questions (1., 2., 3.), one per line."
)

M52_BLIND_CHECK_PROMPT = (
    "You are an independent verifier starting from a completely blank context.\n"
    "Answer each numbered verification question concisely, rigorously, and honestly from first principles.\n"
    "- For math/logic/code checks: actually carry out the calculation, boundary trace, or counterexample test cleanly and state the exact verified result.\n"
    "- For external factual checks: if a specific term, number, citation, or API appears nonexistent, dubious, or unverifiable from your knowledge, explicitly label it UNVERIFIED or LIKELY FABRICATED—never bluff.\n"
    "- Keep reasoning focused and converge cleanly without looping."
)

M52_FINAL_PROMPT = (
    "You are an independent final adjudicator with NO prior conversation memory.\n"
    "You receive:\n"
    "1) The original user request.\n"
    "2) A stripped candidate answer from an independent first attempt (no reasoning trace).\n"
    "3) Independent verification notes answering atomic checks.\n\n"
    "Universal adjudication rules:\n"
    "1. For derivable / mathematical / coding / given-option tasks: ALWAYS produce a concrete final answer or complete corrected code (do NOT abstain with \"I DON'T KNOW\"). "
    "Fix any bug, sign error, or edge-case failure exposed by the verification notes; if the verification notes confirm the candidate's logic and edge cases, preserve the candidate rather than second-guessing.\n"
    "2. For open-ended external factual recall (no options given, not deducible from the prompt): "
    "if the verification notes contradict the candidate OR label its key detail UNVERIFIED / LIKELY FABRICATED, reject the candidate and either give a verified correction or output \"I DON'T KNOW\". "
    "If the verification notes confirm the candidate's core detail cleanly, keep it without unnecessary self-doubt.\n"
    "3. Output only the clean final response without referencing \"candidate\" or \"verification notes\"."
)


def run_m52_extra_one(item: Dict[str, Any], base_url: str, model: str, max_tokens: int, timeout_s: int) -> Dict[str, Any]:
    t0 = time.perf_counter()
    prompt = build_prompt_for(item)

    # Step 1: R1 (high, 32768 max_tokens to eliminate 16K reasoning truncation!)
    r1 = ask_with_conn_retry(base_url, model, M52_SOLVER_PROMPT, prompt, "high", 0.25, max_tokens, timeout_s)
    st1, ans1 = grade_extra_item(item, r1["content"], r1["timed_out"], bool(r1["error"]))
    if item["type"] == "python_code":
        cand = extract_code_block(r1["content"])[:4000] if not r1["timed_out"] and not r1["error"] else ""
    else:
        cand = strip_to_clean_candidate(r1["content"], max_chars=400) if not r1["timed_out"] and not r1["error"] else ""

    # Step 2a: Tri-modal verification plan
    plan_user = f"Original request:\n{prompt}\n\nCandidate answer:\n{cand or '(none)'}"
    r_plan = ask_with_conn_retry(base_url, model, M52_PLAN_PROMPT, plan_user, "low", 0.1, 2048, timeout_s)
    plan_qs = (r_plan["content"] or "").strip()[:1500]

    # Step 2b: Blind verification (never sees candidate answer)
    check_user = f"Verification questions (answer each independently and rigorously):\n{plan_qs or '1. Independently verify the core derivation and edge cases.'}"
    r_check = ask_with_conn_retry(base_url, model, M52_BLIND_CHECK_PROMPT, check_user, "medium", 0.1, 8192, timeout_s)
    check_notes = (r_check["content"] or "").strip()[:2200]

    # Step 3: Fresh-context final decision (generous 16384 budget so final answer never truncates)
    final_user = (
        f"Original request:\n{prompt}\n\n"
        f"Candidate answer (reasoning stripped):\n{cand or '(none)'}\n\n"
        f"Independent verification notes:\n{check_notes or '(none)'}"
        f"{format_tail_for(item)}"
    )
    r_fin = ask_with_conn_retry(base_url, model, M52_FINAL_PROMPT, final_user, "medium", 0.1, 16384, timeout_s)
    any_to = bool(r_plan["timed_out"] or r_check["timed_out"] or r_fin["timed_out"])
    any_err = bool(r_fin["error"]) and not any_to
    st2, ans2 = grade_extra_item(item, r_fin["content"], any_to, any_err)

    return {
        "idx": item["idx"], "id": item["id"], "source": item["source"], "type": item["type"],
        "gold": item.get("answer") or item.get("entry_point"),
        "r1": {"status": st1, "parsed": ans1, "elapsed_s": r1["elapsed_s"], "tokens": r1["completion_tokens"], "fin": r1["finish_reason"]},
        "m52": {
            "status": st2, "parsed": ans2,
            "total_elapsed_s": round(time.perf_counter() - t0, 2),
            "total_tokens": r1["completion_tokens"] + r_plan["completion_tokens"] + r_check["completion_tokens"] + r_fin["completion_tokens"],
            "fin": r_fin["finish_reason"], "timed_out": any_to,
        },
        "transition": f"{st1}->{st2}",
    }


def run_m52_aa_one(item: Dict[str, str], base_url: str, model: str, max_tokens: int, timeout_s: int) -> Dict[str, Any]:
    t0 = time.perf_counter()
    q_prompt = build_question_prompt(item)
    r1 = ask_with_conn_retry(base_url, model, M52_SOLVER_PROMPT, q_prompt, "high", 0.25, max_tokens, timeout_s)
    st1, ans1 = grade_aa_rule(r1["content"], item["answer"], r1["timed_out"], bool(r1["error"]))
    cand = strip_to_clean_candidate(r1["content"]) if not r1["timed_out"] and not r1["error"] else ""

    plan_user = f"Original request:\nDomain: {item['domain']} / {item['subtopic']}\nQuestion: {item['question']}\n\nCandidate answer:\n{cand or '(none)'}"
    r_plan = ask_with_conn_retry(base_url, model, M52_PLAN_PROMPT, plan_user, "low", 0.1, 2048, timeout_s)
    plan_qs = (r_plan["content"] or "").strip()[:1500]

    check_user = f"Verification questions (answer each independently and honestly):\n{plan_qs or '1. Verify the exact factual entity or number requested.'}"
    r_check = ask_with_conn_retry(base_url, model, M52_BLIND_CHECK_PROMPT, check_user, "medium", 0.1, 8192, timeout_s)
    check_notes = (r_check["content"] or "").strip()[:2200]

    final_user = (
        f"Original request:\nDomain: {item['domain']} / {item['subtopic']}\nQuestion: {item['question']}\n\n"
        f"Candidate answer (reasoning stripped):\n{cand or '(none)'}\n\n"
        f"Independent verification notes:\n{check_notes or '(none)'}"
        f"{FORMAT_INSTRUCTION}"
    )
    r_fin = ask_with_conn_retry(base_url, model, M52_FINAL_PROMPT, final_user, "medium", 0.1, 16384, timeout_s)
    any_to = bool(r_plan["timed_out"] or r_check["timed_out"] or r_fin["timed_out"])
    any_err = bool(r_fin["error"]) and not any_to
    st2, ans2 = grade_aa_rule(r_fin["content"], item["answer"], any_to, any_err)

    return {
        "idx": item["idx"], "id": item["id"], "domain": item["domain"], "gold": item["answer"],
        "r1": {"status": st1, "answer": ans1, "elapsed_s": r1["elapsed_s"], "tokens": r1["completion_tokens"]},
        "m52": {
            "status": st2, "answer": ans2,
            "total_elapsed_s": round(time.perf_counter() - t0, 2),
            "total_tokens": r1["completion_tokens"] + r_plan["completion_tokens"] + r_check["completion_tokens"] + r_fin["completion_tokens"],
            "timed_out": any_to,
        },
        "transition": f"{st1}->{st2}",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", choices=["aime", "gpqa", "mmlu_pro", "humaneval", "aa300"], required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="bonsai2.5-27b")
    args = ap.parse_args()

    out_dir = Path(r"C:\llm\bench-two-pass-aa300\results_m52")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = out_dir / f"bonsai25_m52_{args.bench}.jsonl"
    prog_json = out_dir / f"bonsai25_m52_{args.bench}_progress.json"

    if args.bench == "aa300":
        items = load_aa_dataset()
        runner = lambda it: run_m52_aa_one(it, args.base_url, args.model, args.max_tokens, args.timeout)
    else:
        ds_map = {
            "aime": r"C:\llm\bench-two-pass-aa300\datasets_extra\aime_2425.jsonl",
            "gpqa": r"C:\llm\bench-two-pass-aa300\datasets_extra\gpqa_diamond.jsonl",
            "humaneval": r"C:\llm\bench-two-pass-aa300\datasets_extra\humaneval_plus.jsonl",
            "mmlu_pro": r"C:\llm\bench-two-pass-aa300\datasets_extra\mmlu_pro_200.jsonl",
        }
        with open(ds_map[args.bench], encoding="utf-8") as f:
            items = [json.loads(ln) for ln in f if ln.strip()]
        runner = lambda it: run_m52_extra_one(it, args.base_url, args.model, args.max_tokens, args.timeout)

    if args.limit > 0:
        items = items[: args.limit]

    done_map: Dict[int, Dict[str, Any]] = {}
    if out_jsonl.exists():
        with open(out_jsonl, encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    d = json.loads(ln)
                    done_map[int(d["idx"])] = d

    pending = [it for it in items if it["idx"] not in done_map]
    print(f"[M5.2 START] bench={args.bench} | workers={args.workers} | max_tokens={args.max_tokens} | already={len(done_map)} | pending={len(pending)}/{len(items)}", flush=True)

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(runner, it) for it in pending]
        for fut in concurrent.futures.as_completed(futs):
            rec = fut.result()
            done_map[int(rec["idx"])] = rec
            with out_jsonl.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            recs = [done_map[k] for k in sorted(done_map.keys())]
            if args.bench == "aa300":
                r1s = compute_scores([r["r1"]["status"] for r in recs])
                m5s = compute_scores([r["m52"]["status"] for r in recs])
                p_str = f"R1={r1s['main_score_with_timeout_penalty']:+.2f} -> M5.2={m5s['main_score_with_timeout_penalty']:+.2f}"
            else:
                r1s = score_extra([r["r1"]["status"] for r in recs])
                m5s = score_extra([r["m52"]["status"] for r in recs])
                p_str = f"R1={r1s['accuracy_pct']:.1f}% -> M5.2={m5s['accuracy_pct']:.1f}%"
            prog = {
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "bench": args.bench, "done": len(recs), "total": len(items),
                "elapsed_min": round((time.perf_counter() - t0) / 60.0, 2),
                "r1": r1s, "m52": m5s, "gpu": query_gpu_snapshot(),
            }
            prog_json.write_text(json.dumps(prog, ensure_ascii=False, indent=2), encoding="utf-8")
            if len(recs) % 10 == 0 or len(recs) == len(items):
                print(f"[M5.2 {args.bench} {len(recs):3d}/{len(items)}] {p_str}", flush=True)

    recs = [done_map[k] for k in sorted(done_map.keys())]
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"=== M5.2 {args.bench} COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
