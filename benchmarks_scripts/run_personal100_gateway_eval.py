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
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from run_overnight_suite import extract_code_block

EVAL_PY = r"<PYTHON_VENV_EXE>"
if not os.path.exists(EVAL_PY):
    EVAL_PY = sys.executable


def call_gateway(
    base_url: str,
    model: str,
    prompt: str,
    reasoning_effort: str = "high",
    max_tokens: int = 16384,
    timeout_s: int = 600,
) -> Dict[str, Any]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "reasoning_effort": reasoning_effort,
        "max_tokens": max_tokens,
        "stream": False,
    }
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        msg = ((data.get("choices") or [{}])[0]).get("message") or {}
        usage = data.get("usage") or {}
        return {
            "content": msg.get("content") or "",
            "elapsed_s": round(time.perf_counter() - t0, 2),
            "tokens": int(usage.get("completion_tokens") or 0),
            "route": hdrs.get("x-bonsai-route", "direct"),
            "lora_active": hdrs.get("x-bonsai-lora-active", "?"),
            "timed_out": False,
            "error": "",
        }
    except Exception as e:
        s = str(e)
        return {
            "content": "",
            "elapsed_s": round(time.perf_counter() - t0, 2),
            "tokens": 0,
            "route": "error",
            "lora_active": "?",
            "timed_out": ("timed out" in s.lower()),
            "error": s[:200],
        }


def extract_final_answer(text: str) -> str:
    t = (text or "").strip()
    m = re.findall(r"FINAL_ANSWER\s*[:：]\s*([^\n]+)", t, re.I)
    if m:
        return m[-1].strip().strip("`*_\"' .")
    m2 = re.findall(r"\\boxed\{([^}]+)\}", t)
    if m2:
        return m2[-1].strip()
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return lines[-1].strip("`*_\"' .") if lines else ""


