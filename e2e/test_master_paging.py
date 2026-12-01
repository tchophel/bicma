"""Gewogs and Complaint categories: 15 records a page, with Previous / Next."""
from common import By, EC, browser, check, finish, login, shot, URL

driver, wait = browser()
try:
    login(driver, wait)
    for path, name, item in (("gewogs", "Gewogs", "tbody tr"), ("categories", "Categories", ".category-card strong")):
        driver.get(f"{URL}/staff/{path}")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, item))
        rows = lambda: len(driver.find_elements(By.CSS_SELECTOR, item if path == "gewogs" else ".category-card"))
        firstcell = lambda: driver.find_element(By.CSS_SELECTOR, item if path == "gewogs" else ".category-card strong").get_attribute("textContent")
        nxt = lambda: driver.find_element(By.XPATH, "//div[contains(@class,'pager')]//button[contains(.,'Next')]")
        check(f"{name}: at most 15 rows on the first page", 0 < rows() <= 15, f"({rows()})")
        if nxt().is_enabled():
            first = firstcell()
            nxt().click()
            wait.until(lambda d: firstcell() != first)
            check(f"{name}: Next shows other records", True)
            driver.find_element(By.XPATH, "//div[contains(@class,'pager')]//button[contains(.,'Previous')]").click()
            wait.until(lambda d: firstcell() == first)
            check(f"{name}: Previous goes back", True)
        else:
            check(f"{name}: a single page needs no Next", True)
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "paging_failed.png")
finally:
    driver.quit()
finish()
