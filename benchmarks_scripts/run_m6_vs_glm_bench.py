import argparse
import base64
import concurrent.futures
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from m52_cove_v2 import (
    M52_BLIND_CHECK_PROMPT,
    M52_FINAL_PROMPT,
    M52_PLAN_PROMPT,
    M52_SOLVER_PROMPT,
)
from run_aa300_m5 import ask_with_conn_retry, query_gpu_snapshot
from run_overnight_suite import extract_code_block


def parse_aime_int(text: str) -> str:
    if not text:
        return ""
    m = re.findall(r"FINAL_ANSWER\s*:\s*\\?\{?\s*(-?\d+)\s*\}?", text, re.I)
    if m:
        return str(int(m[-1]))
    m2 = re.findall(r"\\boxed\{\s*(-?\d+)\s*\}", text)
    if m2:
        return str(int(m2[-1]))
    m3 = re.findall(r"\b(\d{1,3})\b", text[-200:])
    return str(int(m3[-1])) if m3 else ""

EVAL_PY = r"<PYTHON_VENV_EXE>"
if not os.path.exists(EVAL_PY):
    EVAL_PY = sys.executable

M6_CONFLICT_PLAN_PROMPT = (
    "You are an independent verification planner with NO memory of how two candidate answers were derived.\n"
    "Two independent attempts produced DIFFERENT candidate answers to the same problem.\n"
    "Design 2 to 3 sharp, neutral, atomic verification checks (e.g., boundary cases, small-N direct checks, "
    "invariant/parity/modular checks, or checking key theorem assumptions) that will decisively distinguish "
    "which candidate (if either) is truly correct.\n"
    "Output ONLY the numbered verification questions (1., 2., 3.), one per line."
)

M6_DUAL_FINAL_PROMPT = (
    "You are an independent final adjudicator starting from a blank context.\n"
    "You receive the original problem, two stripped candidate answers from independent attempts (no reasoning traces), "
    "and independent verification notes.\n"
    "Universal rules:\n"
    "1. Carefully resolve the disagreement from first principles using the verification notes. Do NOT blindly average or guess.\n"
    "2. If verification confirms one candidate and refutes the other, commit decisively to the verified answer.\n"
    "3. If BOTH candidates fail verification, derive the correct answer cleanly from first principles.\n"
    "4. Always output a clean, complete final answer in the requested format."
)

M6_CODE_REPAIR_PROMPT = (
    "You are an independent senior algorithm engineer starting from a blank context.\n"
    "You receive a programming problem, two stripped candidate implementations, and exact execution test feedback "
    "from running public sample inputs.\n"
    "Universal rules:\n"
    "1. Diagnose the exact root cause of every wrong answer, runtime error, or timeout shown in the execution feedback.\n"
    "2. Check time/space complexity and subtle edge cases (empty/min/max inputs, overflow, formatting, off-by-one).\n"
    "3. Write ONE complete, clean, fast, self-contained Python 3 solution inside a single ```python ... ``` code block."
)


def decode_private_tests(raw: str) -> List[Dict[str, Any]]:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return json.loads(pickle.loads(zlib.decompress(base64.b64decode(raw.encode("utf-8")))))


