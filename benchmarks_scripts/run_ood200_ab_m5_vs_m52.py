import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from grade_aa300_report import semantic_equiv_heuristic
from m52_cove_v2 import (
    M52_BLIND_CHECK_PROMPT,
    M52_FINAL_PROMPT,
    M52_PLAN_PROMPT,
    M52_SOLVER_PROMPT,
)
from run_4arch_shootout import CALIBRATED_SOLVER_PROMPT
from run_aa300_m5 import ask_with_conn_retry, query_gpu_snapshot
from run_m5_cove import COVE_BLIND_CHECK_PROMPT, COVE_FINAL_PROMPT, COVE_PLAN_PROMPT
from run_overnight_suite import extract_code_block
from two_pass_engine import (
    FORMAT_INSTRUCTION,
    compute_scores,
    grade_aa_rule,
    strip_to_clean_candidate,
)

# ==============================================================================
# Clean 200-Question Held-Out OOD Blind A/B Benchmark:
#   Original M5 (CoVe v1)  vs  Refined M5.2 (CoVe v2)
# Exact same 200 unseen questions (SimpleQA 50 + SuperGPQA 50 + MBPP+ 50 + IFEval 50),
# Exact same max_tokens=32768 & timeout=1200s so we test PURE prompt/architecture generalization!
# ==============================================================================


def check_ifeval_constraint(text: str, cid: str, kw: Dict[str, Any]) -> bool:
    t = text.strip()
    tl = t.lower()
    words = re.findall(r"\b\w+(?:'\w+)?\b", t)
    sents = [s.strip() for s in re.split(r"[.!?]+(?:\s+|$)", t) if s.strip()]
    paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    rel = (kw.get("relation") or "").lower()

    def cmp_rel(val: int, target: int) -> bool:
        if "less" in rel:
            return val < target
        if "at least" in rel:
            return val >= target
        return val == target

    if cid == "startend:quotation":
        return len(t) >= 2 and t[0] == '"' and t[-1] == '"'
    if cid == "startend:end_checker":
        ep = str(kw.get("end_phrase") or "").strip().lower()
        return tl.endswith(ep) if ep else True
    if cid == "punctuation:no_comma":
        return "," not in t
    if cid == "keywords:forbidden_words":
        for w in kw.get("forbidden_words") or []:
            if re.search(r"\b" + re.escape(str(w).lower()) + r"\b", tl):
                return False
        return True
    if cid == "keywords:existence":
        for w in kw.get("keywords") or []:
            if str(w).lower() not in tl:
                return False
        return True
    if cid == "keywords:frequency":
        w = str(kw.get("keyword") or "").lower()
        cnt = len(re.findall(r"\b" + re.escape(w) + r"\b", tl)) if w else 0
        return cmp_rel(cnt, int(kw.get("frequency") or 1))
    if cid == "keywords:letter_frequency":
        lt = str(kw.get("letter") or "").lower()
        cnt = tl.count(lt) if lt else 0
        return cmp_rel(cnt, int(kw.get("let_frequency") or 1))
    if cid == "length_constraints:number_words":
        return cmp_rel(len(words), int(kw.get("num_words") or 0))
    if cid == "length_constraints:number_sentences":
        return cmp_rel(len(sents), int(kw.get("num_sentences") or 0))
    if cid == "length_constraints:number_paragraphs":
        return len(paras) == int(kw.get("num_paragraphs") or 1)
    if cid == "length_constraints:nth_paragraph_first_word":
        nth = int(kw.get("nth_paragraph") or 1)
        fw = str(kw.get("first_word") or "").lower()
        if len(paras) < nth:
            return False
        p_words = re.findall(r"\b\w+\b", paras[nth - 1].lower())
        return bool(p_words and p_words[0] == fw)
    if cid == "change_case:english_lowercase":
        return t == t.lower() and any(c.isalpha() for c in t)
    if cid == "change_case:english_capital":
        return t == t.upper() and any(c.isalpha() for c in t)
    if cid == "change_case:capital_word_frequency":
        caps = [w for w in words if len(w) >= 2 and w.isupper() and w.isalpha()]
        return cmp_rel(len(caps), int(kw.get("capital_frequency") or 1))
    if cid == "detectable_format:json_format":
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
        try:
            json.loads(s)
            return True
        except Exception:
            return False
    if cid == "detectable_format:number_bullet_lists":
        bullets = re.findall(r"(?m)^\s*[\*\-]\s+\S+", t)
        return len(bullets) == int(kw.get("num_bullets") or 1)
    if cid == "detectable_format:number_highlighted_sections":
        hl = re.findall(r"\*[^*\n]+\*", t)
        return len(hl) >= int(kw.get("num_highlights") or 1)
    if cid == "detectable_format:title":
        return bool(re.search(r"<<[^<>\n]+>>", t))
    if cid == "detectable_format:multiple_sections":
        spl = str(kw.get("section_spliter") or "SECTION").strip()
        cnt = len(re.findall(r"(?im)" + re.escape(spl) + r"\s*\d+", t))
        return cnt >= int(kw.get("num_sections") or 1)
    if cid == "detectable_format:constrained_response":
        return any(p in tl for p in ("my answer is yes", "my answer is no", "my answer is maybe"))
    if cid == "detectable_content:postscript":
        mk = str(kw.get("postscript_marker") or "P.S.").lower()
        return mk in tl
    if cid == "detectable_content:number_placeholders":
        ph = re.findall(r"\[[^\[\]\n]+\]", t)
        return len(ph) >= int(kw.get("num_placeholders") or 1)
    if cid == "combination:two_responses":
        return "******" in t and len([x for x in t.split("******") if x.strip()]) >= 2
    if cid == "combination:repeat_prompt":
        pr = str(kw.get("prompt_to_repeat") or "").strip().lower()
        return tl.startswith(pr) if pr else True
    if cid == "language:response_language":
        return len(t) > 0
    return True


