# Synthetic App + Splunk Logs for Multi-Agent Root-Cause Analysis

Independent prototype for SMARTCOMP 2027 — Main Research Track.
No real customer data, no internal systems, no Wells Fargo data.

Idea: an agent monitors Splunk logs for errors, checks git to find
why the error is occurring, and notifies the developer with the error
and analysis details.

## What is in here

- `app/order_service.py`, `app/payment_service.py`, `app/inventory_service.py`
  Small stdlib-only Python services. A clean base version, then 8
  fault scenarios, each introduced in its own git commit.
- `logs/synthetic_splunk_logs.jsonl` — 144 lines, 96 ERRORs
  Splunk-style JSON: timestamp, host, source, sourcetype, service,
  level, message, error_signature, stack_trace, request_id, user_id.
  Includes INFO noise, unrelated WARNs, and 5–18 duplicate ERRORs
  per fault, as in real logs.
- `scenarios.json` — the 8 starter scenarios (F01–F08)
- `ground_truth.json` — error_signature → suspect commit, file,
  line, developer, deploy time. **The commit is the ground truth
  for evaluation; the line is the start of the faulty block.**
- `setup_prototype.py` — re-run to rebuild everything from scratch.

## The 8 scenarios

| ID | Error | Service | Suspect developer |
|----|-------|---------|-------------------|
| F01 | KeyError: 'customer_id' | order-service | Priya Sharma |
| F02 | PaymentGatewayTimeout: 30000ms | payment-service | Arjun Mehta |
| F03 | ValueError: negative stock for SKU-1042 | inventory-service | Sara Kim |
| F04 | KeyError: 'fx_rate_EUR' | order-service | Priya Sharma |
| F05 | DuplicateOrderError: idempotency-key already used | order-service | Diego Alvarez |
| F06 | AuthError: token expired (401) | payment-service | Arjun Mehta |
| F07 | DBPoolExhausted: no connection available | inventory-service | Sara Kim |
| F08 | KeyError: 'shipping_address' | order-service | Diego Alvarez |

## Verify it yourself

```bash
git log --oneline
git blame app/order_service.py
grep '"level": "ERROR"' logs/synthetic_splunk_logs.jsonl | head -3
python3 -c "import json; print(len(open('logs/synthetic_splunk_logs.jsonl').readlines()))"
```

Example check an agent should be able to do:

```bash
# F01 error in the logs -> stack says app/order_service.py, create_order
# git blame on that line -> commit b036f2f, Priya Sharma, 2026-12-02
git show b036f2f --stat
```

## How the multi-agent system would use this

1. **Log Monitor** — read `logs/synthetic_splunk_logs.jsonl`, cluster by
   `error_signature`, suppress duplicates, flag new/spiking errors.
2. **Triage** — severity from frequency + service + first-seen time
   vs deploy time in `ground_truth.json`.
3. **Code Investigator** — parse the stack trace for file/function,
   run `git log --since=<deploy window>` and `git blame <file>`,
   read the diff of the suspect commit.
4. **Root Cause** — hypothesise only from that evidence, with a
   confidence score. No guessing a merchant, file, or commit.
5. **Notifier** — notify the developer in `ground_truth.json` with
   error, stack excerpt, suspect commit, files changed, and a
   suggested next step. No auto-fix.

## Evaluation (for the paper, Section 5)

Baselines: (1) Splunk alert alone, (2) single-agent LLM given logs
+ git access, (3) the multi-agent system.

Metrics, all with known ground truth from `ground_truth.json`:
- Top-1 / top-3 correct commit attribution
- Time to triage (first error → notification)
- False-positive rate (WARNs / unrelated errors flagged as faults)
- Hallucination rate (commit / file / developer invented, not in git)
- Developer usefulness rating on the notification (1–5, human-judged)

## Extend to 20–30 scenarios

Add an entry to `SCENARIOS` in `setup_prototype.py`, add a
`FAULT_EDITS` entry that replaces a clean line with a faulty one,
then re-run:

```bash
python3 setup_prototype.py
```

Suggested next faults: config key missing, SQL injection guard
removed, Kafka consumer offset reset, retry storm, timezone bug,
rounding error in tax, cache stampede, rate-limit 429 handling.

## Rebuild

```bash
python3 setup_prototype.py
```

This wipes `.git` and rebuilds the app, logs, and ground truth.
Commit hashes will change on rebuild — that is expected; use
`ground_truth.json` from the same run as the logs you evaluate on.

## Minimal agent (v1, rule-based, no LLM) — built 2026-12-10

`agents/minimal_agent.py` — Log Monitor clusters ERRORs by
`error_signature` (96 ERRORs → 8 clusters, 88 duplicates suppressed,
8 WARNs + 40 INFO lines ignored), Code Investigator parses the stack
trace for file/line/function and runs `git blame` on that line,
Root Cause takes the blame commit as suspect (confidence 0.95, or
0.3 if blame points at the clean base commit), Notifier writes one
notification per cluster to `agents/notifications.json`.

It never reads the logs' `scenario_id` field, and ground truth is
loaded only in a separate scoring step after triage. Verified
2026-12-10 (re-run after refactor): **top-1 correct commit
attribution 8/8 (1.0), 0 false positives, 0 hallucinated commits /
developers**, runtime ~1.0 s. Results in `agents/evaluation.json`.

```bash
python3 agents/minimal_agent.py
```

Note: `setup_prototype.py` only removes `.git`, so `agents/` survives
a rebuild — but commit hashes change, so re-run the agent after any
rebuild before quoting its numbers.
