---
name: tailwind-v4
description: Tailwind CSS v4 needs @tailwindcss/postcss plus a postcss config, or it silently emits no CSS at all
---
Tailwind v4 moved its PostCSS plugin OUT of the `tailwindcss` package. If the
plugin is missing, nothing errors anywhere: the build is green, the dev server
serves 200, and your `globals.css` is shipped to the browser **verbatim and
uncompiled**. Every utility class in the markup silently does nothing. This is
the single most common "my site is unstyled" cause on Tailwind v4.

Symptoms (confirm with `use_skill verify-frontend-renders` first):
- The served CSS still literally contains `@import "tailwindcss"`, `@theme`,
  `@apply`, or `@custom-variant`. Those are compiler input, not output.
- No generated utility rules (`.flex`, `.rounded`, `.bg-*`) and no preflight.
- The stylesheet is a few KB — roughly the size of the source file.

1. Check what is actually installed and configured:
   - `npm ls @tailwindcss/postcss tailwindcss` (v4 needs BOTH)
   - `Get-ChildItem -File postcss.config.*` at the PROJECT root — not `-Recurse`,
     which just floods you with `node_modules` noise.
   Note `@tailwindcss/typography` is a plugin, NOT the PostCSS adapter — having
   it proves nothing.

2. Install the adapter if missing (raise the timeout, npm is slow):
   `npm install -D @tailwindcss/postcss` (timeout 300)

3. Create a PostCSS config at the project root. The syntax MUST match the
   project's module type — check `package.json` for `"type": "module"` first:

   - No `"type": "module"` (the common case) -> `postcss.config.js` with CommonJS:
     module.exports = { plugins: { "@tailwindcss/postcss": {} } };
   - `"type": "module"` present -> same object but `export default {...}`,
     or name the file `postcss.config.mjs` and use `export default`.

   Getting this pair wrong throws a module-syntax error on the next build. Keep
   `autoprefixer: {}` alongside it only if it is already a dependency.
   Tailwind v4 needs NO `tailwind.config.js` and NO `content` array — it scans
   automatically. Do not add v3-era config to "help"; it is not the problem.

4. Keep `@import "tailwindcss";` as the FIRST line of `globals.css`. In v4 that
   single import replaces the old three `@tailwind base/components/utilities`
   directives — do not mix the two styles.

5. Delete `.next` before rebuilding (a stale Turbopack manifest survives config
   changes and will show you the old, unstyled output):
   `Remove-Item -Recurse -Force .next`, then rebuild, then re-run
   verify-frontend-renders and require PASS.

Do NOT "fix" this by rewriting components, converting classNames to inline
styles, or hunting hydration bugs. The markup is fine — the compiler never ran.
