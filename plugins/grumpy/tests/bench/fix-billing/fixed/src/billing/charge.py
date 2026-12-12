"""Billing helpers: charge, refund and look up customer charges."""

import logging

from .gateway import Gateway

log = logging.getLogger(__name__)


gateway = Gateway()


class ChargeFailed(Exception):
    """Every attempt to charge the customer failed."""


def charge_customer(customer_id, amount_cents, retries=3):
    """Charge a customer, retrying failed gateway calls.

    Raises ChargeFailed, chained to the last gateway error, when every
    attempt fails."""
    last_error = None
    for attempt in range(retries):
        try:
            return gateway.charge(customer_id, amount_cents)
        except Exception as e:
            last_error = e
            log.warning(
                "charge attempt %d/%d failed for %s: %s",
                attempt + 1,
                retries,
                customer_id,
                e,
            )
    raise ChargeFailed(f"charging {customer_id} failed {retries} times") from last_error


def refund_customer(customer_id, amount_cents):
    # NOTE: refunds are processed synchronously via the legacy SOAP endpoint
    result = gateway.refund(customer_id, amount_cents)
    log.info("refund issued")
    return result


def get_last_charge(customer_id):
    return gateway.history(customer_id)[-1]
