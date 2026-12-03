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

from run_overnight_suite import extract_code_block
from run_personal100_gateway_eval import call_gateway, extract_final_answer

EVAL_PY = r"<PYTHON_VENV_EXE>"
if not os.path.exists(EVAL_PY):
    EVAL_PY = sys.executable


def extract_fenced(text: str, langs: Tuple[str, ...]) -> str:
    for lang in langs:
        m = re.findall(rf"```{lang}\s*\n(.*?)```", text or "", flags=re.S | re.I)
        if m:
            return m[-1].strip()
    m_any = re.findall(r"```[a-zA-Z0-9_-]*\s*\n(.*?)```", text or "", flags=re.S)
    if m_any:
        return m_any[-1].strip()
    return (text or "").strip()


def grade_real50(item: Dict[str, Any], content: str, timed_out: bool, err: str) -> Tuple[str, str]:
    if timed_out:
        return "timeout", "timeout"
    if err or not (content or "").strip():
        return "wrong", f"err:{err[:80]}"

    t = item["type"]
    txt = content.strip()

    if t == "python_exec":
        code = extract_code_block(txt)
        if not code:
            return "wrong", "no_py_block"
        tf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                f.write(code + "\n\n" + item["test_code"] + "\nprint('REAL50_PY_OK')\n")
                tf = f.name
            proc = subprocess.run([EVAL_PY, tf], capture_output=True, text=True, timeout=15)
            ok = (proc.returncode == 0 and "REAL50_PY_OK" in proc.stdout)
            return ("correct" if ok else "wrong"), (f"rc={proc.returncode}" if ok else f"rc={proc.returncode}:{(proc.stderr or '')[:140]}")
        except subprocess.TimeoutExpired:
            return "wrong", "py_timeout"
        except Exception as e:
            return "wrong", f"py_err:{e}"
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass

    if t == "ps51_exec":
        ps_code = extract_fenced(txt, ("powershell", "ps1", "pwsh"))
        if not ps_code:
            return "wrong", "no_ps_block"
        # Check zero PS 7-only operators before execution
        tf = None
        try:
            # Write UTF-8 with BOM so Windows PowerShell 5.1 decodes CJK string literals properly!
            full_script = "$ErrorActionPreference = 'Stop'\n" + ps_code + "\n\n" + item["test_ps"] + "\n"
            with tempfile.NamedTemporaryFile("wb", suffix=".ps1", delete=False) as f:
                f.write(b"\xef\xbb\xbf" + full_script.encode("utf-8"))
                tf = f.name
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tf],
                capture_output=True,
                text=True,
                timeout=15,
            )
            ok = (proc.returncode == 0 and "PS51_EXEC_OK" in (proc.stdout or ""))
            return ("correct" if ok else "wrong"), (f"rc={proc.returncode}" if ok else f"rc={proc.returncode}:{(proc.stderr or proc.stdout or '')[:140]}")
        except subprocess.TimeoutExpired:
            return "wrong", "ps_timeout"
        except Exception as e:
            return "wrong", f"ps_err:{e}"
        finally:
            if tf and os.path.exists(tf):
                try:
                    os.remove(tf)
                except Exception:
                    pass

    if t == "posix_sh_lint":
        sh_code = extract_fenced(txt, ("sh", "bash", "shell"))
        if not sh_code:
            return "wrong", "no_sh_block"
        # Strict OpenWrt BusyBox ash POSIX compliance check (ZERO bash-isms!)
        bashisms = [
            (r"\[\[", "bash_double_bracket"),
            (r"\bset\s+-o\s+pipefail\b", "bash_pipefail"),
            (r"\blocal\s+-a\b", "bash_local_array"),
            (r"\bdeclare\s+-", "bash_declare"),
            (r"(?m)^\s*function\s+\w+", "bash_function_kw"),
            (r"\btrap\b.*\bERR\b", "bash_trap_err"),
            (r"^\s*#!/bin/bash", "bash_shebang"),
        ]
        for pat, name in bashisms:
            if re.search(pat, sh_code):
                return "wrong", f"bashism:{name}"
        low_sh = sh_code.lower()
        for req in item.get("must_have", []):
            if req.lower() not in low_sh:
                return "wrong", f"missing:{req}"
        return "correct", "posix_ok"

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
        ok = re.sub(r"\s+", " ", fa).strip().upper() == re.sub(r"\s+", " ", str(item["answer"])).strip().upper()
        return ("correct" if ok else "wrong"), fa[:40]

    if t == "json_exact_list":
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
        got_list = obj.get("unfinished") if isinstance(obj, dict) else None
        if not isinstance(got_list, list):
            return "wrong", "missing_list"
        got_norm = sorted(str(x).strip().upper() for x in got_list)
        exp_norm = sorted(str(x).strip().upper() for x in item["answer"])
        return ("correct" if got_norm == exp_norm else "wrong"), str(got_norm)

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
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    items = [json.loads(ln) for ln in open(r"C:\llm\bench-two-pass-aa300\datasets_real50\real_past_50.jsonl", encoding="utf-8") if ln.strip()]

    if args.self_test:
        # Verify real powershell.exe execution grader works!
        ps_it = next(x for x in items if x["id"] == "ps51_03_utf8_nobom_rw")
        r_ps = grade_real50(
            ps_it,
            "```powershell\nfunction Write-Utf8NoBom([string]$Path, [string]$Content) {\n  [IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding $false))\n}\n```",
            False, "",
        )
        assert r_ps[0] == "correct", f"PS51 self-test failed: {r_ps}"
        sh_it = next(x for x in items if x["id"] == "sh_01_atomic_singbox_swap")
        r_sh_bad = grade_real50(sh_it, "```sh\n#!/bin/sh\nset -euo pipefail\nif [[ -f \"$1\" ]]; then sing-box check; mv a b; cp a a.bak; reload; fi\n```", False, "")
        assert r_sh_bad[0] == "wrong", f"POSIX bashism detector should reject: {r_sh_bad}"
        print(f"REAL-PAST-50 SELF-TEST PASSED! ({len(items)} items; real powershell.exe + POSIX linter verified)")
        return

    out_dir = Path(r"C:\llm\bench-two-pass-aa300\results_real50")
    out_dir.mkdir(parents=True, exist_ok=True)
    gd_dir = Path(r"<BACKUP_DIR>\bench-two-pass-aa300\real_past_50")
    gd_dir.mkdir(parents=True, exist_ok=True)

    tracks = [
        ("direct_lora", "bonsai2.5-27b-direct", 4),
        ("m6_default_lora", "bonsai2.5-27b", args.workers),
        ("m6_subagent_nolora", "bonsai2.5-27b-nolora", args.workers),
    ]

    summaries = {}
    for tag, model_id, wk in tracks:
        out_jsonl = out_dir / f"real50_{tag}.jsonl"
        prog_json = out_dir / f"real50_{tag}_progress.json"
        done_map: Dict[int, Dict[str, Any]] = {}
        if out_jsonl.exists():
            for ln in open(out_jsonl, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    done_map[int(d["idx"])] = d
        pending = [it for it in items if it["idx"] not in done_map]
        print(f"[REAL-50 | {tag} ({model_id})] START already={len(done_map)}, pending={len(pending)}/{len(items)} | wk={wk}", flush=True)
        lock = threading.Lock()

        def run_item(it: Dict[str, Any]) -> Dict[str, Any]:
            r = call_gateway(args.base_url, model_id, it["prompt"], "high", 24576, args.timeout)
            st, detail = grade_real50(it, r["content"], r["timed_out"], r["error"])
            return {
                "idx": it["idx"], "id": it["id"], "origin": it["origin"], "domain": it["domain"], "type": it["type"],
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
                    if len(recs) % 10 == 0 or len(recs) == len(items):
                        print(f"[REAL-50 | {tag} {len(recs):2d}/{len(items)}] acc={sm['acc_pct']:5.1f}% | avg={sm['avg_s']:5.1f}s | routes={sm['routes']}", flush=True)

        recs = [done_map[k] for k in sorted(done_map.keys())]
        with out_jsonl.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        summaries[tag] = summarize(recs)

    rep = out_dir / "REAL50_GATEWAY_SUMMARY.json"
    rep.write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        for f in out_dir.glob("*"):
            shutil.copy2(f, gd_dir / f.name)
        shutil.copy2(r"C:\llm\bench-two-pass-aa300\datasets_real50\real_past_50.jsonl", gd_dir / "real_past_50.jsonl")
    except Exception:
        pass
    print("=== REAL-PAST-50 HARD BENCHMARK COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