def build_ood_prompt(item: Dict[str, Any]) -> Tuple[str, str]:
    t = item["type"]
    if t == "fact_qa":
        return f"Question: {item['question']}{FORMAT_INSTRUCTION}", FORMAT_INSTRUCTION
    if t == "mcq":
        tail = "\n\nEnd your response with a final line: FINAL ANSWER: <single capital option letter>"
        return f"Problem:\n{item['question']}{tail}", tail
    if t == "mbpp_code":
        ex = (item.get("test_list") or [""])[0]
        tail = "\n\nReturn the complete Python function inside a single ```python ... ``` code block."
        return f"{item['prompt']}\nExample assertion (use this exact function name and signature):\n{ex}{tail}", tail
    if t == "ifeval":
        return item["prompt"], ""
    return item.get("question", ""), FORMAT_INSTRUCTION


def grade_ood(item: Dict[str, Any], content: str, timed_out: bool, had_err: bool) -> Tuple[str, str]:
    if timed_out:
        return "timeout", ""
    if had_err or not (content or "").strip():
        return "error", ""
    t = item["type"]
    if t == "fact_qa":
        st, ans = grade_aa_rule(content, item["answer"], False, False)
        if st == "wrong" and semantic_equiv_heuristic(ans, item["answer"], content):
            st = "correct"
        return st, ans
    if t == "mcq":
        ans = strip_to_clean_candidate(content, max_chars=80)
        m = re.search(r"\b([A-J])\b", ans.upper())
        if not m:
            m = re.search(r"(?:option|answer|choice)\s*[:：]?\s*\(?([A-J])\)?", content[-250:], re.I)
        parsed = m.group(1).upper() if m else ""
        return ("correct" if parsed == item["answer"].upper() else "wrong"), parsed
    if t == "mbpp_code":
        code = extract_code_block(content)
        if not code:
            return "wrong", "no_code"
        imports = "\n".join(item.get("test_imports") or [])
        # Run official MBPP+ test suite (test_list + full evalplus test script)
        test_body = item.get("test") or ""
        test_list_code = "\n".join(item.get("test_list") or [])
        # Extract entry function name from test_list[0] for evalplus check(candidate) if present
        m_fn = re.search(r"assert\s+([A-Za-z_]\w*)\s*\(", test_list_code)
        fn_name = m_fn.group(1) if m_fn else ""
        extra_call = f"\ncheck({fn_name})\n" if ("def check(" in test_body and fn_name) else ""
        harness = f"{imports}\n{code}\n\n{test_list_code}\n\n{test_body}\n{extra_call}\nprint('MBPP_PASS_OK')\n"
        py_exe = r"<PYTHON_VENV_EXE>"
        if not os.path.exists(py_exe):
            py_exe = sys.executable
        tf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                f.write(harness)
                tf = f.name
            proc = subprocess.run([py_exe, tf], capture_output=True, text=True, timeout=15)
            ok = (proc.returncode == 0 and "MBPP_PASS_OK" in proc.stdout)
            return ("correct" if ok else "wrong"), (f"rc={proc.returncode}" + ("" if ok else f" {(proc.stderr or '')[:120]}"))
        except subprocess.TimeoutExpired:
            return "wrong", "unit_test_timeout"
        except Exception as e:
            return "wrong", f"exec_err:{e}"
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass
    if t == "ifeval":
        ids = item.get("instruction_id_list") or []
        kws = item.get("kwargs") or []
        passed = 0
        for cid, kw in zip(ids, kws):
            if check_ifeval_constraint(content, cid, kw or {}):
                passed += 1
        ok = (passed == len(ids))
        return ("correct" if ok else "wrong"), f"{passed}/{len(ids)}"
    return "wrong", ""


