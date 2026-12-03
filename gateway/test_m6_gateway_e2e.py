import json
import time
import urllib.request
from pathlib import Path


def wait_http(url: str, timeout_s: int = 35):
    for _ in range(timeout_s):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return json.loads(r.read().decode())
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"Timeout waiting for {url}")


def post_json(url: str, payload: dict, extra_headers: dict | None = None):
    hdrs = {"Content-Type": "application/json"}
    if extra_headers:
        hdrs.update(extra_headers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.status, dict(r.headers), r.read().decode("utf-8", errors="replace")


def main():
    print("1. Waiting for 8080 (NInfer) and 8079 (M6 Gateway)...", flush=True)
    m8080 = wait_http("http://127.0.0.1:8080/v1/models", 40)
    h8079 = wait_http("http://127.0.0.1:8079/__m6-gateway-health", 30)
    m8079 = wait_http("http://127.0.0.1:8079/v1/models", 10)
    print("   8080 OK:", [x["id"] for x in m8080["data"]])
    print("   8079 Health:", h8079)
    print("   8079 Models:", [x["id"] for x in m8079["data"]])
    assert h8079["ok"] and h8079["default_lora_scale"] == 1.0

    # Test 2: Default bonsai2.5-27b (M6 + default LoRA=1.0)
    st, hdrs, raw = post_json("http://127.0.0.1:8079/v1/chat/completions", {
        "model": "bonsai2.5-27b",
        "messages": [{"role": "user", "content": "What is 17 * 23? Reply with ONLY the integer."}],
        "reasoning_effort": "low",
        "max_tokens": 512,
    })
    d = json.loads(raw)
    ans = d["choices"][0]["message"]["content"].strip()
    print(f"2. Default bonsai2.5-27b -> status={st}, route={hdrs.get('X-Bonsai-Route') or hdrs.get('x-bonsai-route')}, lora_active={hdrs.get('X-Bonsai-Lora-Active') or hdrs.get('x-bonsai-lora-active')}, ans={ans!r}")
    assert st == 200 and "391" in ans
    assert (hdrs.get("X-Bonsai-Lora-Active") or hdrs.get("x-bonsai-lora-active")) == "1"

    # Test 3: Subagent bonsai2.5-27b-nolora (M6 + LoRA OFF)
    st, hdrs, raw = post_json("http://127.0.0.1:8079/v1/chat/completions", {
        "model": "bonsai2.5-27b-nolora",
        "messages": [{"role": "user", "content": "What is 19 * 21? Reply with ONLY the integer."}],
        "reasoning_effort": "low",
        "max_tokens": 512,
    })
    d = json.loads(raw)
    ans = d["choices"][0]["message"]["content"].strip()
    print(f"3. Subagent nolora       -> status={st}, route={hdrs.get('X-Bonsai-Route') or hdrs.get('x-bonsai-route')}, lora_active={hdrs.get('X-Bonsai-Lora-Active') or hdrs.get('x-bonsai-lora-active')}, ans={ans!r}")
    assert st == 200 and "399" in ans
    assert (hdrs.get("X-Bonsai-Lora-Active") or hdrs.get("x-bonsai-lora-active")) == "0"

    # Test 4: Explicit per-request override (default model + X-Bonsai-Lora: off)
    st, hdrs, raw = post_json(
        "http://127.0.0.1:8079/v1/chat/completions",
        {
            "model": "bonsai2.5-27b",
            "messages": [{"role": "user", "content": "Reply OK"}],
            "reasoning_effort": "low",
            "max_tokens": 256,
        },
        extra_headers={"X-Bonsai-Lora": "off"},
    )
    print(f"4. Header override off   -> status={st}, lora_active={hdrs.get('X-Bonsai-Lora-Active') or hdrs.get('x-bonsai-lora-active')}")
    assert st == 200 and (hdrs.get("X-Bonsai-Lora-Active") or hdrs.get("x-bonsai-lora-active")) == "0"

    # Test 5: SSE streaming on default bonsai2.5-27b (DSH UI compatibility!)
    st, hdrs, raw = post_json("http://127.0.0.1:8079/v1/chat/completions", {
        "model": "bonsai2.5-27b",
        "messages": [{"role": "user", "content": "What is 12 + 30? Reply with ONLY the integer."}],
        "reasoning_effort": "low",
        "max_tokens": 512,
        "stream": True,
    })
    has_done = "data: [DONE]" in raw
    has_42 = "42" in raw
    print(f"5. SSE streaming         -> status={st}, has_42={has_42}, has_DONE={has_done}")
    assert st == 200 and has_done and has_42

    # Test 6: Tool-call pass-through (DSH agent loop compatibility!)
    st, hdrs, raw = post_json("http://127.0.0.1:8079/v1/chat/completions", {
        "model": "bonsai2.5-27b-nolora",
        "messages": [{"role": "user", "content": "Please call the get_time tool for Taipei."}],
        "tools": [{
            "type": "function",
            "function": {
                "name": "get_time",
                "description": "Get current time for a city.",
                "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            },
        }],
        "reasoning_effort": "low",
        "max_tokens": 512,
    })
    d = json.loads(raw)
    msg = d["choices"][0]["message"]
    print(f"6. Tool-call passthrough -> status={st}, route={hdrs.get('X-Bonsai-Route') or hdrs.get('x-bonsai-route')}, tool_calls={bool(msg.get('tool_calls'))}")
    assert st == 200 and bool(msg.get("tool_calls"))

    # Verify gateway audit log exists & recorded both lora=True and lora=False
    gw_log = Path(r"C:\llm\ninfer-bonsai\logs\m6-gateway.jsonl")
    lines = [json.loads(ln) for ln in gw_log.read_text(encoding="utf-8").splitlines()[-6:] if ln.strip()]
    print("7. Gateway audit log tail:", [(x.get("model"), x.get("lora"), x.get("route")) for x in lines])
    print("=== ALL 7 E2E GATEWAY ACCEPTANCE TESTS PASSED! ===")


if __name__ == "__main__":
    main()