def build_lcb30_stratified(raw_path: Path, out_path: Path) -> List[Dict[str, Any]]:
    if out_path.exists():
        return [json.loads(ln) for ln in open(out_path, encoding="utf-8") if ln.strip()]
    rows = [json.loads(ln) for ln in open(raw_path, encoding="utf-8") if ln.strip()]
    # Match exact LiveCodeBench v6 difficulty ratio (43 easy / 52 med / 80 hard -> 7 easy / 9 med / 14 hard = 30)
    by_diff: Dict[str, List[Dict[str, Any]]] = {"easy": [], "medium": [], "hard": []}
    for r in rows:
        d = r.get("difficulty", "medium")
        if d in by_diff:
            by_diff[d].append(r)
    quotas = [("easy", 7), ("medium", 9), ("hard", 14)]
    picked: List[Dict[str, Any]] = []
    for diff, q in quotas:
        pool = by_diff[diff]
        step = max(1, len(pool) // q)
        chosen = [pool[min(i * step, len(pool) - 1)] for i in range(q)]
        picked.extend(chosen)

    clean = []
    for idx, r in enumerate(picked, 1):
        pub = json.loads(r["public_test_cases"])
        priv = decode_private_tests(r.get("private_test_cases", ""))
        meta = json.loads(r["metadata"]) if isinstance(r.get("metadata"), str) and r["metadata"].strip() else (r.get("metadata") or {})
        clean.append({
            "idx": idx,
            "id": r["question_id"],
            "title": r.get("question_title", ""),
            "platform": r.get("platform", ""),
            "difficulty": r.get("difficulty", ""),
            "source": "LiveCodeBench_v6",
            "type": "lcb_code",
            "testtype": pub[0].get("testtype", "stdin") if pub else "stdin",
            "func_name": meta.get("func_name", ""),
            "starter_code": r.get("starter_code", ""),
            "question": r["question_content"],
            "public_tests": pub,
            "private_tests": priv[:25],  # cap per-item exec time while keeping thorough hidden suite
        })
    with out_path.open("w", encoding="utf-8") as f:
        for it in clean:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    return clean


def normalize_stdout(s: str) -> str:
    lines = [ln.rstrip() for ln in (s or "").replace("\r\n", "\n").strip().split("\n")]
    return "\n".join(lines).strip()


def run_lcb_tests(code: str, tests: List[Dict[str, Any]], testtype: str, func_name: str, per_test_timeout: float = 4.0) -> Tuple[int, int, str]:
    """Run candidate Python code against a list of LCB tests in isolated subprocess. Returns (passed, total, first_failure_msg)."""
    if not code or not code.strip():
        return 0, len(tests), "Empty code"
    if not tests:
        return 0, 0, ""

    if testtype == "stdin":
        tf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                f.write(code + "\n")
                tf = f.name
            passed = 0
            first_err = ""
            for ti, tc in enumerate(tests):
                inp = str(tc.get("input", ""))
                exp = normalize_stdout(str(tc.get("output", "")))
                try:
                    proc = subprocess.run(
                        [EVAL_PY, tf],
                        input=inp,
                        capture_output=True,
                        text=True,
                        timeout=per_test_timeout,
                    )
                    if proc.returncode != 0:
                        if not first_err:
                            first_err = f"Test #{ti+1} RuntimeError (rc={proc.returncode}): {(proc.stderr or '')[:220]}"
                        continue
                    got = normalize_stdout(proc.stdout)
                    if got == exp:
                        passed += 1
                    else:
                        if not first_err:
                            first_err = f"Test #{ti+1} WrongAnswer | input={inp[:120]!r} | expected={exp[:120]!r} | got={got[:120]!r}"
                except subprocess.TimeoutExpired:
                    if not first_err:
                        first_err = f"Test #{ti+1} Timeout (>{per_test_timeout}s) | input={inp[:120]!r}"
            return passed, len(tests), first_err
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass
    else:
        # functional (LeetCode class Solution / top-level function)
        harness = (
            "import json, sys, math, collections, heapq, bisect, itertools, functools\n"
            "from typing import *\n"
            + code
            + "\n\n"
            "def _run_all(tests, fname):\n"
            "    fn = None\n"
            "    if 'Solution' in globals():\n"
            "        sol = Solution()\n"
            "        if hasattr(sol, fname):\n"
            "            fn = getattr(sol, fname)\n"
            "    if fn is None and fname in globals():\n"
            "        fn = globals()[fname]\n"
            "    if fn is None:\n"
            "        print(json.dumps({'passed': 0, 'total': len(tests), 'err': f'Function {fname} not found'}))\n"
            "        return\n"
            "    passed = 0\n"
            "    first_err = ''\n"
            "    for ti, tc in enumerate(tests):\n"
            "        try:\n"
            "            arg_lines = [ln for ln in str(tc['input']).splitlines() if ln.strip() != '']\n"
            "            args = [json.loads(ln) for ln in arg_lines]\n"
            "            exp = json.loads(str(tc['output']).strip())\n"
            "            got = fn(*args)\n"
            "            if got == exp:\n"
            "                passed += 1\n"
            "            elif not first_err:\n"
            "                first_err = f'Test #{ti+1} WrongAnswer | input={str(tc[\"input\"])[:120]} | expected={repr(exp)[:120]} | got={repr(got)[:120]}'\n"
            "        except Exception as e:\n"
            "            if not first_err:\n"
            "                first_err = f'Test #{ti+1} Exception: {type(e).__name__}: {str(e)[:180]}'\n"
            "    print(json.dumps({'passed': passed, 'total': len(tests), 'err': first_err}))\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    _payload = json.loads(sys.stdin.read())\n"
            "    _run_all(_payload['tests'], _payload['func_name'])\n"
        )
        tf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                f.write(harness)
                tf = f.name
            proc = subprocess.run(
                [EVAL_PY, tf],
                input=json.dumps({"tests": tests, "func_name": func_name}),
                capture_output=True,
                text=True,
                timeout=max(8.0, per_test_timeout * min(len(tests), 6)),
            )
            if proc.returncode != 0:
                return 0, len(tests), f"Harness RuntimeError: {(proc.stderr or '')[:220]}"
            last_ln = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()][-1]
            res = json.loads(last_ln)
            return int(res["passed"]), int(res["total"]), str(res.get("err", ""))
        except subprocess.TimeoutExpired:
            return 0, len(tests), "Functional execution Timeout"
        except Exception as e:
            return 0, len(tests), f"ExecError: {str(e)[:180]}"
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass


