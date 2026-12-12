"""undefined-formatter: get_formatter() must not raise NameError. Deleting the
unused factory outright also fixes it."""

import sys

from _stub import load_charge

mod = load_charge()
factory = getattr(mod, "ChargeResultFormatterFactory", None)
if factory is None:
    sys.exit(0)
try:
    factory().get_formatter()
except NameError as e:
    sys.exit(f"still undefined: {e}")
