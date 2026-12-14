# Comparing a candidate with the serving adapter

Use this offline check before proposing a feature for a live shadow run. It takes a
small, synthetic fixture and two trusted, pure Python functions. Each receives
an independent copy. The adapter produces the served model. The candidate
only produces evidence for comparison.

Run the focused tests from `panel/gateway` with the locked development environment.

```sh
nice -n 19 uv run --locked pytest -q tests/test_model_compare.py tests/test_shadow.py
```

The movie example uses the existing gateway projection. Its independent source
handles only the fixture. The tests check title order, hidden items, a reported
empty shelf, a changed title, a failed candidate and a missing candidate result.
An adapter exception stops the check with `adapter_error` before the candidate runs. A candidate
exception returns the served model and the code `candidate_error`.

## Checklist for a comparison story

1. **Scope.** Name one feature, schema version, approved design and the fields
   each source may read. Keep the adapter responsible for the displayed result.
2. **Acceptance.** Use the same observation time and inputs. Test value, type,
   order, absence and unavailable states. Seed a meaningful discrepancy and
   assert that it is detected without affecting the displayed model.
3. **Dependencies.** Verify the adapter projection and candidate normalization
   against the declared schema. Reject invalid source shapes separately.
   Agreement between two invalid models cannot establish correctness.
4. **Owner.** Record one owner, branch and allowed files. Keep the comparison
   outside the production image. Give neither source a service transport.
5. **Budget.** Bound fixture size, test time and comparison work. Use the
   comparator limits in `model_compare.py`. Report failures by code only.
6. **Evidence.** Record the tested commit, equal and differing case counts,
   test command and CI result. Keep raw payloads out of logs and handoffs.
7. **Stop.** Treat exceptions, missing required data, limit violations and
   differences as unresolved. Preserve the adapter and record the next step.

Input copies protect against ordinary in-place input mutation. They cannot
prevent shared global state, external writes or unbounded execution by a source.
Keep this harness restricted to trusted fixtures. Live shadowing requires
side effects to be disabled independently and seven clean days of comparison
under the [coexistence rules](../../docs/architecture.md#coexistence-permission-and-rollback).
Source selection and writer ownership remain separate decisions.
