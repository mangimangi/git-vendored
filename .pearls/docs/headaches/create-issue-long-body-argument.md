# create-issue takes long issue bodies only as one quoted argument

> Captured: 2026-11-28

## What was happening

Refining epic gv-47c1 into gv-47c1.1–.3 with `/create-issue "<title>" <type> <parent> "<body>"`. The bodies ran to about 100 lines, full of backticks, double quotes and `$`. Passing them as one quoted skill argument was fragile. The first call went out with the body `PLACEHOLDER` and created the issue with that literal text. The workaround was to create each issue with a stub body and then set the real one with `prl edit <id> --body "$(cat file)"`.

## Headache

`create-issue` needs the whole body as one quoted string argument. A body-from-file option (for example `--body-file <path>`) would make long, code-heavy bodies safe to pass and remove the create-then-edit workaround.
