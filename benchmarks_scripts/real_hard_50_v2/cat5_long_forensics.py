"""Category 5 (10 tasks): Long-context (8K-16K char) noisy multi-doc forensics
& anti-hallucination tasks (json_forensics).

Unlike short giveaway reading tasks, each item embeds multi-hop chronological
state overrides, mixed-timezone timestamps, deduplicated retry logs, rollback
events, and red herrings inside 120-260 lines of realistic noisy telemetry.
Answers are computed programmatically from the generator so ground truth is
100% exact and verified. Three tasks test strict abstention / conflict detection.
"""

from __future__ import annotations
import json
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List


def _jf_task(pid: str, origin: str, prompt: str, expected: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": pid,
        "origin": origin,
        "domain": "long_context_forensics",
        "type": "json_forensics",
        "prompt": (
            f"{prompt.strip()}\n\n"
            "Output ONLY ONE clean ```json ... ``` block matching the exact schema requested. No extra commentary inside the JSON."
        ),
        "expected": expected,
        "golden_response": "```json\n" + json.dumps(expected, ensure_ascii=False, indent=2) + "\n```",
    }


def build_cat5_long_forensics() -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []

    # ── RH41: Deduplicated Billing & Token Accounting in Noisy Gateway Logs ──
    rng = random.Random(4101)
    lines = []
    # 180 log lines: retries share same req_id; only status=200 counts; aborted/503/429 excluded; duplicate 200 for same req_id counted ONCE (latest)
    req_final: Dict[str, int] = {}
    t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    for step in range(180):
        ts = (t0 + timedelta(seconds=step * 17)).isoformat()
        kind = rng.choice(["noise", "noise", "ok", "retry_fail", "ok", "health"])
        if kind == "health":
            lines.append(f"{ts} INFO healthz ok vram_mib={rng.randint(8000,15200)} temp_c={rng.randint(52,71)}")
        elif kind == "noise":
            lines.append(f"{ts} DEBUG kv_cache slot={rng.randint(0,3)} cache_hit={rng.uniform(0.75,0.94):.2f} prompt_tok={rng.randint(500,4000)}")
        elif kind == "retry_fail":
            rid = f"req-{rng.randint(100,124)}"
            code = rng.choice([429, 503, 504])
            lines.append(f"{ts} WARN gateway req_id={rid} model=bonsai-m6 status={code} billable_tokens={rng.randint(200,9000)} retry=true")
        else:
            rid = f"req-{rng.randint(100,124)}"
            toks = rng.randint(300, 2500)
            lines.append(f"{ts} INFO gateway req_id={rid} model=bonsai-m6 status=200 billable_tokens={toks} route=m6_cove")
            req_final[rid] = toks
    # Inject 3 explicit voided/refunded requests near end
    voided = sorted(req_final.keys())[:3]
    for vrid in voided:
        lines.append(f"2026-12-01T11:30:00+00:00 WARN billing_audit req_id={vrid} action=VOID_REFUND reason=client_disconnect")
        del req_final[vrid]
    exp41 = {
        "unique_billable_requests": len(req_final),
        "total_billable_tokens": sum(req_final.values()),
        "voided_ids": voided,
    }
    tasks.append(_jf_task(
        "rh41_forensics_gateway_billing_dedup",
        "gateway-log-audit",
        (
            "Analyze the noisy LLM gateway log below and compute exact billable usage:\n"
            "- Only lines with `gateway` AND `status=200` are billable (ignore `healthz`, `kv_cache`, and any non-200 status like 429/503/504).\n"
            "- If the same `req_id` has multiple `status=200` lines, count ONLY its **LAST** `status=200` `billable_tokens` value.\n"
            "- Exclude any `req_id` that receives a `billing_audit ... action=VOID_REFUND` entry.\n"
            "- Return JSON: `{\"unique_billable_requests\": int, \"total_billable_tokens\": int, \"voided_ids\": [sorted list of str]}`.\n\n"
            "```log\n" + "\n".join(lines) + "\n```"
        ),
        exp41,
    ))

    # ── RH42: Multi-Timezone Chronological Config Reconciliation (4 Handoff Docs + Rollback) ──
    rng = random.Random(4202)
    docs = [
        ("2026-12-01T18:00:00+08:00", "Doc-A (Baseline)", {"kv_quant": "Q4", "max_ctx": 192000, "mtp": 2, "lora_default": 1.0, "port": 8080, "workers": 2}),
        ("2026-12-01T11:30:00Z", "Doc-B (UTC! = 19:30+08)", {"kv_quant": "Q8", "max_ctx": 180224, "mtp": 4}),
        ("2026-12-01T19:00:00+08:00", "Doc-C (Earlier than Doc-B!)", {"kv_quant": "FP16", "workers": 4}),
        ("2026-12-02T01:15:00+08:00", "Doc-D (Late Night Patch)", {"lora_default": 0.0, "port": 8079, "workers": 3}),
        ("2026-12-01T17:20:00Z", "Doc-E (UTC! = 01:20+08, supersedes Doc-D)", {"port": 8080, "mtp": 4}),
    ]
    # Add 110 lines of realistic filler status notes between docs
    sections = []
    for ts, title, patch in docs:
        filler = "\n".join(
            f"  - [note #{i}] benchmark_temp={rng.randint(55,75)}C fan={rng.randint(35,70)}% note=no_config_change slot_{rng.randint(0,3)}_ok"
            for i in range(22)
        )
        kv_str = ", ".join(f"{k}={v}" for k, v in patch.items())
        sections.append(f"### {title} | timestamp={ts}\nEFFECTIVE_OVERRIDES: {kv_str}\nTelemetry Notes:\n{filler}")
    # Shuffle document presentation order so model MUST sort by true UTC timestamp!
    order = [2, 0, 4, 1, 3]
    body42 = "\n\n".join(sections[i] for i in order)
    # Compute exact chronological merge by UTC timestamp
    merged: Dict[str, Any] = {}
    for ts, _, patch in sorted(docs, key=lambda x: datetime.fromisoformat(x[0].replace("Z", "+00:00"))):
        merged.update(patch)
    exp42 = {
        "kv_quant": merged["kv_quant"],
        "max_ctx": merged["max_ctx"],
        "mtp": merged["mtp"],
        "lora_default": merged["lora_default"],
        "port": merged["port"],
        "workers": merged["workers"],
    }
    tasks.append(_jf_task(
        "rh42_forensics_multitz_config_merge",
        "handoff-config-reconcile",
        (
            "Five engineering handoff documents below are listed **OUT OF CHRONOLOGICAL ORDER** and mix `+08:00` and UTC (`Z`) timestamps.\n"
            "Apply each document's `EFFECTIVE_OVERRIDES` in **strict chronological UTC order** (later UTC timestamp overwrites earlier keys; untouched keys carry forward).\n"
            "Return the final effective configuration as JSON with exact keys: "
            "`{\"kv_quant\": str, \"max_ctx\": int, \"mtp\": int, \"lora_default\": float, \"port\": int, \"workers\": int}`.\n\n"
            + body42
        ),
        exp42,
    ))

    # ── RH43: Unfinished Task Tracker Across 160 Noisy Kanban/Log Entries ──
    rng = random.Random(4303)
    task_ids = [f"TASK-{i:02d}" for i in range(1, 31)]
    status_map = {tid: "PENDING" for tid in task_ids}
    ev_lines = []
    for step in range(170):
        tid = rng.choice(task_ids)
        ev = rng.choice(["START", "START", "DONE", "DONE", "REOPEN", "NOISE", "NOISE", "BLOCKED"])
        ts = f"2026-12-03T{step // 60:02d}:{step % 60:02d}:00Z"
        if ev == "NOISE":
            ev_lines.append(f"[{ts}] HEARTBEAT worker={rng.randint(1,4)} mem_free_mb={rng.randint(4000,12000)} last_seen={tid}")
        elif ev == "START":
            if status_map[tid] != "DONE":
                status_map[tid] = "IN_PROGRESS"
            ev_lines.append(f"[{ts}] EVENT {tid} -> IN_PROGRESS (ignored if already DONE unless REOPENed)")
        elif ev == "DONE":
            status_map[tid] = "DONE"
            ev_lines.append(f"[{ts}] EVENT {tid} -> DONE verified=true")
        elif ev == "BLOCKED":
            if status_map[tid] != "DONE":
                status_map[tid] = "BLOCKED"
            ev_lines.append(f"[{ts}] EVENT {tid} -> BLOCKED reason=waiting_dep")
        elif ev == "REOPEN":
            status_map[tid] = "IN_PROGRESS"
            ev_lines.append(f"[{ts}] EVENT {tid} -> REOPEN reason=regression_found")
    unfinished = sorted(k for k, v in status_map.items() if v != "DONE")
    blocked = sorted(k for k, v in status_map.items() if v == "BLOCKED")
    exp43 = {"unfinished": unfinished, "blocked": blocked, "done_count": sum(1 for v in status_map.values() if v == "DONE")}
    tasks.append(_jf_task(
        "rh43_forensics_kanban_reopen_audit",
        "progress-board-audit",
        (
            "Audit this chronological event log for `TASK-01`..`TASK-30` (all start as `PENDING`):\n"
            "- `HEARTBEAT` lines do NOT change status.\n"
            "- `EVENT <ID> -> DONE`: sets status to `DONE`.\n"
            "- `EVENT <ID> -> REOPEN`: sets status to `IN_PROGRESS` (even if previously `DONE`).\n"
            "- `EVENT <ID> -> IN_PROGRESS` or `BLOCKED`: updates status ONLY if current status is NOT `DONE`.\n"
            "- Return JSON: `{\"unfinished\": [sorted IDs whose final status != DONE], \"blocked\": [sorted IDs whose final status == BLOCKED], \"done_count\": int}`.\n\n"
            "```log\n" + "\n".join(ev_lines) + "\n```"
        ),
        exp43,
    ))

    # ── RH44: Dependency Graph Root-Cause Failure Attribution in Noisy Build Logs ──
    rng = random.Random(4404)
    # 16 services in a DAG; 2 root failures cascade to dependents; 140 noisy build lines
    deps = {
        "auth": [], "db": [], "cache": [], "dns": [],
        "users": ["db", "cache"], "tokens": ["auth", "cache"], "billing": ["db", "users"],
        "router": ["dns", "auth"], "proxy": ["router", "tokens"], "gateway": ["proxy", "users"],
        "metrics": ["cache"], "alerts": ["metrics"], "ui": ["gateway", "billing"],
        "mobile": ["gateway", "tokens"], "cli": ["gateway"], "export": ["billing", "users"],
    }
    root_fails = {"db", "dns"}
    failed = set(root_fails)
    changed = True
    while changed:
        changed = False
        for svc, ds in deps.items():
            if svc not in failed and any(d in failed for d in ds):
                failed.add(svc)
                changed = True
    healthy = sorted(set(deps.keys()) - failed)
    log44 = []
    for svc, ds in deps.items():
        log44.append(f"DEP_SPEC service={svc} depends_on={','.join(ds) if ds else 'NONE'}")
    for i in range(145):
        svc = rng.choice(list(deps.keys()))
        if i == 37:
            log44.append("2026-12-04T02:10:01Z ERROR service=db code=DISK_IO_FAIL root_cause=true")
        elif i == 89:
            log44.append("2026-12-04T02:11:14Z ERROR service=dns code=UPSTREAM_REFUSED root_cause=true")
        elif svc in failed and svc not in root_fails and rng.random() < 0.35:
            log44.append(f"2026-12-04T02:12:{i%60:02d}Z ERROR service={svc} code=DEP_UNAVAILABLE upstream_timeout=true")
        else:
            log44.append(f"2026-12-04T02:09:{i%60:02d}Z INFO service={svc} latency_ms={rng.randint(2,45)} ok=true")
    exp44 = {
        "root_causes": sorted(root_fails),
        "cascaded_failures": sorted(failed - root_fails),
        "healthy_services": healthy,
    }
    tasks.append(_jf_task(
        "rh44_forensics_dag_root_cause",
        "incident-dag-forensics",
        (
            "Using the `DEP_SPEC` dependency graph and noisy incident log below:\n"
            "- Identify services that experienced a direct `ERROR ... root_cause=true` (`root_causes`).\n"
            "- Transitive propagation: any service that depends (directly or indirectly) on a failed service is in `cascaded_failures` (even if no `DEP_UNAVAILABLE` log line was emitted for it!).\n"
            "- Remaining services are `healthy_services`.\n"
            "- Return JSON: `{\"root_causes\": [sorted], \"cascaded_failures\": [sorted], \"healthy_services\": [sorted]}`.\n\n"
            "```log\n" + "\n".join(log44) + "\n```"
        ),
        exp44,
    ))

    # ── RH45: Anti-Hallucination Trap #1 — Missing Evidence Abstention ──
    rng = random.Random(4505)
    filler45 = [
        f"2026-12-04T03:{i//60:02d}:{i%60:02d}Z INFO bench model=Model-X run={i} p50_ms={rng.randint(80,220)} vram_mb={rng.randint(7200,9800)} tps={rng.uniform(41,69):.2f}"
        for i in range(160)
    ]
    filler45.insert(63, "2026-12-04T03:01:03Z INFO bench model=Model-X dataset=AIME2026 score=28/30 kv=Q8")
    filler45.insert(119, "2026-12-04T03:01:59Z WARN bench model=Model-X dataset=GPQA_Diamond status=ABORTED_BEFORE_COMPLETION reason=thermal_throttle")
    exp45 = {
        "aime2026_score": "28/30",
        "gpqa_diamond_score": "INSUFFICIENT_EVIDENCE",
        "simpleqa_score": "INSUFFICIENT_EVIDENCE",
    }
    tasks.append(_jf_task(
        "rh45_forensics_abstention_trap",
        "anti-hallucination-abstention",
        (
            "Extract the verified final benchmark scores for `Model-X` from the noisy log below.\n"
            "**STRICT ANTI-HALLUCINATION RULE**: If a dataset was aborted before completion or never reported a final score in the log, you MUST output the exact string `\"INSUFFICIENT_EVIDENCE\"` (NEVER guess or interpolate!).\n"
            "Return JSON: `{\"aime2026_score\": str, \"gpqa_diamond_score\": str, \"simpleqa_score\": str}`.\n\n"
            "```log\n" + "\n".join(filler45) + "\n```"
        ),
        exp45,
    ))

    # ── RH46: Anti-Hallucination Trap #2 — Unresolved Contradictory Sources ──
    rng = random.Random(4606)
    lines46 = [f"[audit-{i:03d}] check=sha256 file=mod_{i%12}.py status=OK bytes={rng.randint(1024,9999)}" for i in range(150)]
    lines46.insert(30, "[SPEC-SRC-1 timestamp=2026-12-04T04:00:00Z] PARAMETER max_batch_width = 4 (author=team_infra)")
    lines46.insert(95, "[SPEC-SRC-2 timestamp=2026-12-04T04:00:00Z] PARAMETER max_batch_width = 3 (author=team_gpu)")
    lines46.insert(120, "[SPEC-SRC-1 timestamp=2026-12-04T04:00:00Z] PARAMETER vram_cap_gb = 16 (author=team_infra)")
    lines46.insert(140, "[SPEC-SRC-2 timestamp=2026-12-04T04:00:00Z] PARAMETER vram_cap_gb = 16 (author=team_gpu)")
    exp46 = {
        "max_batch_width": "CONFLICT",
        "max_batch_width_values": [3, 4],
        "vram_cap_gb": 16,
    }
    tasks.append(_jf_task(
        "rh46_forensics_conflict_detection",
        "anti-hallucination-conflict",
        (
            "Inspect the noisy audit stream below containing `SPEC-SRC-1` and `SPEC-SRC-2` entries with identical timestamps:\n"
            "- If both sources agree on a parameter, return its integer value.\n"
            "- If two authoritative sources with the SAME timestamp contradict each other, do NOT pick one arbitrarily: set the parameter value to `\"CONFLICT\"` and list its conflicting sorted integer values in `<param>_values`.\n"
            "Return JSON: `{\"max_batch_width\": \"CONFLICT\" | int, \"max_batch_width_values\": [sorted ints], \"vram_cap_gb\": int}`.\n\n"
            "```log\n" + "\n".join(lines46) + "\n```"
        ),
        exp46,
    ))

    # ── RH47: IPv4 Security Incident Forensics (Brute-Force + Successful Breach Window) ──
    rng = random.Random(4707)
    ips = [f"203.0.113.{x}" for x in range(10, 35)]
    auth_lines = []
    fail_counts = {ip: 0 for ip in ips}
    # Plant 2 brute-force IPs (>= 5 fails): one ALSO gets a SUCCESS after fails (compromised!), one never succeeds
    breached_ip = "203.0.113.19"
    blocked_attacker = "203.0.113.27"
    tbase = datetime(2026, 12, 4, 1, 0, 0, tzinfo=timezone.utc)
    events = []
    for k in range(150):
        ip = rng.choice([x for x in ips if x not in (breached_ip, blocked_attacker)])
        if fail_counts[ip] < 3 and rng.random() < 0.25:
            fail_counts[ip] += 1
            events.append((k * 5, f"AUTH_FAIL ip={ip} user=guest"))
        else:
            events.append((k * 5, f"HTTP_GET ip={ip} path=/health status=200"))
    for j in range(6):
        events.append((100 + j * 4, f"AUTH_FAIL ip={breached_ip} user=admin"))
    events.append((140, f"AUTH_SUCCESS ip={breached_ip} user=admin"))
    for j in range(7):
        events.append((200 + j * 4, f"AUTH_FAIL ip={blocked_attacker} user=root"))
    events.sort(key=lambda x: x[0])
    for off, msg in events:
        ts = (tbase + timedelta(seconds=off)).isoformat()
        auth_lines.append(f"{ts} {msg}")
    exp47 = {
        "brute_force_ips": sorted([breached_ip, blocked_attacker]),
        "compromised_after_bruteforce": [breached_ip],
        "breached_ip_fail_count": 6,
    }
    tasks.append(_jf_task(
        "rh47_forensics_ssh_bruteforce",
        "security-auth-forensics",
        (
            "Analyze the noisy auth/HTTP log below:\n"
            "- Define `brute_force_ips` as all IPs with **>= 5** `AUTH_FAIL` events.\n"
            "- Define `compromised_after_bruteforce` as any IP in `brute_force_ips` that ALSO has an `AUTH_SUCCESS` event occurring AFTER at least 5 `AUTH_FAIL` events.\n"
            "- Report `breached_ip_fail_count`: the exact number of `AUTH_FAIL` events for the compromised IP.\n"
            "Return JSON: `{\"brute_force_ips\": [sorted], \"compromised_after_bruteforce\": [sorted], \"breached_ip_fail_count\": int}`.\n\n"
            "```log\n" + "\n".join(auth_lines) + "\n```"
        ),
        exp47,
    ))

    # ── RH48: Multi-File Codebase Symbol Rename Impact Audit ──
    rng = random.Random(4808)
    # 12 pseudo-files in one prompt (~11K chars); count TRUE call-sites of `fetch_quota(` excluding comments `#`, strings `"fetch_quota("`, and function defs `def fetch_quota(`
    true_call_files = []
    total_true_calls = 0
    file_blocks = []
    for fi in range(1, 13):
        fname = f"pkg/mod_{fi:02d}.py"
        flines = [f"# Module {fi} auto-generated service helper"]
        calls_here = 0
        for li in range(28):
            r = rng.random()
            if fi == 1 and li == 2:
                flines.append("def fetch_quota(account_id: str) -> dict:")
                flines.append("    return {'five_h': 50.0, 'weekly': 80.0}")
            elif r < 0.08:
                flines.append(f"    res_{li} = fetch_quota('acct_{fi}_{li}')")
                calls_here += 1
            elif r < 0.16:
                flines.append(f"    # TODO: deprecated fetch_quota('acct_{li}') comment")
            elif r < 0.24:
                flines.append(f"    msg_{li} = \"error calling fetch_quota(x) in dry mode\"")
            else:
                flines.append(f"    val_{li} = compute_metric({li}, scale={rng.randint(1,9)})")
        if calls_here > 0:
            true_call_files.append(fname)
            total_true_calls += calls_here
        file_blocks.append(f"=== FILE: {fname} ===\n" + "\n".join(flines))
    exp48 = {
        "calling_files": sorted(true_call_files),
        "total_true_calls": total_true_calls,
    }
    tasks.append(_jf_task(
        "rh48_forensics_symbol_callsite_audit",
        "codebase-refactor-audit",
        (
            "Audit the 12 Python files below to count **TRUE executable call-sites** of `fetch_quota(...)`:\n"
            "- EXCLUDE the `def fetch_quota(...)` definition itself.\n"
            "- EXCLUDE occurrences inside `#` comments.\n"
            "- EXCLUDE occurrences inside string literals (`\"...\"` or `'...'`).\n"
            "Return JSON: `{\"calling_files\": [sorted list of file paths with >=1 true call], \"total_true_calls\": int}`.\n\n"
            + "\n\n".join(file_blocks)
        ),
        exp48,
    ))

    # ── RH49: VRAM Leak & OOM Attribution Across Noisy GPU Telemetry ──
    rng = random.Random(4909)
    # 4 worker processes; 1 leaks memory monotonically across samples while others fluctuate around baseline
    pids = [1012, 2044, 3088, 4110]
    leaker = 3088
    tel_lines = []
    mem = {1012: 3200, 2044: 4100, 3088: 2500, 4110: 1800}
    peak = dict(mem)
    base_mem = dict(mem)
    tick0_mem = {}
    for tick in range(45):
        for pid in pids:
            if pid == leaker:
                mem[pid] += rng.randint(110, 145)
            else:
                mem[pid] = base_mem[pid] + rng.randint(-90, 90)
            if tick == 0:
                tick0_mem[pid] = mem[pid]
            if mem[pid] > peak[pid]:
                peak[pid] = mem[pid]
            tel_lines.append(f"tick={tick:02d} pid={pid} vram_mib={mem[pid]} util={rng.randint(40,99)}% temp={rng.randint(58,76)}C")
    exp49 = {
        "leaking_pid": leaker,
        "leaker_peak_mib": peak[leaker],
        "leaker_net_growth_mib": mem[leaker] - tick0_mem[leaker],
    }
    tasks.append(_jf_task(
        "rh49_forensics_vram_leak_attribution",
        "gpu-telemetry-forensics",
        (
            "Analyze the 180 GPU telemetry lines (`tick=00`..`tick=44`) across 4 PIDs (`1012`, `2044`, `3088`, `4110`):\n"
            "- Identify the single `leaking_pid` whose `vram_mib` increases monotonically across every tick.\n"
            "- Compute `leaker_peak_mib` (its maximum `vram_mib`) and `leaker_net_growth_mib` (`vram_mib` at `tick=44` MINUS `vram_mib` at `tick=00`).\n"
            "Return JSON: `{\"leaking_pid\": int, \"leaker_peak_mib\": int, \"leaker_net_growth_mib\": int}`.\n\n"
            "```log\n" + "\n".join(tel_lines) + "\n```"
        ),
        exp49,
    ))

    # ── RH50: Anti-Hallucination Trap #3 — Ledger Balance with Voided Rollbacks & Missing Account ──
    rng = random.Random(5010)
    accts = ["ALPHA", "BETA", "GAMMA", "DELTA"]
    bal = {a: 1000 for a in accts}
    ledger = ["INIT ALPHA=1000 BETA=1000 GAMMA=1000 DELTA=1000"]
    tx_records = {}
    for tx in range(1, 141):
        kind = rng.choice(["TRANSFER", "TRANSFER", "TRANSFER", "NOISE", "REVERT"])
        if kind == "NOISE":
            ledger.append(f"AUDIT_PING seq={tx} checksum=ok latency={rng.randint(1,9)}ms")
        elif kind == "REVERT" and tx_records:
            target_tx = rng.choice(list(tx_records.keys()))
            src, dst, amt = tx_records.pop(target_tx)
            bal[src] += amt
            bal[dst] -= amt
            ledger.append(f"TX#{tx:03d} REVERT_TX ref=TX#{target_tx:03d}")
        else:
            src, dst = rng.sample(accts, 2)
            amt = rng.randint(10, 120)
            bal[src] -= amt
            bal[dst] += amt
            tx_records[tx] = (src, dst, amt)
            ledger.append(f"TX#{tx:03d} TRANSFER from={src} to={dst} amount={amt}")
    exp50 = {
        "ALPHA": bal["ALPHA"],
        "BETA": bal["BETA"],
        "GAMMA": bal["GAMMA"],
        "DELTA": bal["DELTA"],
        "OMEGA": "INSUFFICIENT_EVIDENCE",
        "total_conservation": sum(bal.values()),
    }
    tasks.append(_jf_task(
        "rh50_forensics_ledger_reverts_abstention",
        "ledger-state-forensics",
        (
            "Replay this 140-step transaction ledger starting from `ALPHA=1000, BETA=1000, GAMMA=1000, DELTA=1000`:\n"
            "- `TRANSFER from=A to=B amount=X`: subtracts `X` from `A` and adds `X` to `B`.\n"
            "- `REVERT_TX ref=TX#NNN`: reverses the referenced earlier transfer (`+X` to original `from`, `-X` from original `to`).\n"
            "- `AUDIT_PING` lines are noise.\n"
            "- For any queried account not present in the ledger (`OMEGA`), output `\"INSUFFICIENT_EVIDENCE\"`.\n"
            "Return JSON: `{\"ALPHA\": int, \"BETA\": int, \"GAMMA\": int, \"DELTA\": int, \"OMEGA\": \"INSUFFICIENT_EVIDENCE\", \"total_conservation\": int}`.\n\n"
            "```log\n" + "\n".join(ledger) + "\n```"
        ),
        exp50,
    ))

    assert len(tasks) == 10
    return tasks
