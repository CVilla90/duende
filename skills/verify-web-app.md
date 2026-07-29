---
name: verify-web-app
description: Verify a web page/app actually runs — headless browser check for console errors and a live canvas/DOM
---
"It compiles" is NOT verification for web pages. You cannot see the browser,
but a headless one can look for you. After building or changing any web page,
run this check before declaring the task done.

SCOPE — this skill checks that the page RUNS (no crashes, canvas drawing). It
does NOT check that the page is STYLED: an uncompiled stylesheet produces zero
console errors and passes everything here. If the complaint is about looks
("blank", "unstyled", "plain"), use `verify-frontend-renders` instead — or as
well.

1. Confirm the checker is available: run_command
   `python -c "import playwright.sync_api; print('ok')"`.
   If missing: `pip install playwright` then `python -m playwright install chromium`
   (pass timeout 300 — the browser download is large).

2. Write `check_page.py` in the workspace (adapt TARGET). For a single self-
   contained HTML file a `file://` URL works and needs no server. If the page
   loads anything over HTTP (its own `.js` modules, textures, fetch), you need a
   server — and **do not try to start it as its own run_command**: every command
   is tree-killed at its deadline, so the server dies before the browser can
   connect. Start it from INSIDE the check script instead, so its lifetime is
   the script's lifetime:

   import subprocess, sys, time
   srv = subprocess.Popen([sys.executable, "-m", "http.server", "8321"],
                          cwd=".", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
   time.sleep(1.5)
   try:
       ...                      # the checks below, against http://localhost:8321/
   finally:
       srv.terminate()          # ALWAYS, or the port leaks into the next run

   Set EXPECT_CANVAS to True ONLY for
   canvas/WebGL apps — for an ordinary DOM page leave it False, or the check
   reports FAIL on a perfectly healthy page:

   from playwright.sync_api import sync_playwright
   TARGET = "file:///ABSOLUTE/PATH/TO/index.html"   # or http://localhost:8321/
   EXPECT_CANVAS = False    # True only for canvas/WebGL apps
   errors = []
   with sync_playwright() as p:
       browser = p.chromium.launch()
       page = browser.new_page()
       page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
       page.on("pageerror", lambda e: errors.append(str(e)))
       page.goto(TARGET)
       page.wait_for_timeout(2500)
       # canvas apps: prove pixels are actually being drawn
       canvas_info = page.evaluate("""() => {
           const c = document.querySelector('canvas');
           if (!c) return 'no-canvas';
           return c.width > 0 && c.height > 0 ? `canvas ${c.width}x${c.height}` : 'zero-size canvas';
       }""")
       # DOM pages: prove something actually rendered
       body_len = page.evaluate("() => document.body.innerText.trim().length")
       page.screenshot(path="verify.png")
       browser.close()
   print("CANVAS:", canvas_info)
   print("BODY TEXT CHARS:", body_len)
   print("CONSOLE ERRORS:", len(errors))
   for e in errors[:10]:
       print(" -", e[:200])
   canvas_ok = (not EXPECT_CANVAS) or ("canvas " in str(canvas_info))
   print("VERDICT:", "PASS" if not errors and canvas_ok and body_len > 0 else "FAIL")

3. run_command `python check_page.py`. Treat ANY console error as a bug to
   fix — then re-run the check. Do not finish on a FAIL.

4. For interactive features, extend the script before the screenshot:
   `page.click("canvas")`, `page.keyboard.press("w")`, `page.mouse.click(640, 360)`,
   then wait and re-check that no new errors appeared.

5. In your final summary, state exactly what was verified (0 console errors,
   canvas rendering or DOM text present, which interactions were simulated). A
   PASS here means "it runs" — say so precisely, and do not let it stand in for
   a styling check. If the checker cannot be installed, say plainly that visual
   verification is PENDING — never imply an unverified page works.
