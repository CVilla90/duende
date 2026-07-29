---
name: use-github
description: Put a project on GitHub the right way — the configured personal account, repo-local identity, feature branch, commit, push, and PR. Use whenever the task involves git commit, push, remote, publishing, or opening a pull request.
---

# Using GitHub safely

The machine's GLOBAL git identity may belong to a different (e.g. work) account,
so you must NEVER rely on it. A harness "git policy" (in your system prompt, if
configured) states the exact identity email and the allowed remote prefix, and a
guard HARD-BLOCKS anything outside it — you cannot override it. This skill is how
you avoid tripping the guard and get the work published on the first try.

Where the concrete values come from:
- **Commit identity email** and **allowed remote prefix** — from the "Git policy"
  block in your system prompt. If it's absent, the user's request will name them.
- **The exact repo name** — from the user's request (e.g. "publish to
  `<account>/<repo>`"). You cannot create the repo; it must already exist on
  GitHub.

## Order of operations — do these in sequence

0. **Check WHICH ACCOUNT `gh` is acting as, before any `gh` write.** `gh` uses
   its *active* account, which is machine state you cannot see in the command —
   and the machine default may be a different (e.g. work) account. A guard
   HARD-BLOCKS every `gh` write while the active account isn't the allowed one.
   ```powershell
   gh auth status                        # read: which account is Active?
   gh auth switch --user <allowed-owner> # only if it isn't the allowed one
   ```
   The allowed owner is the owner in your policy's remote prefix (e.g. prefix
   `git@github-personal:OWNER/` → owner `OWNER`). Do this ONCE, early — before
   `gh pr create`, not after it fails.

1. **Set the repo-local identity BEFORE the first commit.** Single most important
   step: with it unset, git falls back to the GLOBAL identity and the guard blocks
   every commit.
   ```powershell
   git config user.email "<policy email>"
   git config user.name "<your name>"
   ```
   Never pass `--global` — that changes the machine-wide identity and is blocked.

2. **A .gitignore before you stage anything.** The guard hard-blocks staging a
   `.env`/key/credentials file, so a missing .gitignore will stop you cold.
   Include at least: `.env`, `.env.*`, `*.pem`, `*.key`, `node_modules/`,
   `__pycache__/`, `.venv/`, build output.

3. **Work on a feature branch, never main/master** (pushing to a protected branch
   is blocked):
   ```powershell
   git checkout -b feature/<short-name>
   ```

4. **Stage deliberately and commit with a real message.** Review `git status`
   before `git add .`. Message = a concise imperative summary line (~50 chars), a
   blank line, then why if needed.
   ```powershell
   git add <paths>
   git status                 # confirm nothing sensitive is staged
   git commit -m "Add product catalog endpoints and seed data"
   ```

5. **Point origin at the allowed remote** (only if not already set). The remote
   MUST start with the allowed prefix from the policy.
   ```powershell
   git remote add origin <allowed-prefix><repo>.git
   git remote -v
   ```

6. **Dry-run the push first, then push the branch.**
   ```powershell
   git push --dry-run -u origin feature/<short-name>
   git push -u origin feature/<short-name>
   ```

7. **Open a PR with the gh CLI** (installed). Never merge to main yourself.
   ```powershell
   gh pr create --base main --head feature/<short-name> --title "<title>" --body "<what and why>"
   gh pr view --web        # optional: show the human the PR
   ```

## Verified exact commands — do NOT improvise these flags

```powershell
# identity (repo-local, never --global)
git config user.email "<policy email>"; git config user.name "Your Name"
git config user.email                      # verify it took BEFORE committing

# branch + commit
git switch -c feature/<name>               # (git checkout -b <name> also works)
git add <paths>; git status                # confirm nothing sensitive is staged
git commit -m "Subject line" -m "Optional body."

# remote + push  — pushing is ALWAYS plain git; there is NO `gh push`
git remote add origin <allowed-prefix><repo>.git
git push -u origin feature/<name>          # -u sets upstream tracking

# pull request (gh) — gh must be authenticated as the SAME account as the remote
gh pr create --base main --head feature/<name> --title "..." --body "..."
gh pr create --reviewer user1,user2 --label needs-review   # SINGULAR flags, comma lists
gh pr view --web
gh pr merge <n> --squash                   # or --merge / --rebase (team choice)
```

Traps the model falls into (avoid them):
- **`gh push` DOES NOT EXIST.** Pushing is `git push`, always.
- `--fill` fills title/body from your commits and is NON-interactive — it does not
  open an editor. Use `--title/--body`, or `--body-file FILE` to avoid quoting pain.
- gh flags are singular: `--add-reviewer`, `--add-label` (they accept comma lists).
- `gh` acts as its ACTIVE account. If that isn't the account that owns the remote,
  PR/review/label commands 404 or act as the wrong user — run `gh auth status` first,
  and `gh auth switch --user <account>` if needed.

## If the guard blocks you, READ the reason — it names the fix

- *"user.email is UNSET / not the allowed identity"* → run step 1 (repo-local, no
  --global), matching the policy email exactly.
- *"remote is not an allowed push target"* → the remote must start with the
  allowed prefix. Fix with `git remote set-url origin <allowed-prefix><repo>.git`.
- *"protected branch 'main'"* → make a feature branch (step 3) and push that.
- *"staged secret file(s)"* → `git rm --cached <file>`, add it to .gitignore,
  re-commit. Do NOT try to force it through — you can't.
- *"gh is acting as '<other>', not the allowed account"* → run step 0:
  `gh auth switch --user <allowed-owner>`, then retry the same `gh` command.
- *"cannot determine which account gh is acting as"* → run `gh auth status`,
  read which account is Active, then `gh auth switch --user <allowed-owner>`.
- *"refusing to switch gh to '<other>'"* → you tried to switch to a
  non-allowed account. Switch to the allowed owner instead.
- *"target repo owner ... is not the allowed owner"* → your `--repo` points at
  someone else's repo. Target the allowed owner's repo.
- `gh repo delete`, `gh api -X DELETE`, `gh secret set`, `gh auth token` are
  hard-blocked outright — never attempt them; ask the human instead.

## Rules

- Verify identity with `git config user.email` right after step 1, before
  committing — don't assume it took.
- One logical change per commit; don't bundle unrelated edits.
- Never `git push --force`, never rewrite pushed history, never touch `main`
  directly, never `--global` anything.
- The repo must already exist on GitHub (a human creates it) — your job starts at
  `git init` / cloning and ends at an open PR.
