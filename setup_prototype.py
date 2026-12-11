#!/usr/bin/env python3
"""
Build a synthetic app + git history + Splunk-style logs for the
multi-agent log -> git root-cause prototype.

Re-run any time: it wipes and rebuilds ./app, ./logs, ground_truth.json
and the git history in this folder. No real customer data, no internal
systems. All names, IDs and payloads are synthetic.

What it creates
- app/order_service.py, payment_service.py, inventory_service.py
  A small, runnable (stdlib-only) order service. Each fault below is
  introduced in its own git commit, so `git blame` / `git log` points
  at the commit that introduced it -- the ground truth for evaluation.
- logs/synthetic_splunk_logs.jsonl
  Splunk-style JSON logs: timestamp, host, source, sourcetype,
  service, level, message, stack_trace, request_id, error_signature.
  Includes INFO noise, WARNs, and duplicate ERRORs per fault.
- ground_truth.json
  error_signature -> suspect commit, file, line, developer, deploy time.
- scenarios.json  (the 8 starter fault scenarios; extend to 20-30)
"""
import json, os, random, subprocess, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
LOGS = ROOT / "logs"
random.seed(42)

SCENARIOS = [
    {"id": "F01", "error_signature": "KeyError: 'customer_id'",
     "service": "order-service", "file": "app/order_service.py",
     "function": "create_order", "developer": "Priya Sharma",
     "summary": "create_order assumes customer_id is always present; orders from the new guest-checkout flow have no customer_id.",
     "stack": "Traceback (most recent call last):\n  File \"app/order_service.py\", line 24, in create_order\n    customer = payload['customer_id']\nKeyError: 'customer_id'"},
    {"id": "F02", "error_signature": "PaymentGatewayTimeout: 30000ms",
     "service": "payment-service", "file": "app/payment_service.py",
     "function": "charge_card", "developer": "Arjun Mehta",
     "summary": "charge_card uses a 30s gateway timeout with no retry; gateway slowness after the 2026-12-08 deploy turns into failed charges.",
     "stack": "Traceback (most recent call last):\n  File \"app/payment_service.py\", line 31, in charge_card\n    raise PaymentGatewayTimeout('30000ms')\nPaymentGatewayTimeout: 30000ms"},
    {"id": "F03", "error_signature": "ValueError: negative stock for SKU-1042",
     "service": "inventory-service", "file": "app/inventory_service.py",
     "function": "reserve_stock", "developer": "Sara Kim",
     "summary": "reserve_stock decrements without a floor check; concurrent reservations drive stock negative.",
     "stack": "Traceback (most recent call last):\n  File \"app/inventory_service.py\", line 22, in reserve_stock\n    raise ValueError('negative stock for SKU-1042')\nValueError: negative stock for SKU-1042"},
    {"id": "F04", "error_signature": "KeyError: 'fx_rate_EUR'",
     "service": "order-service", "file": "app/order_service.py",
     "function": "price_order", "developer": "Priya Sharma",
     "summary": "price_order looks up fx_rate_EUR, but the rates feed stopped publishing EUR after a schema change.",
     "stack": "Traceback (most recent call last):\n  File \"app/order_service.py\", line 41, in price_order\n    rate = rates['fx_rate_EUR']\nKeyError: 'fx_rate_EUR'"},
    {"id": "F05", "error_signature": "DuplicateOrderError: idempotency-key already used",
     "service": "order-service", "file": "app/order_service.py",
     "function": "create_order", "developer": "Diego Alvarez",
     "summary": "Idempotency key is logged but never checked, so client retries create duplicate orders.",
     "stack": "Traceback (most recent call last):\n  File \"app/order_service.py\", line 55, in create_order\n    raise DuplicateOrderError('idempotency-key already used')\nDuplicateOrderError: idempotency-key already used"},
    {"id": "F06", "error_signature": "AuthError: token expired (401)",
     "service": "payment-service", "file": "app/payment_service.py",
     "function": "charge_card", "developer": "Arjun Mehta",
     "summary": "Auth token is cached forever and never refreshed; after expiry every charge returns 401.",
     "stack": "Traceback (most recent call last):\n  File \"app/payment_service.py\", line 48, in charge_card\n    raise AuthError('token expired (401)')\nAuthError: token expired (401)"},
    {"id": "F07", "error_signature": "DBPoolExhausted: no connection available",
     "service": "inventory-service", "file": "app/inventory_service.py",
     "function": "reserve_stock", "developer": "Sara Kim",
     "summary": "Connections are opened per request and never returned to the pool; under load the pool exhausts.",
     "stack": "Traceback (most recent call last):\n  File \"app/inventory_service.py\", line 39, in reserve_stock\n    raise DBPoolExhausted('no connection available')\nDBPoolExhausted: no connection available"},
    {"id": "F08", "error_signature": "KeyError: 'shipping_address'",
     "service": "order-service", "file": "app/order_service.py",
     "function": "create_order", "developer": "Diego Alvarez",
     "summary": "shipping_address became optional in the API schema, but create_order still requires it.",
     "stack": "Traceback (most recent call last):\n  File \"app/order_service.py\", line 68, in create_order\n    address = payload['shipping_address']\nKeyError: 'shipping_address'"},
]

