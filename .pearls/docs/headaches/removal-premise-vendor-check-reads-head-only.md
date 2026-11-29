# Planning premise "a removal turns the vendor check red" did not hold

> Captured: 2026-11-29

## What was happening

Refining epic gv-4842 (`/refine gv-4842`), issue "A removal is a path the vendor check accepts" (became gv-4842.3). Verified the premise in a scratch worktree: `.vendored/remove git-deps`, commit, `python3 .vendored/check --base HEAD~1` -> "No vendor file violations detected.", exit 0, on a branch named `tmp-x`.

## Headache

gv-4842's planning doc says a vendor removal turns the vendor check red, but on 0.2.3 a full `.vendored/remove git-deps` committed on any branch passes `.vendored/check --base HEAD~1`: `templates/check` `main()` reads vendors from the head's config only (`load_config`), so a removed vendor — and any modification to its files in the same change — is never checked. The premise was not verified against the code; refinement had to reinterpret "the same change on another branch name fails as today" as "fails" (recorded in gv-4842.3).
