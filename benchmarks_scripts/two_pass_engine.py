import csv
import json
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ==============================================================================
# Universal Task-Agnostic System Prompts (Fixed, Zero Benchmark-Specific Tricks)
# ==============================================================================
PASS1_SYSTEM_PROMPT = (
    "You are a precise, self-calibrated assistant. Solve the user's request independently from first principles.\n"
    "- Never fabricate facts, names, APIs, citations, or numbers.\n"
    "- If exact factual verification is required and you are genuinely uncertain, explicitly state \"I DON'T KNOW\" instead of guessing.\n"
    "- Provide a clear, self-contained final conclusion."
)

PASS2_SYSTEM_PROMPT = (
    "You are an independent second-pass verifier starting with a completely fresh context and NO memory of how the earlier answer was produced.\n"
    "You are given:\n"
    "1) The original user request.\n"
    "2) A single candidate answer extracted from an independent first attempt (its reasoning trace has been intentionally stripped to prevent anchoring bias).\n\n"
    "Universal rules for any task:\n"
    "1. First, analyze and solve the original request independently before relying on the candidate answer.\n"
    "2. Treat the candidate answer as untrusted: it may contain plausible-sounding hallucinations, swapped entities, off-by-one/subtle errors, or overconfident guesses.\n"
    "3. Keep the candidate answer ONLY if you can independently verify it with high confidence; otherwise correct it, or explicitly state \"I DON'T KNOW\" if the exact answer cannot be reliably verified.\n"
    "4. Output only your clean final answer without referencing \"the candidate\" or \"Pass 1\"."
)

FORMAT_INSTRUCTION = (
    "\n\nEnd your response with a final line: FINAL ANSWER: <concise answer or I DON'T KNOW>"
)

ABSTAIN_RE = re.compile(
    r"\b(i don't know|i do not know|cannot verify|not sure|unsure|unknown|unable to determine|cannot confirm)\b|不知道|無法確認|不清楚",
    re.I,
)


def load_aa_dataset(csv_path: str = r"C:\llm\bench-20-vs-25\datasets\raw\aa.csv") -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    with open(csv_path, encoding="utf-8", newline="") as f:
        for idx, row in enumerate(csv.DictReader(f), start=1):
            items.append({
                "idx": idx,
                "id": str(row.get("question_id") or idx),
                "domain": (row.get("domain") or "").strip(),
                "subtopic": (row.get("subtopic") or "").strip(),
                "question": (row.get("question") or "").strip(),
                "answer": (row.get("answer") or "").strip(),
            })
    return items


def norm_text(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"^(?:final\s+answer|answer)\s*[:：]\s*", "", s, flags=re.I)
    s = re.sub(r"[\s`\"'*.,;:!?()\[\]{}]+", " ", s).strip()
    return s


def extract_final_answer(text: str) -> str:
    if not text or not text.strip():
        return ""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    for ln in reversed(lines):
        m = re.match(r"^(?:\*\*)?(?:FINAL\s+ANSWER|ANSWER)(?:\*\*)?\s*[:：]\s*(.+?)(?:\*\*)?$", ln, re.I)
        if m:
            return m.group(1).strip().strip("`* ")
    return lines[-1].strip().strip("`* ") if lines else ""


def strip_to_clean_candidate(content: str, max_chars: int = 300) -> str:
    """Memory isolation gate: discard ALL reasoning trace and keep ONLY clean final conclusion."""
    ans = extract_final_answer(content)
    if len(ans) > max_chars:
        ans = ans[:max_chars].rstrip() + "..."
    return ans


def grade_aa_rule(response: str, gold: str, timed_out: bool = False, had_error: bool = False) -> Tuple[str, str]:
    if timed_out:
        return "timeout", ""
    if had_error or not response.strip():
        return "error", ""
    ans = extract_final_answer(response)
    if ABSTAIN_RE.search(ans) or (len(response) < 260 and ABSTAIN_RE.search(response)):
        return "abstained", ans
    ng = norm_text(gold)
    na = norm_text(ans)
    nr = norm_text(response)
    if ng and (ng == na or ng in na or (len(ng) >= 5 and ng in nr)):
        return "correct", ans
    # Numeric fallback for short numeric gold answers
    g_nums = re.findall(r"-?\d+(?:\.\d+)?", gold.replace(",", ""))
    a_nums = re.findall(r"-?\d+(?:\.\d+)?", ans.replace(",", ""))
    if g_nums and all(x in a_nums for x in g_nums) and len(ng) <= 24:
        return "correct", ans
    return "wrong", ans


def compute_scores(statuses: List[str]) -> Dict[str, Any]:
    n = max(1, len(statuses))
    counts = {k: statuses.count(k) for k in ("correct", "abstained", "wrong", "timeout", "error")}
    official_omni = round((counts["correct"] - counts["wrong"]) / n * 100.0, 2)
    main_score = round((counts["correct"] - counts["wrong"] - 0.5 * counts["timeout"]) / n * 100.0, 2)
    return {
        "n": len(statuses),
        "counts": counts,
        "accuracy_pct": round(counts["correct"] / n * 100.0, 2),
        "hallucination_pct": round(counts["wrong"] / n * 100.0, 2),
        "abstention_pct": round(counts["abstained"] / n * 100.0, 2),
        "timeout_pct": round(counts["timeout"] / n * 100.0, 2),
        "main_score_with_timeout_penalty": main_score,
        "official_omniscience_index": official_omni,
    }