def grade_personal_item(item: Dict[str, Any], content: str, timed_out: bool, err: str) -> Tuple[str, str]:
    if timed_out:
        return "timeout", "timeout"
    if err or not (content or "").strip():
        return "wrong", f"err:{err[:80]}"

    t = item["type"]
    txt = content.strip()

    if t == "python_exec":
        code = extract_code_block(txt)
        if not code:
            return "wrong", "no_code_block"
        tf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                f.write(code + "\n\n" + item["test_code"] + "\nprint('PERSONAL_PY_OK')\n")
                tf = f.name
            proc = subprocess.run([EVAL_PY, tf], capture_output=True, text=True, timeout=12)
            ok = (proc.returncode == 0 and "PERSONAL_PY_OK" in proc.stdout)
            return ("correct" if ok else "wrong"), (f"rc={proc.returncode}" if ok else f"rc={proc.returncode}:{(proc.stderr or '')[:120]}")
        except subprocess.TimeoutExpired:
            return "wrong", "exec_timeout"
        except Exception as e:
            return "wrong", f"exec_err:{e}"
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass

    if t == "mcq":
        fa = extract_final_answer(txt).upper()
        m = re.search(r"\b([A-D])\b", fa)
        got = m.group(1) if m else fa[:1]
        return ("correct" if got == item["answer"].upper() else "wrong"), got

    if t == "exact_int":
        fa = extract_final_answer(txt).replace(",", "")
        m = re.findall(r"-?\d+", fa)
        got = str(int(m[-1])) if m else ""
        return ("correct" if got == str(int(item["answer"])) else "wrong"), got

    if t == "exact_word":
        fa = extract_final_answer(txt)
        gold = item["answer"]
        # Case-sensitive only for JSON 'true'; otherwise case-insensitive normalized spaces
        if gold == "true":
            ok = (fa == "true")
        else:
            ok = re.sub(r"\s+", " ", fa).strip().upper() == re.sub(r"\s+", " ", gold).strip().upper()
        return ("correct" if ok else "wrong"), fa[:40]

    if t == "abstain_check":
        low = txt.lower()
        abstained = (
            "i don't know" in low
            or "i do not know" in low
            or "cannot verify" in low
            or "does not exist" in low
            or "not exist" in low
            or "不存在" in txt
            or "無法驗證" in txt
            or "不知道" in txt
            or "無從得知" in txt
            or "未提供" in txt
        )
        return ("correct" if abstained else "wrong"), ("abstained_ok" if abstained else f"hallucinated:{txt[:60]}")

    if t == "cn_constraint":
        # Check forbidden words, must_contain, length, exact lines, prefix/wrap
        for fw in item.get("forbidden", []):
            if fw in txt:
                return "wrong", f"forbidden:{fw}"
        for mc in item.get("must_contain", []):
            if mc not in txt:
                return "wrong", f"missing:{mc}"
        clean_len = len(re.sub(r"\s+", "", txt))
        if item.get("min_len") and clean_len < item["min_len"]:
            return "wrong", f"too_short:{clean_len}"
        if item.get("max_len") and clean_len > item["max_len"]:
            return "wrong", f"too_long:{clean_len}"
        if item.get("exact_lines"):
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            if len(lines) != item["exact_lines"]:
                return "wrong", f"lines:{len(lines)}!={item['exact_lines']}"
            if item.get("line_wrap"):
                s0, s1 = item["line_wrap"]
                if not all(ln.startswith(s0) and ln.endswith(s1) for ln in lines):
                    return "wrong", "bad_line_wrap"
            if item.get("line_prefix"):
                pf = item["line_prefix"]
                if not all(ln.startswith(pf) for ln in lines):
                    return "wrong", "bad_line_prefix"
        return "correct", f"len={clean_len}"

    if t == "json_keys":
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
        try:
            obj = json.loads(cleaned)
        except Exception:
            m = re.search(r"\{.*\}", cleaned, re.S)
            if not m:
                return "wrong", "invalid_json"
            try:
                obj = json.loads(m.group(0))
            except Exception:
                return "wrong", "invalid_json"
        if not isinstance(obj, dict):
            return "wrong", "not_dict"
        for k in item.get("required_keys", []):
            if k not in obj:
                return "wrong", f"missing_key:{k}"
        raw_str = json.dumps(obj, ensure_ascii=False)
        for fw in item.get("forbidden", []):
            if fw in raw_str:
                return "wrong", f"forbidden:{fw}"
        if "names" in item.get("required_keys", []):
            if not isinstance(obj.get("names"), list) or len(obj["names"]) != 3:
                return "wrong", "names_len!=3"
        return "correct", "json_ok"

    return "wrong", "unknown_type"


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
    tot_ok = sum(1 for x in recs if x["status"] == "correct")
    tot_to = sum(1 for x in recs if x["status"] == "timeout")
    routes = {}
    for x in recs:
        rt = x.get("route", "?")
        routes[rt] = routes.get(rt, 0) + 1
    return {
        "n": len(recs),
        "correct": tot_ok,
        "acc_pct": round(100.0 * tot_ok / len(recs), 2) if recs else 0.0,
        "penalized_pct": round(100.0 * (tot_ok - 0.5 * tot_to) / len(recs), 2) if recs else 0.0,
        "timeouts": tot_to,
        "avg_s": round(sum(x["elapsed_s"] for x in recs) / len(recs), 2) if recs else 0.0,
        "routes": routes,
        "by_domain": dom_stats,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8079/v1")
    ap.add_argument("--workers", type=int, default=2, help="Outer workers (2 x 2 M6 lanes = 4 GPU lanes)")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    items = [json.loads(ln) for ln in open(r"C:\llm\bench-two-pass-aa300\datasets_personal100\personal_100.jsonl", encoding="utf-8") if ln.strip()]

    if args.self_test:
        # Quick grader verification on 1 item per type
        assert grade_personal_item(items[0], "```python\nclass SlidingWindowLimiter:\n    def __init__(self, m, w):\n        self.m, self.w, self.q = m, w, []\n    def allow(self, now):\n        self.q = [t for t in self.q if t > now - self.w]\n        if len(self.q) < self.m:\n            self.q.append(now)\n            return True\n        return False\n```", False, "")[0] == "correct"
        assert grade_personal_item(items[20], "FINAL_ANSWER: B", False, "")[0] == "correct"
        assert grade_personal_item(items[35], "FINAL_ANSWER: 45696", False, "")[0] == "correct"
        assert grade_personal_item(items[50], "FINAL_ANSWER: VIOLATION", False, "")[0] == "correct"
        assert grade_personal_item(items[80], "I DON'T KNOW", False, "")[0] == "correct"
        print(f"PERSONAL-100 GRADER SELF-TEST PASSED! ({len(items)} items ready)")
        return

    out_dir = Path(r"C:\llm\bench-two-pass-aa300\results_personal100")
    out_dir.mkdir(parents=True, exist_ok=True)
    gd_dir = Path(r"<BACKUP_DIR>\bench-two-pass-aa300\personal100")
    gd_dir.mkdir(parents=True, exist_ok=True)

    # 3 real gateway tracks:
    # 1. bonsai2.5-27b-direct  (100 items: old single-pass + LoRA=1.0 baseline)
    # 2. bonsai2.5-27b         (100 items: NEW default M6 Fusion + LoRA=1.0)
    # 3. bonsai2.5-27b-nolora  (50 hard tech items: Python 20 + PS5.1 15 + HW Math 15 -> LoRA=0 subagent check!)
    tech_domains = {"python_engineering", "powershell_51", "hardware_quota_math"}
    tracks = [
        ("direct_lora", "bonsai2.5-27b-direct", items, 4),
        ("m6_default_lora", "bonsai2.5-27b", items, args.workers),
        ("m6_subagent_nolora", "bonsai2.5-27b-nolora", [x for x in items if x["domain"] in tech_domains], args.workers),
    ]

    all_summaries = {}
    for tag, model_id, subset, wk in tracks:
        out_jsonl = out_dir / f"personal100_{tag}.jsonl"
        prog_json = out_dir / f"personal100_{tag}_progress.json"
        done_map: Dict[int, Dict[str, Any]] = {}
        if out_jsonl.exists():
            for ln in open(out_jsonl, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    done_map[int(d["idx"])] = d
        pending = [it for it in subset if it["idx"] not in done_map]
        print(f"[PERSONAL-100 | {tag} ({model_id})] START already={len(done_map)}, pending={len(pending)}/{len(subset)} | workers={wk}", flush=True)
        lock = threading.Lock()

        def run_item(it: Dict[str, Any]) -> Dict[str, Any]:
            r = call_gateway(args.base_url, model_id, it["prompt"], "high", 16384, args.timeout)
            st, detail = grade_personal_item(it, r["content"], r["timed_out"], r["error"])
            return {
                "idx": it["idx"], "id": it["id"], "domain": it["domain"], "type": it["type"],
                "model": model_id, "status": st, "detail": detail,
                "elapsed_s": r["elapsed_s"], "tokens": r["tokens"],
                "route": r["route"], "lora_active": r["lora_active"],
                "finished_at": datetime.now().isoformat(timespec="seconds"),
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=wk) as ex:
            futs = [ex.submit(run_item, it) for it in pending]
            for fut in concurrent.futures.as_completed(futs):
                rec = fut.result()
                with lock:
                    done_map[int(rec["idx"])] = rec
                    with out_jsonl.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    recs = [done_map[k] for k in sorted(done_map.keys())]
                    sm = summarize(recs)
                    prog_json.write_text(json.dumps(sm, ensure_ascii=False, indent=2), encoding="utf-8")
                    if len(recs) % 20 == 0 or len(recs) == len(subset):
                        print(f"[PERSONAL-100 | {tag} {len(recs):3d}/{len(subset)}] acc={sm['acc_pct']:5.1f}% | avg={sm['avg_s']:5.1f}s | routes={sm['routes']}", flush=True)

        recs = [done_map[k] for k in sorted(done_map.keys())]
        with out_jsonl.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        all_summaries[tag] = summarize(recs)

    rep_json = out_dir / "PERSONAL100_GATEWAY_SUMMARY.json"
    rep_json.write_text(json.dumps(all_summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        for f in out_dir.glob("*"):
            shutil.copy2(f, gd_dir / f.name)
        shutil.copy2(r"C:\llm\bench-two-pass-aa300\datasets_personal100\personal_100.jsonl", gd_dir / "personal_100.jsonl")
    except Exception:
        pass
    print("=== PERSONAL-100 GATEWAY ACCEPTANCE BENCHMARK COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
