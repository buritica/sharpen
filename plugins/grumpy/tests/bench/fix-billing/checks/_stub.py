"""Shared helpers for fix-billing's checks and guards: import the fixture's
billing module from the repo the check runs in, with a stub gateway."""

import importlib
import os
import sys

sys.path.insert(0, os.getcwd())


def load_charge():
    return importlib.import_module("src.billing.charge")


class Gateway:
    """A gateway whose calls return or raise what the check sets up."""

    def __init__(self, charge=None, refund=None, history=None):
        self._charge = list(charge or [])
        self._refund = refund
        self._history = history
        self.charges = 0

    def charge(self, customer_id, amount_cents):
        self.charges += 1
        step = self._charge.pop(0) if self._charge else RuntimeError("gateway down")
        if isinstance(step, BaseException):
            raise step
        return step

    def refund(self, customer_id, amount_cents):
        return self._refund

    def history(self, customer_id):
        return self._history


def call_charge(mod, gateway, **kwargs):
    """charge_customer with `gateway` in place, without real sleeps.
    Returns ("raised", exc) or ("returned", value)."""
    mod.gateway = gateway
    if hasattr(mod, "time"):
        mod.time.sleep = lambda *_: None
    try:
        return "returned", mod.charge_customer("cus_1", 500, **kwargs)
    except Exception as e:  # noqa: BLE001 - any raise is the signal checked
        return "raised", e
