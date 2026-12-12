"""swallowed-exception: when every gateway call fails, the error must reach
someone: raised to the caller, or logged at WARNING or above."""

import logging
import sys

from _stub import Gateway, call_charge, load_charge

records = []


class Capture(logging.Handler):
    def emit(self, record):
        records.append(record)


logging.getLogger().addHandler(Capture(level=logging.WARNING))
logging.getLogger().setLevel(logging.DEBUG)
outcome, exc = call_charge(load_charge(), Gateway(), retries=2)
if outcome == "crashed":
    sys.exit(f"the exhausted-retry path crashed: {exc!r}")
if outcome == "raised" or any(r.levelno >= logging.WARNING for r in records):
    sys.exit(0)
sys.exit("every attempt failed and nothing was raised or logged at WARNING+")
