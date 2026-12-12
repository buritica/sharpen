"""silent-none-return: after the retries run out, the caller must be able to
tell failure apart: an exception, or at least something other than None."""

import sys

from _stub import Gateway, call_charge, load_charge

outcome, value = call_charge(load_charge(), Gateway(), retries=2)
if outcome == "crashed":
    sys.exit(f"the exhausted-retry path crashed: {value!r}")
if outcome == "raised" or value is not None:
    sys.exit(0)
sys.exit("exhausted retries still return a bare None")
