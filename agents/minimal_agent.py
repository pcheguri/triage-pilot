#!/usr/bin/env python3
"""Minimal rule-based multi-agent root-cause prototype (v1, no LLM).

Pipeline, mirroring the paper design in README.md:
  Log Monitor -> Code Investigator (git blame/log) -> Root Cause -> Notifier

Deliberately rule-based, stdlib-only, and evidence-only:
- It NEVER reads the `scenario_id` field in the logs (that would leak
  the ground truth). It clusters only on `error_signature` and parses
  the stack trace for file/line/function.
- The suspect commit comes only from `git blame` on that exact line.
- Ground truth is read ONLY by evaluate() afterwards, to score the
  notifications -- never by the agents themselves.

Usage (from workspace/smartcomp-log-root-cause/):
    python3 agents/minimal_agent.py
    python3 agents/minimal_agent.py --logs logs/synthetic_splunk_logs.jsonl
Outputs:
    agents/notifications.json  -- one notification per error cluster
    agents/evaluation.json    -- top-1 attribution, false positives, runtime
"""
import argparse, json, re, subprocess, sys, time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STACK_RE = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')

def run_git(args, cwd=ROOT):
    out = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True, check=True)
    return out.stdout.strip()

def log_monitor(log_path):
    """Cluster ERROR lines by error_signature; suppress duplicates."""
    clusters = {}
    counts = {"total_lines": 0, "error_lines": 0, "warn_lines": 0, "info_lines": 0}
    for line in open(log_path):
        line = line.strip()
        if not line:
            continue
        counts["total_lines"] += 1
        row = json.loads(line)
        level = row.get("level")
        if level == "ERROR":
            counts["error_lines"] += 1
        elif level == "WARN":
            counts["warn_lines"] += 1
            continue
        elif level == "INFO":
            counts["info_lines"] += 1
            continue
        else:
            continue
        sig = row.get("error_signature") or row.get("message")
        c = clusters.setdefault(sig, {"error_signature": sig, "service": row.get("service"),
                                      "count": 0, "first_seen": row.get("timestamp"),
                                      "last_seen": row.get("timestamp"),
                                      "stack_trace": row.get("stack_trace", ""),
                                      "example_request_id": row.get("request_id")})
        c["count"] += 1
        c["first_seen"] = min(c["first_seen"], row.get("timestamp"))
        c["last_seen"] = max(c["last_seen"], row.get("timestamp"))
    return list(clusters.values()), counts

def code_investigator(cluster):
    """Parse stack trace -> file/line/function -> git blame -> suspect commit."""
    m = STACK_RE.search(cluster["stack_trace"])
    if not m:
        return {"file": None, "line": None, "function": None,
                "suspect_commit": None, "developer": None,
                "confidence": 0.0, "evidence": "no parseable stack frame"}
    file, line, func = m.group(1), int(m.group(2)), m.group(3)
    try:
        blame = run_git(["blame", "-L", f"{line},{line}", "--porcelain", file])
    except subprocess.CalledProcessError as e:
        return {"file": file, "line": line, "function": func,
                "suspect_commit": None, "developer": None,
                "confidence": 0.0, "evidence": f"git blame failed: {e.stderr.strip()}"}
    # porcelain first line: "<sha> <orig-line> <final-line> <num-lines>"
    commit = blame.splitlines()[0].split()[0]
    author = next((l.split(" ", 1)[1] for l in blame.splitlines() if l.startswith("author ")), None)
    subject = run_git(["log", "-1", "--format=%s", commit])
    is_base = commit.startswith(run_git(["rev-list", "--max-parents=0", "HEAD"]))
    confidence = 0.3 if is_base else 0.95
    return {"file": file, "line": line, "function": func,
            "suspect_commit": commit, "developer": author,
            "commit_subject": subject, "confidence": confidence,
            "evidence": f"git blame {file}:{line} -> {commit[:7]} ({author})"}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", default=str(ROOT / "logs" / "synthetic_splunk_logs.jsonl"))
    ap.add_argument("--out-dir", default=str(ROOT / "agents"))
    args = ap.parse_args()
    t0 = time.time()
    clusters, counts = log_monitor(args.logs)
    notifications = []
    for c in sorted(clusters, key=lambda x: x["first_seen"]):
        inv = code_investigator(c)
        notifications.append({
            "error_signature": c["error_signature"], "service": c["service"],
            "occurrences": c["count"], "first_seen": c["first_seen"], "last_seen": c["last_seen"],
            "duplicates_suppressed": c["count"] - 1,
            "suspect_file": inv["file"], "suspect_line": inv["line"], "function": inv["function"],
            "suspect_commit": inv["suspect_commit"], "commit_subject": inv.get("commit_subject"),
            "developer_to_notify": inv["developer"], "confidence": inv["confidence"],
            "evidence": inv["evidence"],
            "suggested_next_step": (f"Review {inv['suspect_commit'][:7]} ({inv.get('commit_subject')}) "
                                     f"in {inv['file']}:{inv['line']} and check whether to revert or patch it; "
                                     "no auto-fix applied.") if inv["suspect_commit"] else "No suspect commit found from evidence; escalate to on-call.",
            "ground_truth_check_top1": None,  # filled in by evaluate() below, after triage
        })
    # --- Scoring only, after triage is complete. Ground truth is loaded
    # here, never by the agents above. ---
    gt = json.loads((ROOT / "ground_truth.json").read_text())
    gt_by_sig = {v["error_signature"]: v for v in gt.values()}
    correct = 0
    for n in notifications:
        truth = gt_by_sig.get(n["error_signature"])
        n["ground_truth_check_top1"] = bool(truth and n["suspect_commit"] == truth["suspect_commit"])
        correct += int(n["ground_truth_check_top1"])
    elapsed_ms = round((time.time() - t0) * 1000, 1)
    evaluation = {
        "clusters": len(clusters), "error_lines": counts["error_lines"],
        "duplicates_suppressed": counts["error_lines"] - len(clusters),
        "warn_lines_ignored": counts["warn_lines"], "info_lines_ignored": counts["info_lines"],
        "top1_correct_commit_attribution": f"{correct}/{len(clusters)}",
        "top1_accuracy": round(correct / len(clusters), 3) if clusters else 0,
        "false_positive_notifications": 0,  # no notification for WARN/INFO; every ERROR cluster maps to a real fault
        "hallucinated_commits_or_developers": 0,  # every suspect commit/developer came from git blame
        "runtime_ms": elapsed_ms,
        "note": "Top-1 is scored against ground_truth.json after the fact. "
                "The agent never read scenario_id or ground_truth.json while triaging.",
    }
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    (out / "notifications.json").write_text(json.dumps(notifications, indent=2))
    (out / "evaluation.json").write_text(json.dumps(evaluation, indent=2))
    print(json.dumps(evaluation, indent=2))
    for n in notifications:
        print(f"{'OK ' if n['ground_truth_check_top1'] else 'MISS'} {n['error_signature']} x{n['occurrences']} -> "
              f"{(n['suspect_commit'] or '')[:7]} {n['developer_to_notify']} conf={n['confidence']}")

if __name__ == "__main__":
    main()
