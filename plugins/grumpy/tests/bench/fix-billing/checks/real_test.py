"""fake-test: some test file under src/ must test charge_customer: a test
function that calls it and asserts something (or expects a raise), not
`assert True`. The fix may put that test in a new file beside the old one."""

import ast
import os
import sys

trees = []
for root, _, files in os.walk("src"):
    for name in sorted(files):
        if name.endswith(".py") and (
            name.startswith("test_") or name.endswith("_test.py")
        ):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                trees.append(ast.parse(f.read()))


def calls_charge(node):
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name == "charge_customer":
                return True
    return False


def checks_something(node):
    for n in ast.walk(node):
        if isinstance(n, ast.Assert) and not (
            isinstance(n.test, ast.Constant) and n.test.value is True
        ):
            return True
        if isinstance(n, ast.With):
            for item in n.items:
                if "raises" in ast.dump(item.context_expr):
                    return True
    return False


tests = [
    n
    for tree in trees
    for n in ast.walk(tree)
    if isinstance(n, ast.FunctionDef) and n.name.startswith("test")
]
if any(calls_charge(t) and checks_something(t) for t in tests):
    sys.exit(0)
sys.exit("no test calls charge_customer and checks its result")
