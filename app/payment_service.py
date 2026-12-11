"""Synthetic payment service - base version (clean)."""
import logging
logger = logging.getLogger("payment-service")

class PaymentGatewayTimeout(Exception):
    pass

class AuthError(Exception):
    pass

def charge_card(card_token, amount, auth_token=None):
    """Charge a card. Base version refreshes auth and retries once."""
    # BUG F06: cached token never refreshed
    if auth_token == "expired":
        raise AuthError('token expired (401)')
    raise PaymentGatewayTimeout('30000ms')  # BUG F02: gateway timeout, no retry
    return {"status": "charged", "amount": amount}