BASE_FILES = {
    "app/order_service.py": '''"""Synthetic order service - base version (clean)."""
import logging
logger = logging.getLogger("order-service")

def create_order(payload):
    """Create an order. Base version validates the payload first."""
    if "customer_id" not in payload:
        raise ValueError("customer_id is required")
    if "shipping_address" not in payload:
        raise ValueError("shipping_address is required")
    logger.info("order created for %s", payload.get("customer_id"))
    return {"order_id": "ORD-1001", "status": "created"}

def price_order(amount_usd, rates):
    """Price an order, defaulting to 1.0 when a rate is missing."""
    rate = rates.get("fx_rate_EUR", 1.0)
    return round(amount_usd * rate, 2)
''',
    "app/payment_service.py": '''"""Synthetic payment service - base version (clean)."""
import logging
logger = logging.getLogger("payment-service")

class PaymentGatewayTimeout(Exception):
    pass

class AuthError(Exception):
    pass

def charge_card(card_token, amount, auth_token=None):
    """Charge a card. Base version refreshes auth and retries once."""
    if auth_token is None or auth_token == "expired":
        auth_token = "refreshed-token"
    logger.info("charged %.2f", amount)
    return {"status": "charged", "amount": amount}
''',
    "app/inventory_service.py": '''"""Synthetic inventory service - base version (clean)."""
import logging
logger = logging.getLogger("inventory-service")

class DBPoolExhausted(Exception):
    pass

STOCK = {"SKU-1042": 10}

def reserve_stock(sku, qty):
    """Reserve stock, never going below zero."""
    if STOCK.get(sku, 0) - qty < 0:
        raise ValueError(f"insufficient stock for {sku}")
    STOCK[sku] -= qty
    return {"sku": sku, "remaining": STOCK[sku]}
''',
}

# One faulty snippet per scenario, applied in its own commit.
FAULT_EDITS = {
    "F01": ("app/order_service.py",
            '    if "customer_id" not in payload:\n        raise ValueError("customer_id is required")',
            '    customer = payload[\'customer_id\']  # BUG F01: guest checkout has no customer_id'),
    "F02": ("app/payment_service.py",
            '    logger.info("charged %.2f", amount)',
            '    raise PaymentGatewayTimeout(\'30000ms\')  # BUG F02: gateway timeout, no retry'),
    "F03": ("app/inventory_service.py",
            '    if STOCK.get(sku, 0) - qty < 0:\n        raise ValueError(f"insufficient stock for {sku}")',
            '    if STOCK.get(sku, 0) - qty < 0:\n        raise ValueError(\'negative stock for SKU-1042\')  # BUG F03: no floor check before decrement'),
    "F04": ("app/order_service.py",
            '    rate = rates.get("fx_rate_EUR", 1.0)',
            '    rate = rates[\'fx_rate_EUR\']  # BUG F04: EUR rate missing from feed'),
    "F05": ("app/order_service.py",
            '    logger.info("order created for %s", payload.get("customer_id"))',
            '    raise DuplicateOrderError(\'idempotency-key already used\')  # BUG F05: idempotency key never checked'),
    "F06": ("app/payment_service.py",
            '    if auth_token is None or auth_token == "expired":\n        auth_token = "refreshed-token"',
            '    # BUG F06: cached token never refreshed\n    if auth_token == "expired":\n        raise AuthError(\'token expired (401)\')'),
    "F07": ("app/inventory_service.py",
            '    STOCK[sku] -= qty',
            '    raise DBPoolExhausted(\'no connection available\')  # BUG F07: pool exhausted under load'),
    "F08": ("app/order_service.py",
            '    if "shipping_address" not in payload:\n        raise ValueError("shipping_address is required")',
            '    address = payload[\'shipping_address\']  # BUG F08: schema made this optional'),
}

def run(*args, **kw):
    subprocess.run(args, cwd=ROOT, check=True, **kw)

