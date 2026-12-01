"""Master data > Channels: add a channel, see it offered when an officer registers a complaint, switch it off, see it go."""
import time

from common import *  # noqa: F401,F403
from common import By, EC, Select, browser, check, cleanup, finish, login, shot, URL

NAME = f"E2E Test Channel {int(time.time()) % 100000}"
driver, wait = browser()
row = lambda: driver.find_elements(By.XPATH, f"//tr[td[normalize-space()='{NAME}']]")


def offered():
    driver.get(f"{URL}/staff/register")
    sel = wait.until(EC.presence_of_element_located((By.XPATH, "//label[.//span[contains(.,'Channel')]]//select")))
    return [o.text for o in Select(sel).options]


try:
    login(driver, wait)
    driver.get(f"{URL}/staff/channels")
    wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".master-page tbody tr td:first-child"))
    names = [r.get_attribute("textContent").strip() for r in driver.find_elements(By.CSS_SELECTOR, ".master-page tbody tr td:first-child")]
    check("the built-in channels are listed", {"Public portal", "Email", "Telephone", "Physical letter"} <= set(names), f"({names})")
    driver.find_element(By.XPATH, "//button[normalize-space()='Add']").click()
    wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, ".modal input"))).send_keys(NAME)
    driver.find_element(By.XPATH, "//div[contains(@class,'modal')]//button[@type='submit']").click()
    wait.until(lambda d: row())
    check("the new channel is added", True, f"({NAME})")
    check("it is offered when registering a complaint", NAME in offered())
    check("the public portal is not offered to officers", "Public portal" not in offered())
    driver.get(f"{URL}/staff/channels")
    wait.until(lambda d: row())
    row()[0].find_element(By.XPATH, ".//button[@aria-label='Deactivate']").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'modal') or @role='dialog' or @role='alertdialog']//button[contains(.,'Deactivate') or contains(.,'Confirm') or contains(.,'Yes')]"))).click()
    wait.until(lambda d: "Inactive" in row()[0].text)
    check("switching it off marks it Inactive", True)
    check("a switched-off channel is no longer offered", NAME not in offered())
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "channels_failed.png")
finally:
    driver.quit()
    cleanup("from core.models import ReceivingChannel as R; R.objects.filter(name__startswith='E2E Test Channel').delete()")
finish()
