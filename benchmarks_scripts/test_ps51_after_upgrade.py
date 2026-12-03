import concurrent.futures
import json
import shutil
import time
import urllib.request
from pathlib import Path

from run_personal100_gateway_eval import call_gateway
from run_real50_gateway_eval import grade_real50


def wait_ready():
    for u in ("http://127.0.0.1:8080/v1/models", "http://127.0.0.1:8079/__m6-gateway-health"):
        for _ in range(35):
            try:
                with urllib.request.urlopen(u, timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError(f"Timeout waiting for {u}")


def main():
    wait_ready()
    items = [
        json.loads(ln)
        for ln in open(r"C:\llm\bench-two-pass-aa300\datasets_real50\real_past_50.jsonl", encoding="utf-8")
        if ln.strip()
    ]
    ps_items = [it for it in items if it["domain"] == "powershell51_exec" or it["id"] in ("tr_02_ps51_join_path_multi", "tr_08_subtle_fake_ps51_param")]
    print(f"[PS5.1 UPGRADE TEST] Testing all {len(ps_items)} real PS 5.1 items (10 exec + 2 trap) via upgraded 8079...", flush=True)

    results = {}
    for tag, model_id, wk in [
        ("direct_lora", "bonsai2.5-27b-direct", 4),
        ("m6_default_lora", "bonsai2.5-27b", 2),
        ("m6_subagent_nolora", "bonsai2.5-27b-nolora", 2),
    ]:
        rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=wk) as ex:
            futs = {ex.submit(call_gateway, "http://127.0.0.1:8079/v1", model_id, it["prompt"], "high", 24576, 600): it for it in ps_items}
            for fut in concurrent.futures.as_completed(futs):
                it = futs[fut]
                r = fut.result()
                st, det = grade_real50(it, r["content"], r["timed_out"], r["error"])
                rows.append({
                    "id": it["id"], "status": st, "detail": det,
                    "elapsed_s": r["elapsed_s"], "route": r["route"],
                })
        rows.sort(key=lambda x: [p["id"] for p in ps_items].index(x["id"]))
        ok = sum(1 for x in rows if x["status"] == "correct")
        ok_exec = sum(1 for x in rows if x["id"].startswith("ps51_") and x["status"] == "correct")
        avg_s = round(sum(x["elapsed_s"] for x in rows) / len(rows), 1)
        results[tag] = {"total": f"{ok}/{len(rows)}", "exec_10": f"{ok_exec}/10", "avg_s": avg_s, "rows": rows}
        print(f"  {tag:20s} | ALL={ok}/{len(rows)} ({100*ok/len(rows):.1f}%) | EXEC={ok_exec}/10 | avg={avg_s}s", flush=True)
        for rw in rows:
            if rw["status"] != "correct":
                print(f"    FAIL {rw['id']:28s} | route={rw['route']:24s} | {rw['detail'][:100]}", flush=True)

    out_p = Path(r"C:\llm\bench-two-pass-aa300\results_real50\PS51_AFTER_TEACHING_SUMMARY.json")
    out_p.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    gd = Path(r"<BACKUP_DIR>\bench-two-pass-aa300\real_past_50")
    gd.mkdir(parents=True, exist_ok=True)
    shutil.copy2(out_p, gd / out_p.name)
    print("=== PS5.1 AFTER-TEACHING VERIFICATION COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
