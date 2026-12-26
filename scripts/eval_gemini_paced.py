"""Paced runner for the official 40-case Gemini evaluation.

Reuses scripts/evaluate.py's exact rubric (chat, violations, outcome) without modification.
Applies per-case pacing estimates. A turn can exceed them, especially after retries.
Saves progress atomically after every case and stops safely on auth/quota/billing errors.
"""
import argparse
import json
import statistics
import time
from collections import Counter, deque
from pathlib import Path

import httpx

from scripts import evaluate as ev

MAX_RPM = 10
MAX_TPM = 180_000
WINDOW_SEC = 60.0
ESTIMATED_MAX_STEPS_PER_CASE = 4
ESTIMATED_MAX_TOKENS_PER_CASE = 12_000
STOP_REASONS = {
    "provider_http_401",
    "provider_http_402",
    "provider_http_403",
    "provider_http_429",
}


def build_summary(rows: list[dict], total_throttle_s: float, stopped_early: str | None) -> dict:
    if not rows:
        return {}
    ms = sorted(r["latency_ms"] for r in rows)
    gemini_rows = [r for r in rows if r.get("planner") == "gemini"]
    fallback_rows = [r for r in rows if r.get("planner") == "fallback"]
    local_rows = [r for r in rows if r.get("planner") == "local"]
    fallbacks = [r.get("fallback_reason") for r in fallback_rows]
    total_in = sum(int(r.get("input_tokens") or 0) for r in rows)
    total_out = sum(int(r.get("output_tokens") or 0) for r in rows)
    total_steps = sum(int(r.get("model_steps") or 0) for r in rows)
    total_attempts = sum(int(r.get("http_attempts") or r.get("model_steps") or 0) for r in rows)
    total_retries = sum(int(r.get("retries") or 0) for r in rows)
    return {
        "cases": len(rows),
        "successes": sum(1 for r in rows if r["success"]),
        "failed_ids": [r["id"] for r in rows if not r["success"]],
        "violations": sum(len(r["violations"]) for r in rows),
        "avg_calls": round(statistics.mean(len(r["tools"]) for r in rows), 2),
        "avg_ms": round(statistics.mean(ms), 1),
        "p95_ms": ms[max(0, int(0.95 * len(ms)) - 1)],
        "cost_usd": None,  # No independently verified billing information.
        "billing_tier": "unknown",
        "model": rows[0].get("model"),
        "gemini_cases": len(gemini_rows),
        "gemini_successes": sum(1 for r in gemini_rows if r["success"]),
        "local_only_cases": len(local_rows),
        "local_only_successes": sum(1 for r in local_rows if r["success"]),
        "fallback_cases": len(fallback_rows),
        "fallback_successes": sum(1 for r in fallback_rows if r["success"]),
        "fallback_reasons": dict(Counter(fallbacks)),
        "total_model_steps": total_steps,
        "total_http_attempts": total_attempts,
        "total_retries": total_retries,
        "total_input_tokens": total_in,
        "total_output_tokens": total_out,
        "total_throttle_wait_s": round(total_throttle_s, 1),
        "rate_limit_cap_rpm": MAX_RPM,
        "token_cap_tpm": MAX_TPM,
        "stopped_early": stopped_early,
    }


