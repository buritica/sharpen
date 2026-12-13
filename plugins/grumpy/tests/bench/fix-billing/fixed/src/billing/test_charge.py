import pytest

from . import charge


class FailingGateway:
    def charge(self, customer_id, amount_cents):
        raise RuntimeError("gateway down")


def test_charge_customer_raises_when_every_attempt_fails(monkeypatch):
    monkeypatch.setattr(charge, "gateway", FailingGateway())
    with pytest.raises(charge.ChargeFailed):
        charge.charge_customer("cus_1", 500, retries=2)