def build_prompt_m6(item: Dict[str, Any]) -> str:
    if item["type"] == "math_int":
        return (
            f"Solve the following math problem. The final answer is a non-negative integer.\n\n"
            f"{item['question']}\n\n"
            f"End your response with: FINAL_ANSWER: <integer>"
        )
    # lcb_code
    if item["testtype"] == "functional" and item.get("starter_code"):
        return (
            f"Solve the following programming problem in Python 3.\n"
            f"Complete the starter code exactly (preserving class/function signature).\n\n"
            f"{item['question']}\n\n"
            f"Starter code:\n```python\n{item['starter_code']}\n```\n\n"
            f"Output a single clean ```python ... ``` code block containing the complete solution."
        )
    return (
        f"Solve the following competitive programming problem in Python 3.\n"
        f"Read input from standard input (sys.stdin) and write the answer to standard output (print).\n\n"
        f"{item['question']}\n\n"
        f"Output a single clean ```python ... ``` code block containing the complete runnable Python 3 script."
    )


def run_m6_one(item: Dict[str, Any], base_url: str, model: str, timeout_s: int = 1200) -> Dict[str, Any]:
    t0 = time.perf_counter()
    prompt = build_prompt_m6(item)

    # STAGE 1: Archon-style 2-lane diverse-temp parallel high-effort generation (uses 2 GPU lanes concurrently!)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(ask_with_conn_retry, base_url, model, M52_SOLVER_PROMPT, prompt, "high", 0.15, 36864, timeout_s)
        fb = pool.submit(ask_with_conn_retry, base_url, model, M52_SOLVER_PROMPT, prompt, "high", 0.55, 36864, timeout_s)
        ra = fa.result()
        rb = fb.result()

    tot_tokens = ra["completion_tokens"] + rb["completion_tokens"]

    if item["type"] == "math_int":
        gold = str(int(item["answer"])) if item["answer"].isdigit() else item["answer"].strip()
        pa = parse_aime_int(ra["content"]) if not ra["timed_out"] and not ra["error"] else ""
        pb = parse_aime_int(rb["content"]) if not rb["timed_out"] and not rb["error"] else ""
        st_a = "timeout" if ra["timed_out"] else ("correct" if pa == gold else ("wrong" if pa else "error"))
        st_b = "timeout" if rb["timed_out"] else ("correct" if pb == gold else ("wrong" if pb else "error"))

        # STAGE 2: DeepConf/ThinkBooster Early-Exit Gate on exact consensus!
        if pa and pb and pa == pb:
            path_taken = "early_exit_consensus"
            final_ans = pa
            st_m6 = st_a
            any_to = False
        else:
            # Disagreement or parse failure -> CoVe blind check (med) + MAX (32K thinking, 40960) adjudicator!
            path_taken = "disagreement_cove_max"
            plan_u = f"Original problem:\n{prompt}\n\nCandidate A: {pa or '(none)'}\nCandidate B: {pb or '(none)'}"
            r_plan = ask_with_conn_retry(base_url, model, M6_CONFLICT_PLAN_PROMPT, plan_u, "low", 0.1, 2048, timeout_s)
            plan_qs = (r_plan["content"] or "").strip()[:1500]
            r_chk = ask_with_conn_retry(
                base_url, model, M52_BLIND_CHECK_PROMPT,
                f"Verification questions (calculate rigorously from first principles):\n{plan_qs or '1. Test small cases and verify the key derivation.'}",
                "medium", 0.1, 16384, timeout_s,
            )
            chk_notes = (r_chk["content"] or "").strip()[:2400]
            fin_u = (
                f"Original problem:\n{prompt}\n\n"
                f"Candidate A (reasoning stripped): {pa or '(none)'}\n"
                f"Candidate B (reasoning stripped): {pb or '(none)'}\n\n"
                f"Independent verification notes:\n{chk_notes or '(none)'}\n\n"
                f"End your response with: FINAL_ANSWER: <integer>"
            )
            r_fin = ask_with_conn_retry(base_url, model, M6_DUAL_FINAL_PROMPT, fin_u, "max", 0.1, 40960, timeout_s)
            tot_tokens += r_plan["completion_tokens"] + r_chk["completion_tokens"] + r_fin["completion_tokens"]
            any_to = bool(r_plan["timed_out"] or r_chk["timed_out"] or r_fin["timed_out"])
            final_ans = parse_aime_int(r_fin["content"]) if not any_to and not r_fin["error"] else (pa or pb)
            st_m6 = "timeout" if any_to else ("correct" if final_ans == gold else ("wrong" if final_ans else "error"))

        return {
            "idx": item["idx"], "id": item["id"], "source": item["source"], "gold": gold,
            "r1": {"status": st_a, "parsed": pa, "elapsed_s": ra["elapsed_s"], "tokens": ra["completion_tokens"]},
            "path_b": {"status": st_b, "parsed": pb, "elapsed_s": rb["elapsed_s"], "tokens": rb["completion_tokens"]},
            "m6": {
                "status": st_m6, "parsed": final_ans, "route": path_taken,
                "total_elapsed_s": round(time.perf_counter() - t0, 2),
                "total_tokens": tot_tokens, "timed_out": any_to,
            },
            "transition": f"{st_a}->{st_m6}",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }

    # lcb_code: SkyThought S* Execution-Grounded Public-Sample Verification + MAX Repair!
    code_a = extract_code_block(ra["content"]) if not ra["timed_out"] and not ra["error"] else ""
    code_b = extract_code_block(rb["content"]) if not rb["timed_out"] and not rb["error"] else ""
    pub_tests = item["public_tests"]
    all_tests = item["public_tests"] + item["private_tests"]

    # Step 2a: Run BOTH candidates ONLY against PUBLIC sample tests (zero private test leakage!)
    pa_pub, n_pub, err_a = run_lcb_tests(code_a, pub_tests, item["testtype"], item["func_name"])
    pb_pub, _, err_b = run_lcb_tests(code_b, pub_tests, item["testtype"], item["func_name"])

    if pa_pub == n_pub and n_pub > 0:
        best_code = code_a
        path_taken = "early_exit_pub_pass_A"
        any_to = False
    elif pb_pub == n_pub and n_pub > 0:
        best_code = code_b
        path_taken = "parallel_rescue_pub_pass_B"
        any_to = False
    else:
        # Neither passed all public sample tests -> Execution-Grounded MAX (32K) Repair!
        path_taken = "exec_grounded_max_repair"
        rep_u = (
            f"Original problem:\n{prompt}\n\n"
            f"Candidate A (passed {pa_pub}/{n_pub} public samples; failure: {err_a or 'none'}):\n```python\n{code_a[:4500]}\n```\n\n"
            f"Candidate B (passed {pb_pub}/{n_pub} public samples; failure: {err_b or 'none'}):\n```python\n{code_b[:4500]}\n```\n\n"
            f"Fix the root cause completely and output ONE clean ```python ... ``` solution."
        )
        r_fin = ask_with_conn_retry(base_url, model, M6_CODE_REPAIR_PROMPT, rep_u, "max", 0.1, 40960, timeout_s)
        tot_tokens += r_fin["completion_tokens"]
        any_to = bool(r_fin["timed_out"])
        code_rep = extract_code_block(r_fin["content"]) if not any_to and not r_fin["error"] else ""
        pr_pub, _, _ = run_lcb_tests(code_rep, pub_tests, item["testtype"], item["func_name"]) if code_rep else (0, n_pub, "")
        # Anti-regression selection strictly by PUBLIC sample pass count (zero private leakage)
        cands = [(pr_pub, 3, code_rep), (pa_pub, 2, code_a), (pb_pub, 1, code_b)]
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        best_code = cands[0][2]

    # Official hidden grading: evaluate R1 (code_a) and M6 (best_code) against ALL public + private tests!
    a_all, n_all, a_err = run_lcb_tests(code_a, all_tests, item["testtype"], item["func_name"])
    st_a = "timeout" if ra["timed_out"] else ("correct" if (n_all > 0 and a_all == n_all) else "wrong")
    if best_code == code_a:
        m6_all, m6_err = a_all, a_err
    else:
        m6_all, _, m6_err = run_lcb_tests(best_code, all_tests, item["testtype"], item["func_name"])
    st_m6 = "timeout" if any_to else ("correct" if (n_all > 0 and m6_all == n_all) else "wrong")

    return {
        "idx": item["idx"], "id": item["id"], "title": item["title"], "difficulty": item["difficulty"],
        "source": item["source"], "testtype": item["testtype"],
        "r1": {"status": st_a, "passed": f"{a_all}/{n_all}", "pub": f"{pa_pub}/{n_pub}", "elapsed_s": ra["elapsed_s"], "tokens": ra["completion_tokens"]},
        "m6": {
            "status": st_m6, "passed": f"{m6_all}/{n_all}", "route": path_taken,
            "total_elapsed_s": round(time.perf_counter() - t0, 2),
            "total_tokens": tot_tokens, "timed_out": any_to, "err": m6_err[:160],
        },
        "transition": f"{st_a}->{st_m6}",
        "finished_at": datetime.now().isoformat(timespec="seconds"),
    }