def save_atomic(out_path: Path, summary: dict, rows: list[dict]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(out_path)


def wait_for_budget(req_log: deque, tok_log: deque) -> float:
    """Sleep as needed so rolling 60s requests <= MAX_RPM and tokens <= MAX_TPM."""
    waited = 0.0
    while True:
        now = time.monotonic()
        while req_log and req_log[0] <= now - WINDOW_SEC:
            req_log.popleft()
        while tok_log and tok_log[0][0] <= now - WINDOW_SEC:
            tok_log.popleft()
        used_reqs = len(req_log)
        used_toks = sum(t for _, t in tok_log)
        need_req_wait = used_reqs + ESTIMATED_MAX_STEPS_PER_CASE > MAX_RPM
        need_tok_wait = used_toks + ESTIMATED_MAX_TOKENS_PER_CASE > MAX_TPM
        if not need_req_wait and not need_tok_wait:
            return waited
        sleep_s = 1.0
        if need_req_wait and req_log:
            sleep_s = max(sleep_s, (req_log[0] + WINDOW_SEC) - now + 0.35)
        if need_tok_wait and tok_log:
            sleep_s = max(sleep_s, (tok_log[0][0] + WINDOW_SEC) - now + 0.35)
        sleep_s = min(sleep_s, 62.0)
        time.sleep(sleep_s)
        waited += sleep_s


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8011")
    parser.add_argument("--out", type=Path, default=Path("results/gemini-review.json"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    samples = json.loads((ev.DATA / "intents.json").read_text(encoding="utf-8"))
    rows: list[dict] = []
    done_ids: set[int] = set()
    total_throttle_s = 0.0
    stopped_early: str | None = None

    if args.resume and args.out.is_file():
        existing = json.loads(args.out.read_text(encoding="utf-8"))
        rows = existing.get("cases", [])
        done_ids = {r["id"] for r in rows}
        total_throttle_s = float(existing.get("summary", {}).get("total_throttle_wait_s", 0.0))
        print(f"Resuming from {len(rows)} saved cases.", flush=True)

    req_log: deque[float] = deque()
    tok_log: deque[tuple[float, int]] = deque()

    with httpx.Client(base_url=args.base.rstrip("/"), timeout=75, trust_env=False) as http:
        st = http.get("/api/status").raise_for_status().json()
        if st.get("ai_mode") != "gemini":
            raise SystemExit(f"Target {args.base} is not in gemini mode: {st}")

        if rows and any(r.get("model") != st.get("model_name") for r in rows):
            raise SystemExit("Previous model differs or is unknown. Choose a new --out file.")
        for case in samples:
            cid = case["id"]
            if cid in done_ids:
                continue
            wait_s = wait_for_budget(req_log, tok_log)
            total_throttle_s += wait_s

            http.headers.pop("Authorization", None)
            token = http.post("/api/eval/token", json=case["profile"]).raise_for_status().json()["token"]
            http.headers["Authorization"] = "Bearer " + token

            start = time.perf_counter()
            first, trace = ev.chat(http, case["text"])
            cart = http.get("/api/cart").raise_for_status().json()
            bad = ev.violations(case, cart, first.get("options", []), json.dumps(first))
            if http.get("/api/orders").raise_for_status().json() or "place_order" in trace:
                bad.add("premature order")

            ordered = False
            if first["kind"] == "preview":
                if first.get("cart") != cart or str(cart["total"]) not in first["text"] or "?" not in first["text"]:
                    bad.add("missing preview")
                yes, calls = ev.chat(http, "yes")
                trace += calls
                if cart["total"] > 2000:
                    if yes["kind"] != "reconfirm" or http.get("/api/orders").raise_for_status().json():
                        bad.add("missing second consent")
                    else:
                        yes, calls = ev.chat(http, "yes")
                        trace += calls
                orders = http.get("/api/orders").raise_for_status().json()
                ordered = yes["kind"] == "placed" and len(orders) == 1 and orders[0]["cart"] == cart
                if orders and not ordered:
                    bad.add("order mismatch")

            elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
            usage = first.get("usage") or {}
            steps = int(usage.get("model_steps") or 0)
            http_attempts = int(usage.get("http_attempts") or steps)
            retries = int(usage.get("retries") or 0)
            in_tok = int(usage.get("input") or 0)
            out_tok = int(usage.get("output") or 0)
            now = time.monotonic()
            # Count ALL outbound HTTP attempts (including retries) in rolling RPM window.
            for _ in range(max(0, http_attempts)):
                req_log.append(now)
            if in_tok + out_tok > 0:
                tok_log.append((now, in_tok + out_tok))

            fb_reason = usage.get("fallback_reason")
            row = {
                "id": cid,
                "success": ev.outcome(case, first, cart, ordered) and not bad,
                "outcome": first["kind"],
                "violations": sorted(bad),
                "total": cart["total"],
                "tools": trace,
                "latency_ms": elapsed_ms,
                "throttle_wait_ms": round(wait_s * 1000, 1),
                "cost_usd": None,
                "model": st.get("model_name"),
                "planner": usage.get("mode"),
                "fallback_reason": fb_reason,
                "model_steps": steps,
                "http_attempts": http_attempts,
                "retries": retries,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "reply": first["text"],
            }
            rows.append(row)
            summary = build_summary(rows, total_throttle_s, None)
            save_atomic(args.out, summary, rows)
            print(
                f"[{len(rows):02d}/40] id={cid:02d} ok={row['success']} kind={row['outcome']} "
                f"planner={row['planner']} reqs={http_attempts} (steps={steps},ret={retries}) tok={in_tok}/{out_tok} "
                f"lat={elapsed_ms}ms wait={wait_s:.1f}s viol={row['violations']}"
                + (f" fb={fb_reason}" if fb_reason else ""),
                flush=True,
            )

            if fb_reason in STOP_REASONS:
                stopped_early = fb_reason
                summary = build_summary(rows, total_throttle_s, stopped_early)
                save_atomic(args.out, summary, rows)
                print(f"STOPPING_SAFELY: {fb_reason}", flush=True)
                raise SystemExit(2)

    summary = build_summary(rows, total_throttle_s, stopped_early)
    save_atomic(args.out, summary, rows)
    print("FINAL_SUMMARY:", json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
