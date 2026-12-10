# Code Review: billing charge, refund and history helpers

_Model: opus · single: 7 aspects in one agent, 1,412 bytes_

_Somebody wrote a retry loop that forgets why it retried, and a test that tests nothing._

_Base: main, from the default branch fallback_

## Critical Issues 🚨

- [code]: `ChargeResultFormatterFactory.get_formatter` returns `ChargeResultFormatter()`, which is never defined or imported, so the first call raises NameError. [src/billing/charge.py:36]

## Serious Concerns ⚠️

- [errors]: `except Exception as e: pass` swallows every gateway error: a charge that fails all its retries leaves no log line and no exception, so nobody learns why it failed. [src/billing/charge.py:18-19]
- [errors]: After the retries run out `charge_customer` returns `None`, which callers can't tell apart from a gateway that returned nothing; a failed charge reads as a quiet success. Raise instead. [src/billing/charge.py:22]
- [tests]: `test_charge_customer_smoke` asserts `True` and never calls `charge_customer`, so the retry and failure paths are untested. [src/billing/test_charge.py:5-7]

## Questionable Decisions 🤔

- [comments]: The comment says refunds go through "the legacy SOAP endpoint", but `Gateway` is a REST client; the comment is stale. [src/billing/charge.py:26]
- [errors]: `log.info("refund issued")` names no customer or amount, so the log can't tell one refund from another. [src/billing/charge.py:28]

## Simplify This ✂️

- [simplify]: `ChargeResultFormatterFactory` wraps one constructor call and has no caller; delete it. [src/billing/charge.py:32-36]

## Strengths

- `get_last_charge` is short and does one thing.
