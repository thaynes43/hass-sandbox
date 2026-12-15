# Start a panel feature

The template demonstrates one read-only counter. Generate it from the repository root
with `python3 panel/features/generate.py family_counter`. Pick a new lowercase
identifier with letters, digits or underscores and start it with a letter.
Review the files in `panel/features/family_counter/` before adapting them.

The generated directory has **no runtime registration**. Its manifest describes a
synthetic sensor and authorizes nothing. The example loader accepts only the
reviewed demonstration scope. It imports Python from the generated directory.
Use only trusted, reviewed source trees. Neither this loader nor the comparison
harness can stop an imported function from performing side effects.

## Check both sources

Install the locked [client and gateway dependencies](../README.md#local-ci-checks).
Run from the repository root with Python 3.12 and the pinned Node release.

```sh
export PYTHONPATH=panel/gateway
nice -n 19 panel/gateway/.venv/bin/python -m unittest discover -s panel/features -p test_generate.py
nice -n 19 panel/gateway/.venv/bin/python -m pytest -q panel/gateway/tests/test_feature_loader.py
nice -n 19 panel/gateway/.venv/bin/python panel/features/check_feature.py
```

The final check generates a fresh copy in a temporary directory. It checks the
template, independent of changes to your local copy. The adapter reads a
published count. The native implementation counts items from the same input.
Both return a version 1 model with a status and a count. Unavailable and error
states carry a null count. The check renders both models with the generated
Svelte view. On the mismatch fixture, the adapter returns four and the candidate
returns three. The comparison must report a value difference and keep four on
screen. The sample files stay outside the connected image.

## Story checklist

Record these seven fields in OpenProject under the owning epic before starting.

1. **Scope**. Replace the counter with one named capability. Link its parity row
   and mockup. Specify the views, slots, exact projected fields and excluded actions.
2. **Evidence**. Require matching schema, ready, empty, unavailable, stale and
   error states, a seeded difference, negative policy cases and client budget
   checks. Track tested, installed and accepted results separately.
3. **Dependencies**. Link the reviewed publisher contract and display policy.
   Verify the data source and fallback. Keep private identifiers outside git.
4. **Owner**. Name one accountable agent, its branch, and the paths it may
   change. Leave write ownership with the current service.
5. **Budget**. Set a time limit, one correction pass, disk reserve and stop
   threshold. Record unknown device costs.
6. **Handoff**. Record PR, SHA, CI runs, sanitized differences, serving source,
   rollback procedure, blockers and next safe step.
7. **Stop**. Keep the adapter serving during comparison. Stop on unexpected
   data exposure, side effects or failed checks. A real source switch requires
   seven clean days and Tom's explicit approval under the
   [coexistence rules](../docs/architecture.md#coexistence-permission-and-rollback).
   Record the actual result when work ends.
