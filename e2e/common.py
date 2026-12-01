"""Shared helpers for the Selenium tests: the browser, the sign-in, the PASS/FAIL report and cleaning up test data.

Environment: E2E_URL (default http://localhost:5173), E2E_ADMIN_EMAIL, E2E_ADMIN_PASSWORD, E2E_HEADLESS (1), E2E_SHOTS (screenshots folder).
Cleaning up test records: through the backend container (E2E_BACKEND, default cms-backend-1), or with `manage.py shell` in the folder
named by E2E_LOCAL_BACKEND (used by the GitHub Actions job).
"""
import os
import subprocess
import sys

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

URL = os.environ.get("E2E_URL", "http://localhost:5173").rstrip("/")
EMAIL, PASSWORD = os.environ["E2E_ADMIN_EMAIL"], os.environ["E2E_ADMIN_PASSWORD"]
SHOTS = os.environ.get("E2E_SHOTS", ".")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), "-", name, detail, flush=True)


def browser():
    opts = webdriver.ChromeOptions()
    if os.environ.get("E2E_HEADLESS", "1") != "0":
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1500,1300")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    driver = webdriver.Chrome(options=opts)
    return driver, WebDriverWait(driver, 40)


def login(driver, wait):
    driver.get(f"{URL}/staff")
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input[type=email]"))).send_keys(EMAIL)
    driver.find_element(By.CSS_SELECTOR, "input[type=password]").send_keys(PASSWORD)
    driver.find_element(By.CSS_SELECTOR, "form button[type=submit]").click()
    wait.until(EC.url_contains("/staff/"))


def shot(driver, name):
    driver.save_screenshot(os.path.join(SHOTS, name))


def cleanup(python_code):
    """Run a line of Django shell code against the backend (to remove the records a test made)."""
    local = os.environ.get("E2E_LOCAL_BACKEND")
    cmd = (["python", "manage.py", "shell", "-c", python_code] if local
           else ["docker", "exec", os.environ.get("E2E_BACKEND", "cms-backend-1"), "python", "manage.py", "shell", "-c", python_code])
    try:
        subprocess.run(cmd, cwd=local or None, capture_output=True, timeout=120)
    except Exception as exc:  # cleanup must never hide the test result
        print("cleanup skipped:", exc)


def finish():
    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    sys.exit(1 if failed else 0)