def run_variant_one(item: Dict[str, Any], variant: str, base_url: str, model: str, max_tokens: int, timeout_s: int) -> Dict[str, Any]:
    if variant == "m5":
        p_solve, p_plan, p_check, p_final = CALIBRATED_SOLVER_PROMPT, COVE_PLAN_PROMPT, COVE_BLIND_CHECK_PROMPT, COVE_FINAL_PROMPT
    else:
        p_solve, p_plan, p_check, p_final = M52_SOLVER_PROMPT, M52_PLAN_PROMPT, M52_BLIND_CHECK_PROMPT, M52_FINAL_PROMPT

    t0 = time.perf_counter()
    prompt, tail = build_ood_prompt(item)
    r1 = ask_with_conn_retry(base_url, model, p_solve, prompt, "high", 0.25, max_tokens, timeout_s)
    st1, ans1 = grade_ood(item, r1["content"], r1["timed_out"], bool(r1["error"]))
    if item["type"] == "mbpp_code":
        cand = extract_code_block(r1["content"])[:4000] if not r1["timed_out"] and not r1["error"] else ""
    elif item["type"] == "ifeval":
        cand = (r1["content"] or "").strip()[:3000] if not r1["timed_out"] and not r1["error"] else ""
    else:
        cand = strip_to_clean_candidate(r1["content"], max_chars=400) if not r1["timed_out"] and not r1["error"] else ""

    plan_user = f"Original request:\n{prompt}\n\nCandidate answer:\n{cand or '(none)'}"
    r_plan = ask_with_conn_retry(base_url, model, p_plan, plan_user, "low", 0.1, 2048, timeout_s)
    plan_qs = (r_plan["content"] or "").strip()[:1500]

    check_user = f"Verification questions (answer each independently and rigorously):\n{plan_qs or '1. Verify key facts, edge cases, and constraints.'}"
    r_check = ask_with_conn_retry(base_url, model, p_check, check_user, "medium", 0.1, 16384, timeout_s)
    check_notes = (r_check["content"] or "").strip()[:2200]

    final_user = (
        f"Original request:\n{prompt}\n\n"
        f"Candidate answer (reasoning stripped):\n{cand or '(none)'}\n\n"
        f"Independent verification notes:\n{check_notes or '(none)'}"
        f"{tail}"
    )
    # User-specified high -> medium -> max pipeline (32K thinking budget + 8K answer headroom = 40960)
    r_fin = ask_with_conn_retry(base_url, model, p_final, final_user, "max", 0.1, max(max_tokens, 40960), timeout_s)
    any_to = bool(r_plan["timed_out"] or r_check["timed_out"] or r_fin["timed_out"])
    any_err = bool(r_fin["error"]) and not any_to
    st2, ans2 = grade_ood(item, r_fin["content"], any_to, any_err)

    return {
        "ood_idx": item["ood_idx"], "id": item["id"], "source": item["source"], "type": item["type"],
        "variant": variant,
        "r1": {"status": st1, "parsed": ans1, "elapsed_s": r1["elapsed_s"], "tokens": r1["completion_tokens"]},
        "final": {
            "status": st2, "parsed": ans2,
            "total_elapsed_s": round(time.perf_counter() - t0, 2),
            "total_tokens": r1["completion_tokens"] + r_plan["completion_tokens"] + r_check["completion_tokens"] + r_fin["completion_tokens"],
            "timed_out": any_to,
        },
        "transition": f"{st1}->{st2}",
    }


