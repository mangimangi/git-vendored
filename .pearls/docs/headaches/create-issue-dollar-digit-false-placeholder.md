# create-issue reads shell code in a body as a missing argument

> Captured: 2026-12-01

## What was happening

Refining epic gv-38d8 (`/refine gv-38d8`). Creating gv-38d8.3 with `/create-issue`, whose body quoted `templates/lib/vendor-helpers.sh` line 54 (`src="$VENDOR_CHECKOUT/$1"`). The forked skill replied `MISSING ARGUMENT: 1` and created nothing.

## Headache

create-issue's placeholder guard treats any dollar sign followed by a digit anywhere in the substituted command as an unfilled placeholder, including inside the body text. Issue bodies that carry concrete shell code references (as refine requires) must be paraphrased to get through, which loses exact detail. The guard should check only the argument positions, not the free text after substitution.
