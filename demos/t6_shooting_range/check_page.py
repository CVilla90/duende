from playwright.sync_api import sync_playwright
import os

ABS = os.path.abspath("index.html")
TARGET = f"file:///{ABS}"
errors = []

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.on("console", lambda m: errors.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))

    page.goto(TARGET)
    page.wait_for_timeout(3000)

    # Canvas check
    canvas_info = page.evaluate("""() => {
        const c = document.querySelector('canvas');
        if (!c) return 'no-canvas';
        return c.width > 0 && c.height > 0 ? `canvas ${c.width}x${c.height}` : 'zero-size canvas';
    }""")

    # HUD check
    hud_info = page.evaluate("""() => {
        const h = document.getElementById('hud');
        const ct = document.getElementById('crosshair');
        return { hud: !!h, crosshair: !!ct };
    }""")

    # Simulate click to lock pointer
    page.mouse.click(100, 100)
    page.wait_for_timeout(500)

    # Simulate another click (should fire shoot since pointer is now locked)
    page.mouse.click(640, 360)
    page.wait_for_timeout(500)

    page.screenshot(path="verify.png")
    browser.close()

print("CANVAS:", canvas_info)
print("HUD:", hud_info)
print("CONSOLE ERRORS:", len(errors))
for e in errors[:10]:
    print(" -", e[:200])
print("VERDICT:", "PASS" if not errors and "no-canvas" not in str(canvas_info) else "FAIL")
