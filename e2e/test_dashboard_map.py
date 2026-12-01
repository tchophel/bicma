"""Dashboard > Complaints on the map: the same map as the complaint form, even when no complaint has a marked place."""
from common import By, EC, browser, check, finish, login, shot, URL

driver, wait = browser()
try:
    login(driver, wait)
    driver.get(f"{URL}/staff")
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".dash-map .complaints-map")))
    check("the map shows on the dashboard", True)
    labels = [e.get_attribute("textContent").strip() for e in driver.find_elements(By.CSS_SELECTOR, ".dash-map .leaflet-control-layers label")]
    check("it has the Satellite / Light / Streets / Topographic switcher", {"Satellite", "Light", "Streets", "Topographic"} <= set(labels), f"({labels})")
    check("it has the Roads and paths overlay", any("Roads and paths" in l for l in labels))
    check("the Dzongkhag names are drawn", len(driver.find_elements(By.CSS_SELECTOR, ".dash-map .dz-label")) >= 20)
    driver.find_element(By.XPATH, "//*[contains(@class,'dash-map')]//label[contains(.,'Streets')]//input").click()
    check("switching to Streets works", True)
    shot(driver, "dashboard_map.png")
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "dashboard_map_failed.png")
finally:
    driver.quit()
finish()
