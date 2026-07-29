---
name: verify-frontend-renders
description: Verify a web page actually LOOKS right — prove the stylesheet really compiled, not just that the server returned 200
---
A green build, exit code 0, and HTTP 200 tell you the SERVER works. They tell
you NOTHING about whether the page has any styling. These fail independently:
a site whose CSS never compiled builds clean, serves 200, renders every element,
and looks like a 1995 white page with serif text. Console errors stay empty too,
so a console check will not save you either.

If a user says "blank", "unstyled", "no design", "plain", or "looks broken",
assume the STYLESHEET is the suspect until you have proved otherwise with §2.
Do not go hunting for JavaScript or hydration bugs first — an unstyled page and
a crashed page look identical in a terminal, and the stylesheet is far cheaper
to rule out.

1. Find the port the project actually uses — read `package.json` scripts before
   inventing one (`npx next dev -p 3123` etc.). Start the server backgrounded
   with its output redirected, e.g.
   `Start-Process -NoNewWindow -FilePath "npx" -ArgumentList "next","dev","-p","3123" -RedirectStandardOutput srv.log -RedirectStandardError srv.err`
   Never `Start-Process powershell -NoExit` — that leaves a window open forever.

2. Write `check_styles.py` in the workspace (adapt BASE to your port) and run it
   with `python check_styles.py`:

   import re, sys, urllib.request
   BASE = "http://localhost:3123"
   html = urllib.request.urlopen(BASE, timeout=30).read().decode("utf-8", "replace")
   tags = re.findall(r"<link[^>]*>", html)
   hrefs = [m.group(1) for t in tags if "stylesheet" in t
            for m in [re.search(r'href="([^"]+)"', t)] if m]
   print("STYLESHEETS:", len(hrefs))
   css = ""
   for h in hrefs:
       url = h if h.startswith("http") else BASE + h
       css += urllib.request.urlopen(url, timeout=30).read().decode("utf-8", "replace")
   print("CSS BYTES:", len(css))
   raw = [d for d in ('@theme', '@apply', '@custom-variant', '@import "tailwindcss"')
          if d in css]
   utils = re.search(r"\.(flex|grid|hidden|absolute|relative|rounded|bg-|text-|p[xytrbl]?-\d)", css)
   preflight = ("box-sizing" in css) or ("-webkit-text-size-adjust" in css)
   print("RAW AT-RULES STILL PRESENT:", raw or "none")
   print("GENERATED UTILITIES:", bool(utils))
   print("PREFLIGHT/RESET:", preflight)
   ok = bool(hrefs) and not raw and bool(utils) and preflight
   print("VERDICT:", "PASS" if ok else "FAIL")

3. Read the verdict like this:
   - **No stylesheet at all** -> the page was never wired to CSS.
   - **RAW AT-RULES STILL PRESENT** -> decisive: the CSS you are being served is
     the *source file*, passed through uncompiled. `@theme`, `@apply` and
     `@import "tailwindcss"` are compiler INPUT; a browser ignores them. Seeing
     theme variables in the response does NOT mean Tailwind ran — it means it
     did not. For Tailwind: `use_skill tailwind-v4`.
   - **GENERATED UTILITIES false** -> no `.flex`, `.rounded`, `.bg-*` rules exist,
     so every className in the markup is inert.
   - **CSS BYTES** in the low thousands for a whole site is a smell; a compiled
     Tailwind build is typically tens of KB.

4. Fix the toolchain, rebuild, re-run the SAME script, and require PASS. Then
   `Stop-Process` the server in the same turn — never leave one listening.

5. In your summary, state the numbers you saw (stylesheet count, CSS bytes,
   utilities present). If you could not run the check, say plainly that visual
   verification is PENDING — never imply an unverified page looks right.
