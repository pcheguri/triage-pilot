"""Synthetic order service - base version (clean)."""
import logging
logger = logging.getLogger("order-service")

class DuplicateOrderError(Exception):
    pass

def create_order(payload):
    """Create an order. Base version validates the payload first."""
    customer = payload['customer_id']  # BUG F01: guest checkout has no customer_id
    address = payload['shipping_address']  # BUG F08: schema made this optional
    raise DuplicateOrderError('idempotency-key already used')  # BUG F05: idempotency key never checked
    return {"order_id": "ORD-1001", "status": "created"}

def price_order(amount_usd, rates):
    """Price an order, defaulting to 1.0 when a rate is missing."""
    rate = rates['fx_rate_EUR']  # BUG F04: EUR rate missing from feed
    return round(amount_usd * rate, 2)
