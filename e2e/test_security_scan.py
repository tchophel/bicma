"""Settings > Security scan: the checks are listed, and the PDF report can be downloaded."""
from common import By, EC, browser, check, finish, login, shot, URL

driver, wait = browser()
try:
    login(driver, wait)
    driver.get(f"{URL}/staff/settings")
    tab = wait.until(EC.element_to_be_clickable((By.XPATH, "//*[self::button or self::a][contains(.,'Security')]")))
    tab.click()
    wait.until(EC.presence_of_element_located((By.XPATH, "//*[contains(text(),'Packages')]")))
    check("the Packages check is listed", True)
    check("the PDF report link is there", bool(driver.find_elements(By.XPATH, "//a[contains(@href,'security-report')]")))
    shot(driver, "security_scan.png")
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "security_scan_failed.png")
finally:
    driver.quit()
finish()
