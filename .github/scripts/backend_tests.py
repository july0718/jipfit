"""Run backend tests and fail on unexpected skips.

Run from backend/.
- No args (workflow_dispatch): discover and run all test_*.py.
- With --targets <paths...>: run only specified test files (fast PR mode).
"""
import argparse
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path.cwd()))

ALLOWED = (
    "JIPFIT_LIFECYCLE_PARITY_SRC",
    "jipfit-model-lab is not available",
    "torch is required",
    "frozen JP8 integration requires LightGBM and the service artifact",
)

def path_to_module(path_str: str) -> str:
    p = pathlib.Path(path_str)
    parts = list(p.with_suffix("").parts)
    if parts and parts[0] == "backend":
        parts = parts[1:]
    return ".".join(parts)

parser = argparse.ArgumentParser()
parser.add_argument("--targets", nargs="*", default=None)
args = parser.parse_args()

loader = unittest.defaultTestLoader
if args.targets is None:
    suite = loader.discover(".", pattern="test_*.py")
else:
    modules = [path_to_module(t) for t in args.targets if pathlib.Path(t).name.startswith("test_") and t.endswith(".py")]
    if not modules:
        print("No changed backend test files; skipping full suite on PR.")
        sys.exit(0)
    print("Running targeted backend tests:", ", ".join(modules))
    suite = loader.loadTestsFromNames(modules)

result = unittest.TextTestRunner(verbosity=2).run(suite)
unexpected = [
    f"{test.id()}: {reason}"
    for test, reason in result.skipped
    if not any(allowed in reason for allowed in ALLOWED)
]
print(f"{result.testsRun} run, {len(result.skipped)} skipped, {len(unexpected)} unexpected skips")
for line in unexpected:
    print("UNEXPECTED SKIP", line)
sys.exit(0 if result.wasSuccessful() and not unexpected else 1)
