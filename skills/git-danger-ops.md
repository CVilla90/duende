---
name: git-danger-ops
description: Exact, safe procedures for DESTRUCTIVE git operations — force-push, undoing a pushed commit, hard reset, deleting a remote branch or tag, and removing a leaked secret from history. Use before any force-push, history rewrite, remote deletion, or when a secret was committed.
---

# Destructive git — do it right, or don't do it

The harness guard already blocks the worst cases (push to main, wrong
remote/identity, staged secrets) and prompts on force-push. This skill is the
EXACT syntax so a wrong flag doesn't turn a fix into damage. When unsure whether
history is shared, assume it is: prefer `revert` and additive fixes.

## Undo a commit that is ALREADY pushed to a shared branch
Use revert — never reset+force on shared history:
```
git revert <sha>        # creates an inverse commit; preserves history
git push
```

## Force-push after a rebase/amend (your OWN feature branch only)
```
git push --force-with-lease origin <branch>
```
- NEVER plain `--force` — it blindly overwrites whatever is on the remote,
  erasing teammates' commits. `--force-with-lease` aborts if the remote moved
  since your last fetch.
- NEVER force-push `main`/`master` or any shared branch.

## Hard reset (discard commits)
```
git reset --hard <sha>          # local: irreversible loss of newer commits + working changes
```
- If those commits were already pushed → prefer `git revert` on shared branches.
  Only if you own the branch: `git push --force-with-lease` and coordinate.
- Snapshot first: `git branch backup/<name>` (or rely on `git reflog`, ~30-day net).

## Delete a branch / tag (local + remote) — EXACT syntax
```
git branch -d <branch>                 # -D to force-delete an unmerged branch
git push origin --delete <branch>      # remote branch

git tag -d <tag>                       # local tag
git push origin --delete <tag>         # remote tag  (NOT `--delete tag <tag>`)
# equivalent: git push origin :refs/tags/<tag>
```
There is no `gh repo branch delete`. Use git (above); for tags you may also use
`gh api repos/{owner}/{repo}/git/refs/tags/<tag> -X DELETE`.

## Remove a leaked secret from ALL history — full runbook
Deleting the file is NOT enough on its own:
1. **Rotate/revoke the secret NOW.** Once pushed it is compromised forever,
   regardless of any history rewrite. This step is mandatory and comes first.
2. Rewrite history with git-filter-repo (preferred) or BFG — never the old,
   error-prone `git filter-branch`:
   ```
   git filter-repo --replace-text replacements.txt    # a line like:  SECRET==>REDACTED
   # or strip a whole file:   git filter-repo --invert-paths --path path/to/file
   ```
3. **filter-repo removes the `origin` remote on purpose** (a safety measure), so a
   plain `git push` afterward fails. Re-add origin, then push ALL refs:
   ```
   git remote add origin <url>
   git push --force --all
   git push --force --tags
   ```
4. Tell every collaborator to re-clone (or `git fetch --all && git reset --hard`);
   their old clones still contain the secret.
5. Prevent recurrence: pre-commit secret scanning (gitleaks / trufflehog),
   `.gitignore` the file, move secrets to env vars or a secrets manager.
