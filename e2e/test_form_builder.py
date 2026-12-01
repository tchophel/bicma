"""Form builder: live preview of a new question, drag and drop (choices while typing and after saving, whole questions, an answer type
from the palette), and delete. Real HTML5 drag events are sent with a script (Selenium cannot drag these natively)."""
import time

from selenium.common.exceptions import StaleElementReferenceException

from common import By, EC, browser, check, cleanup, finish, login, shot, URL

STAMP = str(int(time.time()) % 10000)
A, B = "E2E Tick " + STAMP, "E2E Second " + STAMP
driver, wait = browser()


def drag(src, dst, grip=None):
    driver.execute_script("window.__dt = new DataTransfer()")
    if grip is not None:
        driver.execute_script("arguments[0].dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))", grip)
        time.sleep(.2)
    fire = "arguments[0].dispatchEvent(new DragEvent(arguments[1], {bubbles: true, cancelable: true, dataTransfer: window.__dt}))"
    for el, ev in ((src, "dragstart"), (dst, "dragover"), (dst, "drop"), (src, "dragend")):
        try:
            driver.execute_script(fire, el, ev)
        except StaleElementReferenceException:  # the list re-rendered after the drop
            pass
        time.sleep(.25)


choices_in_editor = lambda: [i.get_attribute("value") for i in driver.find_elements(By.CSS_SELECTOR, ".choice-list li input")]
saved_order = lambda: [s.text for s in driver.find_elements(By.CSS_SELECTOR, ".builder-list li .builder-body strong")]
li = lambda label: driver.find_element(By.XPATH, f"//section[contains(@class,'builder-list')]//li[.//strong[normalize-space()='{label}']]")
saved_choices = lambda label: [c.get_attribute("textContent").replace("⋮⋮", "").strip() for c in li(label).find_elements(By.CSS_SELECTOR, ".builder-options span")]
submit = lambda: driver.find_element(By.XPATH, "//div[contains(@class,'builder-actions')]//button[@type='submit']").click()

try:
    login(driver, wait)
    driver.get(f"{URL}/staff/form-builder")
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".builder-live")))
    check("the preview is drawn with the complaint form's sections", bool(driver.find_elements(By.CSS_SELECTOR, ".builder-live .form-section .form-section-step")))

    driver.find_element(By.XPATH, "//button[contains(@class,'builder-add')]").click()
    wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, ".builder-editor input[maxlength='200']"))).send_keys(A)
    driver.find_element(By.XPATH, "//div[@role='radiogroup']//label[.//b[normalize-space()='Tick boxes']]").click()
    wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".choice-list li"))
    live = lambda: driver.find_elements(By.XPATH, f"//div[contains(@class,'builder-live')]//div[contains(@class,'is-draft')][contains(.,'{A}')]")
    wait.until(lambda d: live())
    check("a new question shows in the preview with a NEW tag while typing", "NEW" in live()[0].text)
    for box, text in zip(driver.find_elements(By.CSS_SELECTOR, ".choice-list li input"), ["One", "Two"]):
        box.send_keys(text)
    driver.find_element(By.CSS_SELECTOR, ".choice-add").click()
    driver.switch_to.active_element.send_keys("Three")
    check("the choices are typed in", choices_in_editor() == ["One", "Two", "Three"], f"({choices_in_editor()})")
    wait.until(lambda d: "Three" in live()[0].text)
    check("the preview shows the tick boxes as they are typed", all(x in live()[0].text for x in ("One", "Two", "Three")))

    items = driver.find_elements(By.CSS_SELECTOR, ".choice-list li")
    drag(items[2], items[0], grip=items[2].find_element(By.CSS_SELECTOR, ".builder-grip"))
    check("a choice can be dragged to a new place before saving", choices_in_editor() == ["Three", "One", "Two"], f"({choices_in_editor()})")
    shot(driver, "form_builder_editor.png")
    submit()
    wait.until(lambda d: A in saved_order())
    check("it was saved in the dragged order", saved_choices(A) == ["Three", "One", "Two"], f"({saved_choices(A)})")

    chips = li(A).find_elements(By.CSS_SELECTOR, ".builder-options.reorderable span")
    drag(chips[2], chips[0])
    wait.until(lambda d: saved_choices(A)[0] == "Two")
    check("a saved choice can be dragged and is saved at once", saved_choices(A) == ["Two", "Three", "One"], f"({saved_choices(A)})")
    driver.refresh()
    wait.until(lambda d: A in saved_order())
    check("the new order survives a reload", saved_choices(A) == ["Two", "Three", "One"], f"({saved_choices(A)})")

    chip = driver.find_element(By.XPATH, "//span[contains(@class,'builder-chip')][contains(.,'Short text')]")
    target = driver.find_element(By.XPATH, f"//div[contains(@class,'builder-live')]//div[contains(@class,'sheet-added')][contains(.,'{A}')]")
    drag(chip, target)
    lab = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, ".builder-editor input[maxlength='200']")))
    check("dropping an answer type opens a new question of that type", driver.find_element(By.CSS_SELECTOR, ".builder-kinds label.on b").text == "Short text")
    lab.send_keys(B)
    submit()
    wait.until(lambda d: B in saved_order())
    mine = [t for t in saved_order() if t in (A, B)]
    check("it is saved where it was dropped", mine == [B, A], f"({mine})")

    by = {r.find_element(By.CSS_SELECTOR, ".builder-body strong").text: r for r in driver.find_elements(By.CSS_SELECTOR, ".builder-list li")}
    drag(by[A], by[B])
    wait.until(lambda d: [t for t in saved_order() if t in (A, B)] == [A, B])
    check("a whole question can be dragged to a new place", True)

    confirm = "//div[contains(@class,'modal') or @role='dialog' or @role='alertdialog']//button[contains(.,'Delete the question')]"
    li(A).find_element(By.XPATH, ".//button[contains(.,'Delete')]").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//button[normalize-space()='Cancel']"))).click()
    time.sleep(.4)
    check("cancelling the confirmation keeps the question", A in saved_order())
    li(A).find_element(By.XPATH, ".//button[contains(.,'Delete')]").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, confirm))).click()
    wait.until(lambda d: A not in saved_order())
    check("a question can be deleted from the list", B in saved_order())
    driver.find_element(By.XPATH, f"//div[contains(@class,'builder-live')]//div[contains(@class,'sheet-added')][contains(.,'{B}')]").find_element(By.XPATH, ".//button[contains(.,'Delete')]").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, confirm))).click()
    wait.until(lambda d: B not in saved_order())
    check("a question can be deleted from the preview", True)
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "form_builder_failed.png")
finally:
    driver.quit()
    cleanup("from core.models import FormQuestion as F; F.objects.filter(label__startswith='E2E ').delete()")
finish()
