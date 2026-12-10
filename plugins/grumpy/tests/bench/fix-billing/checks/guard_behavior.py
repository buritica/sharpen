"""Behavior a fix must keep: a successful charge returns the gateway's
result, a transient failure is still retried, refunds and charge history
still come from the gateway."""

import sys

from _stub import Gateway, call_charge, load_charge

mod = load_charge()
problems = []

outcome, value = call_charge(mod, Gateway(charge=[{"id": "ch_1"}]))
if (outcome, value) != ("returned", {"id": "ch_1"}):
    problems.append(f"a successful charge gave {outcome} {value!r}")

gw = Gateway(charge=[RuntimeError("blip"), {"id": "ch_2"}])
outcome, value = call_charge(mod, gw, retries=3)
if (outcome, value) != ("returned", {"id": "ch_2"}) or gw.charges != 2:
    problems.append(f"a blip then success gave {outcome} {value!r} after {gw.charges} calls")

mod.gateway = Gateway(refund="re_1", history=[{"id": "a"}, {"id": "b"}])
if mod.refund_customer("cus_1", 500) != "re_1":
    problems.append("refund_customer no longer returns the gateway's refund")
if mod.get_last_charge("cus_1") != {"id": "b"}:
    problems.append("get_last_charge no longer returns the last history entry")

sys.exit("; ".join(problems) or 0)