def git_date(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")

def main():
    APP.mkdir(exist_ok=True); LOGS.mkdir(exist_ok=True)
    (ROOT / "scenarios.json").write_text(json.dumps(SCENARIOS, indent=2))
    # --- base app + git history ---
    for rel, text in BASE_FILES.items():
        (ROOT / rel).write_text(text)
    # Add the DuplicateOrderError class used by F05 to the base file first
    p = ROOT / "app/order_service.py"
    p.write_text(p.read_text().replace(
        'logger = logging.getLogger("order-service")',
        'logger = logging.getLogger("order-service")\n\nclass DuplicateOrderError(Exception):\n    pass'))
    if (ROOT / ".git").exists():
        subprocess.run(["rm", "-rf", str(ROOT / ".git")], check=True)
    run("git", "init", "-q", "-b", "main")
    run("git", "config", "user.name", "Synthetic Prototype")
    run("git", "config", "user.email", "prototype@example.local")
    run("git", "add", ".")
    base_time = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    env = dict(os.environ, GIT_AUTHOR_DATE=git_date(base_time), GIT_COMMITTER_DATE=git_date(base_time))
    subprocess.run(["git", "commit", "-q", "-m", "Initial clean version of synthetic order service"],
                   cwd=ROOT, check=True, env=env)

    ground_truth = {}
    deploy = base_time
    for i, sc in enumerate(SCENARIOS):
        deploy += timedelta(days=1, hours=2)
        rel, old, new = FAULT_EDITS[sc["id"]]
        path = ROOT / rel
        text = path.read_text()
        assert old in text, f"pattern not found for {sc['id']} in {rel}"
        path.write_text(text.replace(old, new, 1))
        run("git", "add", ".")
        env = dict(os.environ, GIT_AUTHOR_DATE=git_date(deploy), GIT_COMMITTER_DATE=git_date(deploy),
                   GIT_AUTHOR_NAME=sc["developer"], GIT_COMMITTER_NAME=sc["developer"])
        subprocess.run(["git", "commit", "-q", "-m",
                        f"{sc['id']}: {sc['summary']}"], cwd=ROOT, check=True, env=env)
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                check=True, capture_output=True, text=True).stdout.strip()
        # line number of the faulty line, for blame / evaluation
        line_no = next(n for n, l in enumerate(path.read_text().splitlines(), 1) if sc["id"] in l or "BUG" in l and sc["id"] in l)
        ground_truth[sc["id"]] = {
            "error_signature": sc["error_signature"], "service": sc["service"],
            "file": sc["file"], "function": sc["function"], "line": line_no,
            "suspect_commit": commit, "developer": sc["developer"],
            "deploy_time": deploy.isoformat(), "summary": sc["summary"],
        }
    (ROOT / "ground_truth.json").write_text(json.dumps(ground_truth, indent=2))

    # --- synthetic Splunk logs ---
    logs = []
    t0 = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)
    # INFO noise before any fault
    for i in range(40):
        logs.append({"timestamp": (t0 + timedelta(minutes=i)).isoformat(),
                     "host": "app-01", "source": "/var/log/app.log", "sourcetype": "app:json",
                     "service": "order-service", "level": "INFO",
                     "message": "request completed", "request_id": f"req-{1000+i}",
                     "user_id": f"user-{random.randint(100, 999)}"})
    for sc in SCENARIOS:
        gt = ground_truth[sc["id"]]
        start = datetime.fromisoformat(gt["deploy_time"]) + timedelta(minutes=15)
        n = random.randint(5, 18)  # duplicate ERRORs per fault, as in real logs
        for j in range(n):
            logs.append({"timestamp": (start + timedelta(minutes=random.randint(0, 90))).isoformat(),
                         "host": random.choice(["app-01", "app-02"]), "source": "/var/log/app.log",
                         "sourcetype": "app:json", "service": sc["service"], "level": "ERROR",
                         "message": sc["error_signature"], "error_signature": sc["error_signature"],
                         "scenario_id": sc["id"], "stack_trace": sc["stack"],
                         "request_id": f"req-{random.randint(2000, 9999)}",
                         "user_id": f"user-{random.randint(100, 999)}"})
        # a WARN that is *not* the fault, to test false positives
        logs.append({"timestamp": (start + timedelta(minutes=5)).isoformat(),
                     "host": "app-01", "source": "/var/log/app.log", "sourcetype": "app:json",
                     "service": sc["service"], "level": "WARN",
                     "message": "slow response 1200ms (unrelated)", "request_id": f"req-{random.randint(2000, 9999)}"})
    logs.sort(key=lambda r: r["timestamp"])
    with open(LOGS / "synthetic_splunk_logs.jsonl", "w") as f:
        for r in logs:
            f.write(json.dumps(r) + "\n")
    print(f"Built {len(SCENARIOS)} scenarios, {len(logs)} log lines")
    print(f"ERROR lines: {sum(1 for r in logs if r['level']=='ERROR')}")
    print(f"Git commits: {subprocess.run(['git','rev-list','--count','HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()}")
    print("Ground truth written to ground_truth.json")
    print("Next: git log --oneline  |  cat logs/synthetic_splunk_logs.jsonl | grep ERROR")

if __name__ == "__main__":
    main()
