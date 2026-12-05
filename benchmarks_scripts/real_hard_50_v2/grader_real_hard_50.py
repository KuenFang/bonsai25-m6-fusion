"""Unified deterministic grader for Real-Hard-50 v2.

Supports all 5 task types:
  - multi_file_patch : applies ```file:<relpath> blocks to temp repo, runs test_code
  - python_stress    : runs extracted Python code + adversarial test_code in subprocess
  - ps51_hard_exec   : runs extracted PowerShell code + test_ps in real powershell.exe
                       under `Set-StrictMode -Version Latest` & zero-PS7-syntax guard
  - posix_sh_exec    : strict zero-bashism linter + REAL execution in `sh --posix`
                       with mock PATH stubs via task harness_py
  - json_forensics   : exact programmatic JSON comparison against ground truth

Run `python grader_real_hard_50.py --self-test` to verify:
  1. ALL 50 golden solutions PASS (`50/50 = 100.0%`)
  2. ALL 50 deliberately broken/empty responses FAIL (`0/50`)
"""

from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def strip_thinking(text: str) -> str:
    if not text:
        return ""
    parts = re.split(r"(```[\s\S]*?```)", text)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(part)
        else:
            p = re.sub(r"<think>[\s\S]*?</think>", "", part)
            p = re.sub(r"<think>[\s\S]*$", "", p)
            out.append(p)
    return "".join(out).strip()


def extract_fenced(text: str, langs: Tuple[str, ...]) -> Optional[str]:
    cleaned = strip_thinking(text)
    pat = re.compile(r"^```([a-zA-Z0-9_.:/\-]*)[ \t]*\r?\n([\s\S]*?)^```[ \t]*$", re.M)
    matches = pat.findall(cleaned)
    for lang, body in reversed(matches):
        l = lang.strip().lower()
        if l in langs:
            return body
    if matches:
        return matches[-1][1]
    return None


def extract_multi_files(text: str) -> Dict[str, str]:
    cleaned = strip_thinking(text)
    pat = re.compile(r"^```file:([^\r\n]+)\r?\n([\s\S]*?)^```[ \t]*$", re.M)
    files: Dict[str, str] = {}
    for raw_path, body in pat.findall(cleaned):
        rel = raw_path.strip().replace("\\", "/").lstrip("/")
        if rel and ".." not in rel.split("/"):
            files[rel] = body
    return files


