#!/usr/bin/env python3
"""
Unified Bonsai 2.5 M6 Fusion & Dynamic LoRA OpenAI-Compatible Gateway.
Listens on http://127.0.0.1:8079 and routes to local NInfer on http://127.0.0.1:8080.

Model routing (works in DSH UI, DSH subagents, OpenAI SDK, scripts):
  - bonsai2.5-27b               : M6 Fusion + default LoRA (scale=1.0)   [DEFAULT]
  - bonsai2.5-27b-m6            : M6 Fusion + default LoRA (scale=1.0)
  - bonsai2.5-27b-nolora        : M6 Fusion + LoRA OFF (scale=0)         [Subagent pure reasoning/code]
  - bonsai2.5-27b-m52           : M5.2 CoVe v2 + default LoRA (scale=1.0)
  - bonsai2.5-27b-m52-nolora    : M5.2 CoVe v2 + LoRA OFF (scale=0)
  - bonsai2.5-27b-direct        : Direct 1-pass + default LoRA (scale=1.0)
  - bonsai2.5-27b-direct-nolora : Direct 1-pass + LoRA OFF (scale=0)

Per-request overrides (highest priority, for any AI subagent or script):
  - JSON body `"lora": []` or `[{"id": 0, "scale": 0}]` -> LoRA OFF
  - JSON body `"lora": [{"id": 0, "scale": 1.15}]`      -> exact LoRA scale
  - HTTP header `X-Bonsai-Lora: off | on | <float>`
  - HTTP header `X-Bonsai-Mode: m6 | m52 | direct`
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import aiohttp
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
import uvicorn

UPSTREAM_BASE = os.environ.get("NINFER_UPSTREAM_URL", "http://127.0.0.1:8080").rstrip("/")
UPSTREAM_MODEL = "bonsai2.5-27b"
DEFAULT_LORA_ID = 0
DEFAULT_LORA_SCALE = float(os.environ.get("BONSAI_DEFAULT_LORA_SCALE", "1.0"))
LOG_PATH = Path(r"C:\llm\ninfer-bonsai\logs\m6-gateway.jsonl")

MODEL_SPECS: Dict[str, Tuple[str, float]] = {
    "bonsai2.5-27b": ("m6", DEFAULT_LORA_SCALE),
    "bonsai2.5-27b-m6": ("m6", DEFAULT_LORA_SCALE),
    "bonsai2.5-27b-nolora": ("m6", 0.0),
    "bonsai2.5-27b-m52": ("m52", DEFAULT_LORA_SCALE),
    "bonsai2.5-27b-m52-nolora": ("m52", 0.0),
    "bonsai2.5-27b-direct": ("direct", DEFAULT_LORA_SCALE),
    "bonsai2.5-27b-direct-nolora": ("direct", 0.0),
}

M6_SOLVER_ADDENDUM = (
    "\n\n[Universal Calibration Rules]\n"
    "1. For derivable / mathematical / coding / given-option / engineering tasks: NEVER give up prematurely; "
    "reason cleanly from first principles, double-check edge cases, and output a complete answer.\n"
    "2. For open-ended obscure external factual recall (exact dates, obscure citations, unprovided proprietary IDs): "
    "never fabricate—if uncertain, explicitly state uncertainty or \"I DON'T KNOW\".\n"
    "3. Keep reasoning focused and converge cleanly without looping."
)

PS51_EXPERT_PLAYBOOK = (
    "\n\n[Windows PowerShell 5.1 Mandatory Engineering Rules]\n"
    "Target runtime is Windows PowerShell 5.1 (Desktop, NOT PowerShell 7). Strictly obey ALL rules below:\n"
    "1. FORBIDDEN PS 7+ syntax: NEVER use `??`, `??=`, `?.`, ternary `a ? b : c` (use `if (...) { ... } else { ... }`), "
    "`&&` or `||`, `ConvertFrom-Json -AsHashtable`, `Invoke-RestMethod -SkipCertificateCheck`, `-Encoding UTF8NoBOM`, "
    "or 3+ positional args in `Join-Path` (nest `(Join-Path (Join-Path $a $b) $c)`).\n"
    "2. Function calls NEVER take C-style parentheses around arguments: write `$null = $list.Add((Convert-Foo $item))` "
    "with outer parens around the PS call and space-separated args—NEVER `$list.Add(Convert-Foo($item))`!\n"
    "3. JSON in PS 5.1: `ConvertTo-Json` has NO `-NoTypeInformation` switch (only `Export-Csv` has that) and defaults to `-Depth 2`. "
    "ALWAYS pass `-Depth 20 -Compress` (or `-Depth 50`) for nested objects.\n"
    "4. Arrays NEVER auto-unroll: returning `@()` or `@('x')` via plain `return $arr` unrolls to `$null` or `'x'`. "
    "ALWAYS return arrays with unary comma: `return ,([object[]]$res)` or `Write-Output -NoEnumerate ([object[]]$res)`.\n"
    "5. Single-quoted `'...'` strings: escape literal single quotes ONLY by doubling `''` — NEVER write `\\'`!\n"
    "6. `$null` & types: ALWAYS put `$null` on the LEFT (`$null -eq $x`, `$null -ne $x`); inside loops over collections, "
    "guard `if ($null -eq $item) { continue }` and coerce with `([string]$item).ToLowerInvariant()` (never call string methods on ScriptBlock/null). "
    "Never use bare `[System.Collections.Generic.List]` without type arg: use `New-Object 'System.Collections.Generic.List[object]'` or `New-Object System.Collections.ArrayList`. "
    "For `[System.Management.Automation.Language.Parser]::ParseInput($Code, [ref]$tokens, [ref]$errors)`, predeclare `[System.Management.Automation.Language.Token[]]$tokens = $null` and `[System.Management.Automation.Language.ParseError[]]$errors = $null`.\n"
    "7. UTF-8 No-BOM file write: `[IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding $false))`."
)

M6_PLAN_PROMPT = (
    "You are an independent verification planner with NO memory of how candidate answers were produced.\n"
    "Given a user request and one or two stripped candidate answers, design 2 to 3 concise, atomic, neutral "
    "verification checks tailored to what the request actually demands:\n"
    "- External facts/names/dates/APIs: check whether each specific entity truly exists and matches scope.\n"
    "- Math/logic/science: check key assumptions, signs/units, or construct a small concrete boundary case.\n"
    "- Code: check concrete edge-case inputs (empty, zero, negative, boundary indices, complexity) and subtle bugs.\n"
    "- Disagreement between Candidate A and Candidate B: design checks that decisively separate A from B.\n"
    "Output ONLY the numbered verification questions (1., 2., 3.), one per line."
)

M6_BLIND_CHECK_PROMPT = (
    "You are an independent verifier starting from a completely blank context.\n"
    "Answer each numbered verification question concisely, rigorously, and honestly from first principles.\n"
    "- For math/logic/code checks: perform the calculation, trace, or counterexample test cleanly.\n"
    "- For external factual checks: if a specific term, number, citation, or API appears nonexistent or unverifiable, "
    "explicitly label it UNVERIFIED or LIKELY FABRICATED—never bluff."
)

M6_FINAL_PROMPT = (
    "You are an independent final adjudicator starting from a blank context.\n"
    "You receive the original user request, stripped candidate answer(s) (no reasoning trace), "
    "and independent verification notes.\n"
    "Universal rules:\n"
    "1. For derivable / math / coding / given-option / creative / practical tasks: produce ONE clean, complete, "
    "accurate final response in the same language and format requested by the user. Fix any bug, error, or "
    "disagreement exposed by the verification notes; if verification confirms the candidate cleanly, preserve it "
    "rather than second-guessing.\n"
    "2. For open-ended obscure external factual recall: if verification contradicts the candidate OR labels its key "
    "detail UNVERIFIED / LIKELY FABRICATED, reject the fabricated detail and either provide a verified correction "
    "or explicitly state uncertainty.\n"
    "3. Output ONLY the final user-facing answer—never mention \"candidate\", \"Path A/B\", or \"verification notes\"."
)

app = FastAPI(title="Bonsai 2.5 M6 Fusion & Dynamic LoRA Gateway", version="1.0.0")
_session: Optional[aiohttp.ClientSession] = None


async def get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        timeout = aiohttp.ClientTimeout(total=1300, connect=15)
        _session = aiohttp.ClientSession(timeout=timeout)
    return _session


@app.on_event("shutdown")
async def _shutdown() -> None:
    global _session
    if _session and not _session.closed:
        await _session.close()


def _log_event(record: Dict[str, Any]) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        record["ts"] = datetime.now().isoformat(timespec="seconds")
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def resolve_route(body: Dict[str, Any], headers: Dict[str, str]) -> Tuple[str, Optional[List[Dict[str, Any]]], str]:
    """Return (mode, lora_list_or_None, requested_model)."""
    req_model = str(body.get("model") or UPSTREAM_MODEL).strip()
    mode, default_scale = MODEL_SPECS.get(req_model, ("m6", DEFAULT_LORA_SCALE))

    hdr_mode = (headers.get("x-bonsai-mode") or "").strip().lower()
    if hdr_mode in ("m6", "m52", "direct"):
        mode = hdr_mode

    # Explicit body "lora" always wins
    if "lora" in body:
        raw_lora = body.get("lora")
        if not raw_lora:
            return mode, None, req_model
        if isinstance(raw_lora, list):
            active = [x for x in raw_lora if isinstance(x, dict) and float(x.get("scale", 0)) > 0]
            return mode, (active if active else None), req_model
        return mode, None, req_model

    # Explicit header X-Bonsai-Lora next
    hdr_lora = (headers.get("x-bonsai-lora") or "").strip().lower()
    if hdr_lora:
        if hdr_lora in ("off", "false", "0", "none", "no"):
            return mode, None, req_model
        if hdr_lora in ("on", "true", "yes"):
            return mode, [{"id": DEFAULT_LORA_ID, "scale": DEFAULT_LORA_SCALE}], req_model
        try:
            sc = float(hdr_lora)
            return mode, ([{"id": DEFAULT_LORA_ID, "scale": sc}] if sc > 0 else None), req_model
        except ValueError:
            pass

    if default_scale > 0:
        return mode, [{"id": DEFAULT_LORA_ID, "scale": default_scale}], req_model
    return mode, None, req_model


def has_multimodal(messages: List[Dict[str, Any]]) -> bool:
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and part.get("type") in ("image_url", "input_image", "image", "audio", "video"):
                    return True
    return False


def has_tool_history(messages: List[Dict[str, Any]]) -> bool:
    return any(m.get("role") == "tool" or m.get("tool_calls") for m in messages)


def flatten_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") in ("text", "input_text"):
                parts.append(str(p.get("text") or ""))
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(parts)
    return str(content or "")


def last_user_text(messages: List[Dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return flatten_text(m.get("content"))
    return ""


def normalize_signature(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    # Check explicit FINAL_ANSWER / boxed / option letter
    m = re.findall(r"(?:FINAL_ANSWER|ANSWER)\s*[:：]\s*([^\n]+)", t, re.I)
    if m:
        return re.sub(r"[\s`*$\\{}.,;:]+", "", m[-1]).lower()
    m2 = re.findall(r"\\boxed\{([^}]+)\}", t)
    if m2:
        return re.sub(r"[\s`*$.,;:]+", "", m2[-1]).lower()
    if len(t) <= 120:
        return re.sub(r"\s+", " ", t).strip().lower()
    return ""


def looks_obscure_factual_query(user_txt: str) -> bool:
    t = user_txt.strip()
    if len(t) > 450:
        return False
    # If it asks to write code, has code blocks, options A/B/C/D, or multi-step math equations -> not pure trivia
    if "```" in t or re.search(r"\b(def |class |python|powershell|script|sql|json|regex|bug|refactor)\b", t, re.I):
        return False
    if re.search(r"(?:^|\n)\s*[\(\[]?[A-D][\)\].:]\s+", t):
        return False
    if re.search(r"(請問|哪一年|誰是|什麼是|多少人|when was|who was|what year|what is the exact|which author|which award|id is|isbn|doi)", t, re.I):
        return True
    return False


def answers_agree(a: str, b: str) -> bool:
    sa, sb = normalize_signature(a), normalize_signature(b)
    if sa and sb and sa == sb:
        return True
    # Check code block similarity or short text overlap
    ta, tb = (a or "").strip(), (b or "").strip()
    if not ta or not tb:
        return False
    if ta.lower() == tb.lower():
        return True
    # Last non-empty line match for structured answers
    la = [ln.strip() for ln in ta.splitlines() if ln.strip()][-1]
    lb = [ln.strip() for ln in tb.splitlines() if ln.strip()][-1]
    if len(la) <= 80 and re.sub(r"\W+", "", la).lower() == re.sub(r"\W+", "", lb).lower() and len(re.sub(r"\W+", "", la)) >= 1:
        return True
    return False


def strip_candidate(text: str, max_chars: int = 3000) -> str:
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    return t[:max_chars]


async def call_upstream_json(payload: Dict[str, Any]) -> Dict[str, Any]:
    sess = await get_session()
    url = f"{UPSTREAM_BASE}/v1/chat/completions"
    async with sess.post(url, json=payload) as resp:
        raw = await resp.text()
        if resp.status != 200:
            raise RuntimeError(f"Upstream HTTP {resp.status}: {raw[:300]}")
        return json.loads(raw)


def build_base_payload(
    messages: List[Dict[str, Any]],
    lora: Optional[List[Dict[str, Any]]],
    reasoning_effort: str,
    temperature: float,
    max_tokens: int,
    tools: Optional[Any] = None,
    tool_choice: Optional[Any] = None,
) -> Dict[str, Any]:
    p: Dict[str, Any] = {
        "model": UPSTREAM_MODEL,
        "messages": messages,
        "reasoning_effort": reasoning_effort,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if lora:
        p["lora"] = lora
    if tools:
        p["tools"] = tools
        if tool_choice is not None:
            p["tool_choice"] = tool_choice
    return p


def inject_solver_addendum(messages: List[Dict[str, Any]], use_ps51: bool = False) -> List[Dict[str, Any]]:
    extra = M6_SOLVER_ADDENDUM + (PS51_EXPERT_PLAYBOOK if use_ps51 else "")
    out = [dict(m) for m in messages]
    for i, m in enumerate(out):
        if m.get("role") == "system":
            out[i] = dict(m)
            out[i]["content"] = flatten_text(m.get("content")) + extra
            return out
    return [{"role": "system", "content": "You are a rigorously calibrated assistant." + extra}] + out


def is_ps51_prompt(user_txt: str) -> bool:
    return bool(re.search(
        r"(powershell|\.ps1|\bps51\b|\bps\s*5\.1\b|\bpwsh\b|convertto-json|convertfrom-json|pscustomobject|invoke-restmethod|parser\]::parseinput)",
        user_txt or "",
        re.I,
    ))


def extract_ps_block(text: str) -> str:
    m = re.findall(r"```(?:powershell|ps1|pwsh)\s*\n(.*?)```", text or "", flags=re.S | re.I)
    if m:
        return m[-1].strip()
    m2 = re.findall(r"```[a-zA-Z0-9_-]*\s*\n(.*?)```", text or "", flags=re.S)
    if m2 and re.search(r"\bfunction\s+\w+|param\s*\(|ConvertTo-Json|\$[A-Za-z_]", m2[-1]):
        return m2[-1].strip()
    return ""


def _check_ps51_sync(ps_code: str) -> Tuple[int, List[str], List[str]]:
    """Run real Windows PowerShell 5.1 Parser::ParseInput AST check + static pitfall lint.
    Returns (total_issue_score, parse_errors, lint_warnings)."""
    if not ps_code or not ps_code.strip():
        return 99, ["Empty PowerShell code block"], []
    lint_warns: List[str] = []
    if re.search(r"ConvertTo-Json\b[^\n]*-NoTypeInformation", ps_code, re.I):
        lint_warns.append("ConvertTo-Json does NOT have -NoTypeInformation (only Export-Csv does); remove it!")
    if re.search(r"ConvertTo-Json\b", ps_code, re.I) and not re.search(r"-Depth\b", ps_code, re.I):
        lint_warns.append("ConvertTo-Json in PS 5.1 defaults to -Depth 2 and truncates nested objects; explicitly add -Depth 20!")
    if re.search(r"ConvertFrom-Json\b[^\n]*-AsHashtable", ps_code, re.I):
        lint_warns.append("ConvertFrom-Json in PS 5.1 does NOT support -AsHashtable!")
    if re.search(r"Invoke-RestMethod\b[^\n]*-SkipCertificateCheck", ps_code, re.I):
        lint_warns.append("Invoke-RestMethod in PS 5.1 does NOT support -SkipCertificateCheck!")
    if re.search(r"\[System\.Collections\.Generic\.List\]", ps_code, re.I):
        lint_warns.append("[System.Collections.Generic.List] without [type] fails in PS 5.1; use New-Object System.Collections.ArrayList or [List[object]]!")
    if re.search(r"\.\w+\(\s*[A-Za-z]+-[A-Za-z]+\s*\(", ps_code):
        lint_warns.append("PS function called with C-style parens inside .Method(...) — write $null = $list.Add((Func $item)) instead of $list.Add(Func($item))!")
    if re.search(r"(?m)^\s*return\s+\$[A-Za-z_]\w*\s*$", ps_code) and re.search(r"\[\s*object\s*\[\s*\]\s*\]|Get-Filtered|Array|ToArray", ps_code, re.I):
        lint_warns.append("Bare `return $arr` unrolls 0/1-element arrays in PS pipeline; use `return ,([object[]]$arr)`!")
    if re.search(r"(?<!\$null\s)\$[A-Za-z_]\w*\s*-(?:eq|ne)\s*\$null\b", ps_code):
        lint_warns.append("Put $null on the LEFT (`$null -eq $var`) so array variables do not act as a filter returning truthy @($null)!")
    if re.search(r"'[^'\n]*\\'", ps_code):
        lint_warns.append("Found \\' inside single-quoted string — PowerShell single quotes ONLY escape with doubled '' (never \\')!")

    parse_errs: List[str] = []
    tf = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".ps1", delete=False) as f:
            f.write(b"\xef\xbb\xbf" + ps_code.encode("utf-8"))
            tf = f.name
        cmd = (
            "[System.Management.Automation.Language.Token[]]$t=$null;"
            "[System.Management.Automation.Language.ParseError[]]$e=$null;"
            f"$null=[System.Management.Automation.Language.Parser]::ParseFile('{tf.replace(chr(39), chr(39)*2)}',[ref]$t,[ref]$e);"
            "if($e.Count -gt 0){$e|ForEach-Object{\"Line $($_.Extent.StartLineNumber) Col $($_.Extent.StartColumnNumber): $($_.Message)\"}}"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=8,
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                parse_errs.append(ln.strip())
    except Exception as e:
        parse_errs.append(f"AST check exception: {e}")
    finally:
        if tf and os.path.exists(tf):
            try:
                os.remove(tf)
            except Exception:
                pass
    score = len(parse_errs) * 10 + len(lint_warns)
    return score, parse_errs, lint_warns


async def verify_ps51_code_block(ps_code: str) -> Tuple[int, List[str], List[str]]:
    return await asyncio.to_thread(_check_ps51_sync, ps_code)


async def run_m6_or_m52(
    body: Dict[str, Any],
    mode: str,
    lora: Optional[List[Dict[str, Any]]],
    req_model: str,
) -> Tuple[Dict[str, Any], str]:
    t0 = time.perf_counter()
    orig_msgs: List[Dict[str, Any]] = body.get("messages") or []
    tools = body.get("tools")
    tool_choice = body.get("tool_choice")
    req_effort = str(body.get("reasoning_effort") or "high").lower()
    if req_effort not in ("low", "medium", "high", "xhigh", "max"):
        req_effort = "high"
    req_max_tok = int(body.get("max_tokens") or 36864)
    solve_max_tok = max(min(req_max_tok, 36864), 8192)
    final_max_tok = max(min(max(req_max_tok, 40960), 40960), 16384)
    u_text = last_user_text(orig_msgs)
    ps_task = is_ps51_prompt(u_text)
    solver_msgs = inject_solver_addendum(orig_msgs, use_ps51=ps_task)

    total_prompt = 0
    total_comp = 0

    def add_usage(resp: Dict[str, Any]) -> None:
        nonlocal total_prompt, total_comp
        u = resp.get("usage") or {}
        total_prompt += int(u.get("prompt_tokens") or 0)
        total_comp += int(u.get("completion_tokens") or 0)

    # If tools are present & we are mid tool-loop, run Path A first so tool calls return immediately in 1 pass
    if mode == "m6" and not (tools and has_tool_history(orig_msgs)):
        pa_payload = build_base_payload(solver_msgs, lora, req_effort, 0.15, solve_max_tok, tools=tools, tool_choice=tool_choice)
        pb_payload = build_base_payload(solver_msgs, lora, req_effort, 0.55, solve_max_tok, tools=tools, tool_choice=tool_choice)
        ra, rb = await asyncio.gather(call_upstream_json(pa_payload), call_upstream_json(pb_payload))
        add_usage(ra)
        add_usage(rb)
    else:
        pa_payload = build_base_payload(solver_msgs, lora, req_effort, 0.2, solve_max_tok, tools=tools, tool_choice=tool_choice)
        ra = await call_upstream_json(pa_payload)
        add_usage(ra)
        rb = None

    choice_a = (ra.get("choices") or [{}])[0]
    msg_a = choice_a.get("message") or {}

    # Tool-call lossless pass-through: NEVER rewrite tool calls!
    if msg_a.get("tool_calls") or choice_a.get("finish_reason") == "tool_calls":
        ra["model"] = req_model
        return ra, "tool_call_passthrough"

    cand_a = strip_candidate(msg_a.get("content") or "")

    # If mid tool-loop produced final text and mode == m6, now run Path B for consensus check
    if mode == "m6" and rb is None:
        pb_payload = build_base_payload(solver_msgs, lora, req_effort, 0.55, solve_max_tok)
        rb = await call_upstream_json(pb_payload)
        add_usage(rb)

    cand_b = ""
    if rb is not None:
        msg_b = ((rb.get("choices") or [{}])[0]).get("message") or {}
        if not msg_b.get("tool_calls"):
            cand_b = strip_candidate(msg_b.get("content") or "")

    # STAGE 2: Adaptive Early-Exit Gate (M6)
    is_obscure = looks_obscure_factual_query(u_text)
    ps_diag_note = ""
    best_clean_resp: Optional[Dict[str, Any]] = None
    best_clean_score = 999

    if ps_task:
        code_a = extract_ps_block(msg_a.get("content") or "")
        code_b = extract_ps_block(((rb.get("choices") or [{}])[0]).get("message", {}).get("content") or "") if rb is not None else ""
        if code_a or code_b:
            sc_a, pe_a, lw_a = await verify_ps51_code_block(code_a)
            sc_b, pe_b, lw_b = await verify_ps51_code_block(code_b) if code_b else (999, [], [])
            if sc_a <= best_clean_score:
                best_clean_score, best_clean_resp = sc_a, ra
            if rb is not None and sc_b < best_clean_score:
                best_clean_score, best_clean_resp = sc_b, rb
            if sc_a == 0 and (rb is None or (sc_b == 0 and answers_agree(cand_a, cand_b))) and not is_obscure:
                ra["model"] = req_model
                ra["usage"] = {"prompt_tokens": total_prompt, "completion_tokens": total_comp, "total_tokens": total_prompt + total_comp}
                _log_event({"model": req_model, "mode": mode, "lora": bool(lora), "route": "early_exit_ps51_ast_ok", "elapsed_s": round(time.perf_counter() - t0, 2), "tokens": total_comp})
                return ra, "early_exit_ps51_ast_ok"
            ps_diag_note = (
                "\n\n[Real PowerShell 5.1 AST & Pitfall Audit]\n"
                f"- Candidate A issues (score={sc_a}): parse_errors={pe_a}; lint_warnings={lw_a}\n"
                + (f"- Candidate B issues (score={sc_b}): parse_errors={pe_b}; lint_warnings={lw_b}\n" if code_b else "")
                + "You MUST fix EVERY listed PowerShell 5.1 syntax error and pitfall cleanly!"
            )

    if mode == "m6" and cand_a and cand_b and answers_agree(cand_a, cand_b) and not is_obscure and not ps_diag_note:
        ra["model"] = req_model
        ra["usage"] = {
            "prompt_tokens": total_prompt,
            "completion_tokens": total_comp,
            "total_tokens": total_prompt + total_comp,
        }
        _log_event({
            "model": req_model, "mode": mode, "lora": bool(lora),
            "route": "early_exit_consensus", "elapsed_s": round(time.perf_counter() - t0, 2),
            "tokens": total_comp,
        })
        return ra, "early_exit_consensus"

    # STAGE 3: Stripped CoVe Blind Verification (low plan -> medium blind check [scale=0 pure] -> MAX 32K final judge)
    context_excerpt = u_text[:6000]
    if cand_b:
        plan_user = f"Original user request:\n{context_excerpt}\n\nCandidate A:\n{cand_a[:2000]}\n\nCandidate B:\n{cand_b[:2000]}{ps_diag_note}"
    else:
        plan_user = f"Original user request:\n{context_excerpt}\n\nCandidate answer:\n{cand_a[:2500]}{ps_diag_note}"

    r_plan = await call_upstream_json(build_base_payload(
        [{"role": "system", "content": M6_PLAN_PROMPT}, {"role": "user", "content": plan_user}],
        None, "low", 0.1, 1536,
    ))
    add_usage(r_plan)
    plan_qs = strip_candidate((((r_plan.get("choices") or [{}])[0]).get("message") or {}).get("content") or "", 1500)

    chk_sys = M6_BLIND_CHECK_PROMPT + (PS51_EXPERT_PLAYBOOK if ps_task else "")
    r_chk = await call_upstream_json(build_base_payload(
        [
            {"role": "system", "content": chk_sys},
            {"role": "user", "content": f"Verification questions (answer independently):\n{plan_qs or '1. Verify core facts, math steps, and edge cases.'}"},
        ],
        None, "medium", 0.1, 16384,
    ))
    add_usage(r_chk)
    chk_notes = strip_candidate((((r_chk.get("choices") or [{}])[0]).get("message") or {}).get("content") or "", 2400)

    # Preserve conversation history for multi-turn context, replacing final user turn with adjudication prompt
    fin_sys_extra = M6_FINAL_PROMPT + (PS51_EXPERT_PLAYBOOK if ps_task else "")
    hist_prefix = [dict(m) for m in orig_msgs[:-1]] if len(orig_msgs) > 1 else []
    sys_found = False
    for i, m in enumerate(hist_prefix):
        if m.get("role") == "system":
            hist_prefix[i] = {"role": "system", "content": flatten_text(m.get("content")) + "\n\n" + fin_sys_extra}
            sys_found = True
            break
    if not sys_found:
        hist_prefix = [{"role": "system", "content": fin_sys_extra}] + hist_prefix

    if cand_b:
        final_user = (
            f"Original user request:\n{u_text}\n\n"
            f"Candidate A (reasoning stripped):\n{cand_a}\n\n"
            f"Candidate B (reasoning stripped):\n{cand_b}\n\n"
            f"Independent verification notes:\n{chk_notes or '(none)'}{ps_diag_note}"
        )
    else:
        final_user = (
            f"Original user request:\n{u_text}\n\n"
            f"Candidate answer (reasoning stripped):\n{cand_a}\n\n"
            f"Independent verification notes:\n{chk_notes or '(none)'}{ps_diag_note}"
        )

    r_fin = await call_upstream_json(build_base_payload(
        hist_prefix + [{"role": "user", "content": final_user}],
        lora, "max", 0.1, final_max_tok,
    ))
    add_usage(r_fin)

    # Anti-regression & real AST verification for PowerShell final output
    route_tag = f"{mode}_cove_max"
    if ps_task:
        fin_code = extract_ps_block((((r_fin.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
        if fin_code:
            sc_f, pe_f, lw_f = await verify_ps51_code_block(fin_code)
            if sc_f > 0:
                rep_prompt = (
                    f"Original user request:\n{u_text}\n\n"
                    f"Your draft PowerShell 5.1 code failed Windows PowerShell 5.1 AST/lint check:\n"
                    f"- Parse errors: {pe_f}\n- Pitfall warnings: {lw_f}\n\n"
                    f"Draft code:\n```powershell\n{fin_code}\n```\n\n"
                    "Fix EVERY parse error and PS 5.1 pitfall and output ONLY one clean, valid ```powershell ... ``` block."
                )
                r_rep = await call_upstream_json(build_base_payload(
                    [{"role": "system", "content": fin_sys_extra}, {"role": "user", "content": rep_prompt}],
                    lora, "max", 0.05, final_max_tok,
                ))
                add_usage(r_rep)
                rep_code = extract_ps_block((((r_rep.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                sc_r, _, _ = await verify_ps51_code_block(rep_code)
                if sc_r < sc_f:
                    r_fin = r_rep
                    sc_f = sc_r
                    route_tag = f"{mode}_ps51_repaired"
            if best_clean_resp is not None and best_clean_score < sc_f:
                r_fin = best_clean_resp
                route_tag = f"{mode}_ps51_antiregress"

    r_fin["model"] = req_model
    r_fin["usage"] = {
        "prompt_tokens": total_prompt,
        "completion_tokens": total_comp,
        "total_tokens": total_prompt + total_comp,
    }
    _log_event({
        "model": req_model, "mode": mode, "lora": bool(lora), "ps51": ps_task,
        "route": route_tag, "elapsed_s": round(time.perf_counter() - t0, 2),
        "tokens": total_comp,
    })
    return r_fin, route_tag


def sse_from_completion(resp_obj: Dict[str, Any], req_model: str) -> List[bytes]:
    """Convert a completed OpenAI ChatCompletion JSON into standard OpenAI SSE chunks."""
    cid = resp_obj.get("id") or f"chatcmpl-{uuid.uuid4().hex[:12]}"
    created = int(resp_obj.get("created") or time.time())
    choice = (resp_obj.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    tool_calls = msg.get("tool_calls")
    finish_reason = choice.get("finish_reason") or "stop"

    frames: List[bytes] = []
    # Role chunk
    frames.append(f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': req_model, 'choices': [{'index': 0, 'delta': {'role': 'assistant'}, 'finish_reason': None}]}, ensure_ascii=False)}\n\n".encode("utf-8"))

    if tool_calls:
        tc_deltas = []
        for idx, tc in enumerate(tool_calls):
            item = dict(tc)
            item["index"] = idx
            tc_deltas.append(item)
        frames.append(f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': req_model, 'choices': [{'index': 0, 'delta': {'tool_calls': tc_deltas}, 'finish_reason': None}]}, ensure_ascii=False)}\n\n".encode("utf-8"))
    elif content:
        # Emit in clean chunks for smooth UI rendering
        step = 160
        for i in range(0, len(content), step):
            piece = content[i : i + step]
            frames.append(f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': req_model, 'choices': [{'index': 0, 'delta': {'content': piece}, 'finish_reason': None}]}, ensure_ascii=False)}\n\n".encode("utf-8"))

    frames.append(f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': req_model, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish_reason}], 'usage': resp_obj.get('usage')}, ensure_ascii=False)}\n\n".encode("utf-8"))
    frames.append(b"data: [DONE]\n\n")
    return frames


@app.get("/__m6-gateway-health")
async def health() -> JSONResponse:
    return JSONResponse({
        "ok": True,
        "gateway": "m6-fusion-lora",
        "upstream": UPSTREAM_BASE,
        "default_lora_id": DEFAULT_LORA_ID,
        "default_lora_scale": DEFAULT_LORA_SCALE,
        "models": list(MODEL_SPECS.keys()),
    })


@app.get("/v1/models")
async def list_models() -> JSONResponse:
    now = int(time.time())
    data = [
        {"id": mid, "object": "model", "created": now, "owned_by": "local-bonsai-m6", "mode": spec[0], "default_lora_scale": spec[1]}
        for mid, spec in MODEL_SPECS.items()
    ]
    return JSONResponse({"object": "list", "data": data})


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    raw_body = await request.body()
    try:
        body = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse({"error": {"message": "Invalid JSON body"}}, status_code=400)

    hdrs = {k.lower(): v for k, v in request.headers.items()}
    mode, lora, req_model = resolve_route(body, hdrs)
    messages = body.get("messages") or []
    is_stream = bool(body.get("stream", False))
    eff = str(body.get("reasoning_effort") or "").lower()

    # Fast transparent pass-through when direct, multimodal, or thinking explicitly turned off
    if mode == "direct" or has_multimodal(messages) or eff in ("none", "off", "minimal"):
        fwd = dict(body)
        fwd["model"] = UPSTREAM_MODEL
        ps_direct = (not has_multimodal(messages)) and is_ps51_prompt(last_user_text(messages))
        if ps_direct:
            fwd["messages"] = inject_solver_addendum(messages, use_ps51=True)
        if lora:
            fwd["lora"] = lora
        else:
            fwd.pop("lora", None)

        sess = await get_session()
        url = f"{UPSTREAM_BASE}/v1/chat/completions"
        if is_stream:
            async def passthrough_sse() -> AsyncIterator[bytes]:
                async with sess.post(url, json=fwd) as up:
                    async for chunk in up.content.iter_any():
                        yield chunk
            _log_event({"model": req_model, "mode": mode, "lora": bool(lora), "route": "direct_passthrough_stream"})
            return StreamingResponse(passthrough_sse(), media_type="text/event-stream")
        else:
            t0 = time.perf_counter()
            async with sess.post(url, json=fwd) as up:
                txt = await up.text()
                _log_event({"model": req_model, "mode": mode, "lora": bool(lora), "route": "direct_passthrough", "elapsed_s": round(time.perf_counter() - t0, 2)})
                return Response(content=txt, status_code=up.status, media_type="application/json")

    # M6 Fusion / M5.2 orchestrated path
    if is_stream:
        async def m6_stream() -> AsyncIterator[bytes]:
            task = asyncio.create_task(run_m6_or_m52(body, mode, lora, req_model))
            while not task.done():
                # SSE keepalive comment while M6 runs so UI / HTTP client never times out
                yield b": m6-fusion-thinking\n\n"
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=6.0)
                except asyncio.TimeoutError:
                    continue
            try:
                resp_obj, _ = task.result()
                for frame in sse_from_completion(resp_obj, req_model):
                    yield frame
            except Exception as e:
                err_payload = {"error": {"message": f"M6 Gateway error: {e}", "type": "gateway_error"}}
                yield f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n".encode("utf-8")
                yield b"data: [DONE]\n\n"

        return StreamingResponse(m6_stream(), media_type="text/event-stream")

    try:
        resp_obj, route_tag = await run_m6_or_m52(body, mode, lora, req_model)
        return JSONResponse(
            content=resp_obj,
            headers={"X-Bonsai-Route": route_tag, "X-Bonsai-Lora-Active": "1" if lora else "0"},
        )
    except Exception as e:
        return JSONResponse({"error": {"message": f"M6 Gateway error: {e}", "type": "gateway_error"}}, status_code=502)


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def fallback_proxy(full_path: str, request: Request):
    """Transparent fallback proxy for /v1/responses, /v1/embeddings, etc. with LoRA routing."""
    raw = await request.body()
    hdrs = {k.lower(): v for k, v in request.headers.items()}
    ct = hdrs.get("content-type", "")
    if raw and "json" in ct:
        try:
            body = json.loads(raw.decode("utf-8"))
            _, lora, _ = resolve_route(body, hdrs)
            if "model" in body:
                body["model"] = UPSTREAM_MODEL
            if lora:
                body["lora"] = lora
            else:
                body.pop("lora", None)
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        except Exception:
            pass
    sess = await get_session()
    url = f"{UPSTREAM_BASE}/{full_path}"
    if request.url.query:
        url += f"?{request.url.query}"
    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length", "connection")}
    async with sess.request(request.method, url, data=raw if raw else None, headers=fwd_headers) as up:
        data = await up.read()
        return Response(content=data, status_code=up.status, media_type=up.headers.get("content-type", "application/json"))


def main() -> None:
    ap = argparse.ArgumentParser(description="Bonsai 2.5 M6 Fusion & Dynamic LoRA Gateway")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8079)
    ap.add_argument("--upstream", default="http://127.0.0.1:8080")
    ap.add_argument("--default-lora-scale", type=float, default=1.0)
    args = ap.parse_args()

    global UPSTREAM_BASE, DEFAULT_LORA_SCALE
    UPSTREAM_BASE = args.upstream.rstrip("/")
    DEFAULT_LORA_SCALE = args.default_lora_scale
    for k in ("bonsai2.5-27b", "bonsai2.5-27b-m6", "bonsai2.5-27b-m52", "bonsai2.5-27b-direct"):
        MODEL_SPECS[k] = (MODEL_SPECS[k][0], DEFAULT_LORA_SCALE)

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
