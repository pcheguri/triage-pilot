"""Synthetic inventory service - base version (clean)."""
import logging
logger = logging.getLogger("inventory-service")

class DBPoolExhausted(Exception):
    pass

STOCK = {"SKU-1042": 10}

def reserve_stock(sku, qty):
    """Reserve stock, never going below zero."""
    if STOCK.get(sku, 0) - qty < 0:
        raise ValueError('negative stock for SKU-1042')  # BUG F03: no floor check before decrement
    raise DBPoolExhausted('no connection available')  # BUG F07: pool exhausted under load
    return {"sku": sku, "remaining": STOCK[sku]}