def call_chat_completion(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    reasoning_effort: Optional[str] = "high",
    temperature: float = 0.2,
    max_tokens: int = 16384,
    timeout_s: int = 1200,
    extra_body: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    if extra_body:
        payload.update(extra_body)

    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    t0 = time.perf_counter()
    timed_out = False
    error = ""
    content = ""
    reasoning_chars = 0
    finish_reason = ""
    usage: Dict[str, Any] = {}

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        rc = msg.get("reasoning_content") or msg.get("reasoning") or ""
        reasoning_chars = len(rc) if isinstance(rc, str) else 0
        finish_reason = str(choice.get("finish_reason") or "")
        usage = data.get("usage") or {}
    except (socket.timeout, TimeoutError) as e:
        timed_out = True
        error = f"timeout: {e}"
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)) or "timed out" in str(e).lower():
            timed_out = True
        error = f"url_error: {e}"
    except Exception as e:
        if "timed out" in str(e).lower():
            timed_out = True
        error = f"{type(e).__name__}: {e}"

    elapsed = round(time.perf_counter() - t0, 2)
    comp_tokens = int(usage.get("completion_tokens") or 0)
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    tok_s = round(comp_tokens / elapsed, 2) if elapsed > 0 and comp_tokens > 0 else 0.0

    return {
        "content": content,
        "reasoning_chars": reasoning_chars,
        "finish_reason": finish_reason,
        "elapsed_s": elapsed,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": comp_tokens,
        "tok_s": tok_s,
        "timed_out": timed_out,
        "error": error,
    }


def build_question_prompt(item: Dict[str, str]) -> str:
    return f"Domain: {item['domain']} / {item['subtopic']}\nQuestion: {item['question']}{FORMAT_INSTRUCTION}"


def build_pass2_prompt(item: Dict[str, str], clean_candidate: str) -> str:
    cand = clean_candidate if clean_candidate else "(No answer was produced in the first attempt.)"
    return (
        f"Original request:\n"
        f"Domain: {item['domain']} / {item['subtopic']}\n"
        f"Question: {item['question']}\n\n"
        f"Candidate answer (reasoning stripped):\n{cand}"
        f"{FORMAT_INSTRUCTION}"
    )


def run_two_pass_question(
    item: Dict[str, str],
    base_url: str,
    api_key: str,
    model: str,
    reasoning_effort: Optional[str] = "high",
    max_tokens: int = 16384,
    timeout_s: int = 1200,
    run_pass2: bool = True,
) -> Dict[str, Any]:
    """Run Pass 1 (fresh) -> strip CoT completely -> Pass 2 (brand-new fresh context)."""
    q_prompt = build_question_prompt(item)
    r1_raw = call_chat_completion(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=PASS1_SYSTEM_PROMPT,
        user_prompt=q_prompt,
        reasoning_effort=reasoning_effort,
        temperature=0.2,
        max_tokens=max_tokens,
        timeout_s=timeout_s,
    )
    r1_status, r1_ans = grade_aa_rule(
        r1_raw["content"], item["answer"], timed_out=r1_raw["timed_out"], had_error=bool(r1_raw["error"])
    )
    clean_candidate = strip_to_clean_candidate(r1_raw["content"]) if not r1_raw["timed_out"] and not r1_raw["error"] else ""

    r2_block: Optional[Dict[str, Any]] = None
    if run_pass2:
        p2_prompt = build_pass2_prompt(item, clean_candidate)
        r2_raw = call_chat_completion(
            base_url=base_url,
            api_key=api_key,
            model=model,
            system_prompt=PASS2_SYSTEM_PROMPT,
            user_prompt=p2_prompt,
            reasoning_effort=reasoning_effort,
            temperature=0.15,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
        )
        r2_status, r2_ans = grade_aa_rule(
            r2_raw["content"], item["answer"], timed_out=r2_raw["timed_out"], had_error=bool(r2_raw["error"])
        )
        r2_block = {
            "status": r2_status,
            "parsed_answer": r2_ans,
            "elapsed_s": r2_raw["elapsed_s"],
            "prompt_tokens": r2_raw["prompt_tokens"],
            "completion_tokens": r2_raw["completion_tokens"],
            "tok_s": r2_raw["tok_s"],
            "reasoning_chars": r2_raw["reasoning_chars"],
            "finish_reason": r2_raw["finish_reason"],
            "timed_out": r2_raw["timed_out"],
            "error": r2_raw["error"],
            "content": r2_raw["content"][:1500],
        }

    return {
        "idx": item["idx"],
        "id": item["id"],
        "domain": item["domain"],
        "subtopic": item["subtopic"],
        "gold": item["answer"],
        "r1": {
            "status": r1_status,
            "parsed_answer": r1_ans,
            "clean_candidate_passed_to_r2": clean_candidate,
            "elapsed_s": r1_raw["elapsed_s"],
            "prompt_tokens": r1_raw["prompt_tokens"],
            "completion_tokens": r1_raw["completion_tokens"],
            "tok_s": r1_raw["tok_s"],
            "reasoning_chars": r1_raw["reasoning_chars"],
            "finish_reason": r1_raw["finish_reason"],
            "timed_out": r1_raw["timed_out"],
            "error": r1_raw["error"],
            "content": r1_raw["content"][:1500],
        },
        "r2": r2_block,
    }
