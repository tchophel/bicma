"""Workflow: the mascot walks a complaint through the flow chart, on the main path and on the side paths, with a message at each stop.
Read only: nothing is saved."""
import re
import time

from common import By, EC, Select, browser, check, finish, login, shot, URL

driver, wait = browser()
caption = lambda: driver.find_element(By.CSS_SELECTOR, ".wf-caption").text
step = lambda: int(re.search(r"Step (\d+) of (\d+)", caption()).group(1))
total = lambda: int(re.search(r"Step (\d+) of (\d+)", caption()).group(2))
person = lambda: driver.find_element(By.CSS_SELECTOR, ".wf-person")
pos = lambda: driver.execute_script("const r = arguments[0].getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y)]", person())
pause = lambda: [b.click() for b in driver.find_elements(By.XPATH, "//button[normalize-space()='Pause']")]
nxt = lambda: driver.find_element(By.XPATH, "//button[normalize-space()='Next step']")
menu = lambda: Select(driver.find_element(By.CSS_SELECTOR, ".wf-pick select"))


def choose(label):
    menu().select_by_visible_text(label)
    time.sleep(.5)
    pause()
    time.sleep(.3)


def walk_to_end():
    seen, xs = [caption()], [pos()[0]]
    while step() < total():
        before = step()
        nxt().click()
        wait.until(lambda d: step() == before + 1)
        time.sleep(1.6)  # the walk takes about 1.3 s
        seen.append(caption()); xs.append(pos()[0])
    return seen, xs


try:
    login(driver, wait)
    driver.get(f"{URL}/staff/workflow")
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".wf-person")))
    pause()
    options = [o.text for o in menu().options]
    check("the walk-through menu offers the main and the side paths", {"A normal complaint", "The officer needs information", "A closed case is reopened"} <= set(options), f"({options})")
    check("the mascot picture is used", "mascot" in (driver.find_element(By.CSS_SELECTOR, ".wf-person image").get_attribute("href") or ""))

    start = pos()
    seen, _ = walk_to_end()
    check("the mascot walks down the chart to Closed", pos()[1] > start[1] + 200, f"({start} -> {pos()})")
    check("each stop has its own message", len(set(seen)) == len(seen), f"({len(seen)} stops)")
    check("the last stop is Closed", "Closed" in seen[-1] and "outcome" in seen[-1])
    shot(driver, "workflow_walk_end.png")

    choose("The officer needs information")
    seen, xs = walk_to_end()
    side = next((i for i, t in enumerate(seen) if "Awaiting information" in t), -1)
    check("the walk visits the side box 'Awaiting information'", side >= 0)
    check("the mascot stands at the side box, to the right of the chart", side >= 0 and xs[side] > xs[0] + 150, f"({xs})")
    check("then returns to the officer with a message about the reply", side >= 0 and "replied" in seen[side + 1] and xs[side + 1] < xs[side] - 150)
    shot(driver, "workflow_walk_side.png")

    for label in options:
        if label in ("A normal complaint", "The officer needs information"):
            continue
        choose(label)
        out, _ = walk_to_end()
        check(f"route '{label}' walks to its end", step() == total() and len(set(out)) >= 2, f"({total()} stops)")

    driver.find_element(By.XPATH, "//button[normalize-space()='Walk again']|//button[normalize-space()='Walk']").click()
    time.sleep(.6)
    check("Walk again starts from Step 1", step() <= 2)
    check("nothing was saved (Save workflow stays disabled)", not driver.find_element(By.XPATH, "//button[contains(.,'Save workflow')]").is_enabled())
except Exception as exc:
    check(f"unexpected error: {type(exc).__name__}", False, str(exc)[:200])
    shot(driver, "workflow_walk_failed.png")
finally:
    driver.quit()
finish()