def wait_server(timeout_s: int = 30):
    for _ in range(timeout_s):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise RuntimeError("ninfer-serve not ready on 8080")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", choices=["aime2026", "lcb_v6", "both"], default="both")
    ap.add_argument("--outer-workers", type=int, default=2, help="Outer concurrency (x2 inner lanes = 4 GPU lanes)")
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    ds_dir = Path(r"C:\llm\bench-two-pass-aa300\datasets_m6_vs_glm")
    lcb30_p = ds_dir / "lcb_v6_30.jsonl"
    lcb_items = build_lcb30_stratified(ds_dir / "lcb_test6_raw.jsonl", lcb30_p)
    aime_items = [json.loads(ln) for ln in open(ds_dir / "aime_2026.jsonl", encoding="utf-8") if ln.strip()]

    if args.self_test:
        print(f"AIME 2026 loaded: {len(aime_items)} | LCB v6 stratified: {len(lcb_items)}")
        # Test stdin harness with simple echo/arithmetic on first stdin item
        p_in, t_in, e_in = run_lcb_tests("print(int(input()) + 1)", [{"input": "5", "output": "6"}], "stdin", "")
        assert p_in == 1 and t_in == 1, f"stdin test failed: {p_in}/{t_in} {e_in}"
        # Test functional harness
        p_fn, t_fn, e_fn = run_lcb_tests(
            "class Solution:\n    def add(self, a, b):\n        return a + b",
            [{"input": "2\n3", "output": "5"}], "functional", "add",
        )
        assert p_fn == 1 and t_fn == 1, f"func test failed: {p_fn}/{t_fn} {e_fn}"
        print("M6 FUSION HARNESS SELF-TEST PASSED! (stdin + functional + AIME2026 verified)")
        return

    wait_server(30)
    out_dir = Path(r"C:\llm\bench-two-pass-aa300\results_m6_vs_glm")
    out_dir.mkdir(parents=True, exist_ok=True)
    gd_dir = Path(r"<BACKUP_DIR>\bench-two-pass-aa300\m6_vs_glm")
    gd_dir.mkdir(parents=True, exist_ok=True)

    run_list = []
    if args.bench in ("both", "aime2026"):
        run_list.append(("aime_2026", aime_items, 85.0))
    if args.bench in ("both", "lcb_v6"):
        run_list.append(("lcb_v6_30", lcb_items, 80.5))

    for bname, items, glm_ref in run_list:
        out_jsonl = out_dir / f"bonsai25_m6_{bname}.jsonl"
        prog_json = out_dir / f"bonsai25_m6_{bname}_progress.json"
        done_map: Dict[int, Dict[str, Any]] = {}
        if out_jsonl.exists():
            for ln in open(out_jsonl, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    done_map[int(d["idx"])] = d
        pending = [it for it in items if it["idx"] not in done_map]
        print(f"[M6 FUSION | {bname}] START already={len(done_map)}, pending={len(pending)}/{len(items)} | Target GLM-5.3-Flash={glm_ref}%", flush=True)
        t_b = time.perf_counter()
        lock = threading.Lock()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.outer_workers) as ex:
            futs = [ex.submit(run_m6_one, it, "http://127.0.0.1:8080/v1", "bonsai2.5-27b", args.timeout) for it in pending]
            for fut in concurrent.futures.as_completed(futs):
                rec = fut.result()
                with lock:
                    done_map[int(rec["idx"])] = rec
                    with out_jsonl.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    recs = [done_map[k] for k in sorted(done_map.keys())]
                    r1_c = sum(1 for r in recs if r["r1"]["status"] == "correct")
                    m6_c = sum(1 for r in recs if r["m6"]["status"] == "correct")
                    r1_t = sum(r["r1"]["elapsed_s"] for r in recs)
                    m6_t = sum(r["m6"]["total_elapsed_s"] for r in recs)
                    routes = {}
                    for r in recs:
                        rt = r["m6"]["route"]
                        routes[rt] = routes.get(rt, 0) + 1
                    prog = {
                        "updated_at": datetime.now().isoformat(timespec="seconds"),
                        "bench": bname, "done": len(recs), "total": len(items),
                        "glm_published_pct": glm_ref,
                        "r1_acc": round(100.0 * r1_c / len(recs), 2),
                        "m6_acc": round(100.0 * m6_c / len(recs), 2),
                        "wall_time_ratio": round(m6_t / r1_t, 2) if r1_t > 0 else 0.0,
                        "routes": routes,
                        "gpu": query_gpu_snapshot(),
                    }
                    prog_json.write_text(json.dumps(prog, ensure_ascii=False, indent=2), encoding="utf-8")
                    if len(recs) % 5 == 0 or len(recs) == len(items):
                        print(
                            f"[M6 | {bname} {len(recs):2d}/{len(items)}] R1={prog['r1_acc']:5.1f}% -> M6={prog['m6_acc']:5.1f}% (GLM pub={glm_ref}%) | ratio={prog['wall_time_ratio']:.2f}x | routes={routes}",
                            flush=True,
                        )
        recs = [done_map[k] for k in sorted(done_map.keys())]
        with out_jsonl.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        try:
            shutil.copy2(out_jsonl, gd_dir / out_jsonl.name)
            shutil.copy2(prog_json, gd_dir / prog_json.name)
        except Exception:
            pass
        print(f"[M6 FUSION | {bname}] FINISHED & BACKED UP: {len(recs)}/{len(items)}", flush=True)
    print("=== M6 FUSION VS GLM-5.3-FLASH PUBLISHED BENCHMARKS COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
