"""Run every Selenium test and report. Exit code 1 if any fails.

    E2E_ADMIN_EMAIL=... E2E_ADMIN_PASSWORD=... python e2e/run_all.py
"""
import glob
import os
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
failed = []
for test in sorted(glob.glob(os.path.join(here, "test_*.py"))):
    print(f"\n=== {os.path.basename(test)} ===", flush=True)
    if subprocess.run([sys.executable, test]).returncode:
        failed.append(os.path.basename(test))
print("\nFAILED: " + ", ".join(failed) if failed else "\nAll Selenium tests passed")
sys.exit(1 if failed else 0)
