"""Run every backend test and fail on a skip CI should never see.

Run from backend/. The tests skip themselves when a package or the test PostgreSQL is missing, and unittest
counts a skip as success, so a missing install would pass silently. CI installs requirements.txt and starts
PostgreSQL 18, so only the skips listed in ALLOWED may remain.
"""
import sys
import unittest

# Needs the separate verifier repository and the operating PC's baseline cache and dump.
ALLOWED = ("JIPFIT_LIFECYCLE_PARITY_SRC",
           # The school snapshot rebuild test needs the separate jipfit-model-lab folder.
           "jipfit-model-lab is not available",
           # The LSTM recipe needs torch, which only requirements-model.txt / requirements-gpu.txt install.
           "torch is required")

result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover(".", pattern="test_*.py"))
unexpected = [f"{test.id()}: {reason}" for test, reason in result.skipped
              if not any(allowed in reason for allowed in ALLOWED)]
print(f"{result.testsRun} run, {len(result.skipped)} skipped, {len(unexpected)} unexpected skips")
for line in unexpected:
    print("UNEXPECTED SKIP", line)
sys.exit(0 if result.wasSuccessful() and not unexpected else 1)
