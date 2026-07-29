---
name: audit-project
description: Audit an existing project — map it, establish a test baseline, find gaps (tests, docs, error handling), fix them incrementally
---
For "look at this project / what's missing / add tests" tasks. Work
incrementally with verification at every step — an audit that breaks the build
is worse than no audit.

1. MAP before judging: list_dir the root; read the README and the manifest
   (package.json / pyproject.toml / requirements.txt); identify the language,
   entry points, and the test framework + runner actually used. Write the audit
   checklist to .duende/PLAN.md.

2. BASELINE first: run the existing tests/build BEFORE touching anything and
   record the counts. If the baseline is already red, report that immediately —
   fixing the baseline comes before auditing on top of it.

3. GAP HUNT — each finding becomes a plan item:
   - source modules with no corresponding test file (compare listings)
   - search for TODO|FIXME|XXX|HACK
   - swallowed errors: bare `except:` / `except Exception: pass` / empty `catch`
   - hardcoded secrets: search for password=, api_key=, secret=, sk-, token=
   - unvalidated boundaries: API routes, CLI/file parsing that trusts input
   - README missing setup/run/test instructions

4. TESTS: mirror the project's existing conventions (same framework, same file
   naming, same directory). One module at a time: read the module → write
   focused tests (happy path + 1-2 edge cases you saw in the code, e.g. empty
   input, the boundary in an if) → RUN them → fix what they catch or record it.
   NEVER leave tests you haven't run. Aim for the riskiest untested modules
   first, not coverage vanity.

5. REPORT: maintain AUDIT.md at the workspace root as you go: baseline numbers,
   findings (prioritized), what you fixed + how it's verified, what remains.
   This file is the deliverable.

6. BOUNDARIES: an audit reads code and adds tests/docs. Do NOT refactor working
   code or bump dependencies unless explicitly asked — propose those in
   AUDIT.md instead.