def summarize_variant(recs: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_src: Dict[str, List[Dict[str, Any]]] = {}
    for r in recs:
        by_src.setdefault(r["source"], []).append(r)
    out = {}
    for src, lst in sorted(by_src.items()):
        if src == "SimpleQA":
            out[src] = {
                "r1": compute_scores([x["r1"]["status"] for x in lst]),
                "final": compute_scores([x["final"]["status"] for x in lst]),
            }
        else:
            r1_ok = sum(1 for x in lst if x["r1"]["status"] == "correct")
            fn_ok = sum(1 for x in lst if x["final"]["status"] == "correct")
            out[src] = {
                "n": len(lst),
                "r1_acc": round(r1_ok / len(lst) * 100.0, 2),
                "final_acc": round(fn_ok / len(lst) * 100.0, 2),
                "diff": round((fn_ok - r1_ok) / len(lst) * 100.0, 2),
            }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", choices=["m5", "m52", "both"], default="both")
    ap.add_argument("--dataset", default=r"C:\llm\bench-two-pass-aa300\datasets_ood\ood_200.jsonl")
    ap.add_argument("--tag", default="ood200")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="bonsai2.5-27b")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    with open(args.dataset, encoding="utf-8") as f:
        items = [json.loads(ln) for ln in f if ln.strip()]

    if args.self_test:
        mb = next(x for x in items if x["source"] == "MBPPPlus")
        r_mb = grade_ood(mb, f"```python\n{mb['code_ref']}\n```", False, False)
        print("MBPP+ self-test:", mb["id"], r_mb)
        assert r_mb[0] == "correct", f"MBPP+ test failed: {r_mb}"
        ife = next(x for x in items if x["source"] == "IFEval")
        print("IFEval sample:", ife["id"], ife["instruction_id_list"])
        print(f"{args.tag.upper()} A/B SELF-TEST PASSED ({len(items)} items)!")
        return

    out_dir = Path(rf"C:\llm\bench-two-pass-aa300\results_{args.tag}_ab")
    out_dir.mkdir(parents=True, exist_ok=True)
    variants = ["m5", "m52"] if args.variant == "both" else [args.variant]

    summaries = {}
    for var in variants:
        out_jsonl = out_dir / f"bonsai25_{args.tag}_{var}.jsonl"
        prog_json = out_dir / f"bonsai25_{args.tag}_{var}_progress.json"
        done_map: Dict[int, Dict[str, Any]] = {}
        if out_jsonl.exists():
            with open(out_jsonl, encoding="utf-8") as f:
                for ln in f:
                    if ln.strip():
                        d = json.loads(ln)
                        done_map[int(d["ood_idx"])] = d
        pending = [it for it in items if it["ood_idx"] not in done_map]
        print(f"[{args.tag.upper()} {var.upper()}] already={len(done_map)}, pending={len(pending)}/{len(items)}", flush=True)
        lock = threading.Lock()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_variant_one, it, var, args.base_url, args.model, args.max_tokens, args.timeout) for it in pending]
            for fut in concurrent.futures.as_completed(futs):
                rec = fut.result()
                with lock:
                    done_map[int(rec["ood_idx"])] = rec
                    with out_jsonl.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    recs = [done_map[k] for k in sorted(done_map.keys())]
                    sm = summarize_variant(recs)
                    prog_json.write_text(json.dumps({"done": len(recs), "total": len(items), "summary": sm, "gpu": query_gpu_snapshot()}, ensure_ascii=False, indent=2), encoding="utf-8")
                    if len(recs) % 10 == 0 or len(recs) == len(items):
                        print(f"[{args.tag.upper()} {var.upper()} {len(recs):3d}/{len(items)}] {json.dumps(sm, ensure_ascii=False)}", flush=True)
        recs = [done_map[k] for k in sorted(done_map.keys())]
        with out_jsonl.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        summaries[var] = summarize_variant(recs)

    rep = out_dir / f"{args.tag.upper()}_M5_VS_M52_SUMMARY.json"
    rep.write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        gd = Path(rf"<BACKUP_DIR>\bench-two-pass-aa300\{args.tag}_ab")
        gd.mkdir(parents=True, exist_ok=True)
        for f in out_dir.glob("*"):
            shutil.copy2(f, gd / f.name)
    except Exception:
        pass
    print(f"=== {args.tag.upper()} A/B COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