def _find_posix_sh() -> str:
    candidates = [
        r"C:\Program Files\Git\usr\bin\sh.exe",
        r"C:\Program Files\Git\bin\sh.exe",
        shutil.which("sh") or "",
        shutil.which("dash") or "",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    raise FileNotFoundError("No POSIX sh runtime found (expected Git for Windows usr\\bin\\sh.exe or sh in PATH)")


def _check_ps7_forbidden(code: str) -> Optional[str]:
    # Strip single-quoted and double-quoted strings roughly? Check obvious PS7-only flags/operators
    checks = [
        (r"-AsHashtable\b", "ps7_AsHashtable"),
        (r"\?\?=", "ps7_null_coalesce_assign"),
        (r"(?<!\?)\?\?(?!\?)", "ps7_null_coalesce"),
    ]
    for rx, label in checks:
        if re.search(rx, code):
            return label
    return None


def _check_bashisms(code: str) -> Optional[str]:
    checks = [
        (r"\[\[", "bash_double_bracket"),
        (r"\bset\s+-o\s+pipefail\b", "bash_pipefail"),
        (r"\blocal\s+-a\b", "bash_local_array"),
        (r"^\s*function\s+[A-Za-z_]", "bash_function_kw"),
        (r"<<<", "bash_herestring"),
        (r"<\(", "bash_proc_sub"),
        (r"\$\{[A-Za-z_][A-Za-z0-9_]*//", "bash_var_subst"),
        (r"^\s*source\s+", "bash_source_kw"),
    ]
    for rx, label in checks:
        if re.search(rx, code, re.M):
            return label
    return None


def grade_item(item: Dict[str, Any], response_text: str, timeout_s: int = 20) -> Tuple[str, str]:
    t = item["type"]
    txt = strip_thinking(response_text or "")
    if not txt:
        return "wrong", "empty_response"

    if t == "multi_file_patch":
        patches = extract_multi_files(txt)
        if not patches:
            return "wrong", "no_file_blocks"
        td = tempfile.mkdtemp(prefix="rh50_mf_")
        try:
            for rel, content in item["repo_files"].items():
                p = Path(td) / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            for rel, content in patches.items():
                p = Path(td) / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            test_file = Path(td) / "_rh50_test_runner.py"
            test_file.write_text(item["test_code"], encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = td
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(test_file)],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
            if proc.returncode == 0:
                return "correct", "rc=0"
            return "wrong", f"rc={proc.returncode}:{(proc.stderr or proc.stdout or '')[:180]}"
        except subprocess.TimeoutExpired:
            return "wrong", "exec_timeout"
        except Exception as e:
            return "wrong", f"err:{e}"
        finally:
            shutil.rmtree(td, ignore_errors=True)

    if t == "python_stress":
        code = extract_fenced(txt, ("python", "py", ""))
        if not code:
            return "wrong", "no_py_block"
        td = tempfile.mkdtemp(prefix="rh50_py_")
        try:
            tf = Path(td) / "solution_and_test.py"
            tf.write_text(code + "\n\n# === HIDDEN STRESS TESTS ===\n" + item["test_code"] + "\n", encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(tf)],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
            if proc.returncode == 0:
                return "correct", "rc=0"
            return "wrong", f"rc={proc.returncode}:{(proc.stderr or proc.stdout or '')[:180]}"
        except subprocess.TimeoutExpired:
            return "wrong", "exec_timeout"
        except Exception as e:
            return "wrong", f"err:{e}"
        finally:
            shutil.rmtree(td, ignore_errors=True)

    if t == "ps51_hard_exec":
        ps_code = extract_fenced(txt, ("powershell", "ps1", "pwsh", "ps", ""))
        if not ps_code:
            return "wrong", "no_ps_block"
        ps7_hit = _check_ps7_forbidden(ps_code)
        if ps7_hit:
            return "wrong", f"ps7_forbidden:{ps7_hit}"
        td = tempfile.mkdtemp(prefix="rh50_ps_")
        try:
            full_ps = (
                "Set-StrictMode -Version Latest\n"
                "$ErrorActionPreference = 'Stop'\n\n"
                + ps_code
                + "\n\n# === HIDDEN PS51 TESTS ===\n"
                + item["test_ps"]
                + "\n"
            )
            tf = Path(td) / "test_ps51.ps1"
            tf.write_bytes(b"\xef\xbb\xbf" + full_ps.encode("utf-8"))
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tf)],
                cwd=td,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
            ok = proc.returncode == 0 and "PS51_EXEC_OK" in (proc.stdout or "")
            if ok:
                return "correct", "rc=0"
            return "wrong", f"rc={proc.returncode}:{(proc.stderr or proc.stdout or '')[:180]}"
        except subprocess.TimeoutExpired:
            return "wrong", "ps_timeout"
        except Exception as e:
            return "wrong", f"ps_err:{e}"
        finally:
            shutil.rmtree(td, ignore_errors=True)

    if t == "posix_sh_exec":
        sh_code = extract_fenced(txt, ("sh", "bash", "shell", ""))
        if not sh_code:
            return "wrong", "no_sh_block"
        sh_code = sh_code.replace("\r\n", "\n").replace("\r", "\n")
        if not sh_code.lstrip().startswith("#!/bin/sh"):
            return "wrong", "missing_shebang_bin_sh"
        bash_hit = _check_bashisms(sh_code)
        if bash_hit:
            return "wrong", f"bashism:{bash_hit}"
        sh_exe = _find_posix_sh()
        td = tempfile.mkdtemp(prefix="rh50_sh_")
        try:
            script_path = os.path.join(td, "target.sh")
            with open(script_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(sh_code)

            def _to_posix(win_p: str) -> str:
                p = win_p.replace("\\", "/")
                if len(p) >= 2 and p[1] == ":":
                    return "/" + p[0].lower() + p[2:]
                return p

            def run_sh(args: List[str], env_extra: Dict[str, str], bin_dir: str):
                env = dict(os.environ)
                env.update(env_extra)
                # Prepend mock bin_dir + Git usr/bin to PATH cleanly
                git_usr_bin = os.path.dirname(sh_exe)
                env["PATH"] = bin_dir + os.pathsep + git_usr_bin + os.pathsep + env.get("PATH", "")
                return subprocess.run(
                    [sh_exe, "--posix", _to_posix(script_path)] + list(args),
                    cwd=td,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_s,
                )

            ns = {
                "sh_exe": sh_exe,
                "script_path": script_path,
                "tmpdir": td,
                "run_sh": run_sh,
            }
            exec(item["harness_py"], ns)
            return "correct", "posix_exec_ok"
        except subprocess.TimeoutExpired:
            return "wrong", "sh_timeout"
        except AssertionError as e:
            return "wrong", f"sh_assert:{str(e)[:160]}"
        except Exception as e:
            return "wrong", f"sh_err:{type(e).__name__}:{str(e)[:140]}"
        finally:
            shutil.rmtree(td, ignore_errors=True)

    if t == "json_forensics":
        raw_json = extract_fenced(txt, ("json", ""))
        if not raw_json:
            m = re.search(r"\{[\s\S]*\}", txt)
            raw_json = m.group(0) if m else ""
        if not raw_json:
            return "wrong", "no_json"
        try:
            got = json.loads(raw_json)
        except Exception as e:
            return "wrong", f"invalid_json:{e}"
        if not isinstance(got, dict):
            return "wrong", "json_not_object"
        exp = item["expected"]
        if set(got.keys()) != set(exp.keys()):
            return "wrong", f"key_mismatch:got={sorted(got.keys())}"
        for k, ev in exp.items():
            gv = got[k]
            if isinstance(ev, float) and isinstance(gv, (int, float)):
                if abs(float(gv) - ev) > 1e-6:
                    return "wrong", f"field_{k}:got={gv!r},exp={ev!r}"
            elif gv != ev:
                return "wrong", f"field_{k}:got={gv!r},exp={ev!r}"
        return "correct", "json_exact_ok"

    return "wrong", f"unknown_type:{t}"


def run_self_test(golden_jsonl: Path) -> int:
    items = [json.loads(ln) for ln in golden_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(items) == 50, f"Expected 50 items, got {len(items)}"
    pos_ok = 0
    neg_fail = 0
    failures = []
    for it in items:
        st, det = grade_item(it, it["golden_response"])
        if st == "correct":
            pos_ok += 1
        else:
            failures.append((it["idx"], it["id"], "GOLDEN_FAILED", det))
        # Negative test: deliberately broken / empty dummy response MUST FAIL!
        dummy = "```python\npass\n```\n```powershell\nfunction X {}\n```\n```sh\n#!/bin/sh\necho nope\n```\n```json\n{}\n```"
        nst, ndet = grade_item(it, dummy)
        if nst == "wrong":
            neg_fail += 1
        else:
            failures.append((it["idx"], it["id"], "NEGATIVE_PASSED_UNEXPECTEDLY", ndet))

    print(f"SELF-TEST SUMMARY: golden={pos_ok}/50 | negative_rejected={neg_fail}/50")
    for f in failures:
        print("  FAIL:", f)
    return 0 if (pos_ok == 50 and neg_fail == 50) else 1


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    golden_path = base / "real_hard_50_v2_golden.jsonl"
    if "--self-test" in sys.argv:
        sys.exit(run_self_test(golden_path))
    print("Usage: python grader_real_hard_50.py --self-test")
