# Stage 2 independent disproof

Reviewed `63b14b71001dbf76f79f192dc4574b2ffb50f663` against all six Stage 1 artifacts. The pin changes only audit files from the recorded baseline. All 71 tests passed on CPython 3.12.14 with Pydantic 2.14.4, PyYAML 6.0.5 and JMESPath 1.1.0.

**3 survived, 2 disproved, 1 vetoed.** Totals include the separate CI and performance proposals. Only F2, F3 and F4 warrant changes. Preserve package exports, utility functions, model fields, CLI entry point and valid workflow behavior. No purge candidates or workflow edits qualify.

## Victim-Sleep Veto Rule

No sleep removal proposed. Clock.sleep implements Wait and retry backoff. Tests advance a virtual clock or use a Barrier timeout for synchronization. Preserve all delays and victim-process waits.

## F1 (disproved) Missing fields in Choice

paths.py:48-62, choice.py:95-99, test_asl.py:45-84

The observed difference is real. For (IsPresent, IsNull) with true operands on {}, x gave (true, true) and $.x gave (false, false). Both gave (true, true) on explicit null. Bare expressions evaluate through jmespath.search, where missing and null both yield None. Only reference path traversal supplies the absence sentinel. README and tests do not promise identical missing-value semantics. Special-casing bare identifiers could reroute existing workflows and change public select or matches behavior. Keep both contracts.

## F2 (survived) Nested Parameters key crashes validation

paths.py:93-99, types.py:45, cli.py:41-45

With audit.json F2 on validate -, exit 1 came from an uncaught AttributeError at int.endswith. Quoting the same key produced a valid two-state workflow (exit 0). The outer dict constraint leaves list contents typed as Any. Reject non-string template keys with ValueError before suffix checks. Verify exit 1, stdin context, empty stdout and no traceback as an extension of test_cli.py error coverage. Preserve quoted keys and static Result data.

## F3 (survived) Nested Choice operator crashes validation

choice.py:48-70, types.py:95-97, cli.py:41-45

F3 on validate - exited 1 with a traceback at int.startswith. Quoting the operator instead produced the expected stdin validation diagnostic (also exit 1). Recursive validation under And reaches a single integer operator after checking Variable. Require a string before prefix tests and verify the contextual diagnostic without a traceback. Preserve valid nested logical rules.

## F4 (survived) Two invalid Choice tests accept unrelated failures

test_asl.py:276-280 and 299-301, types.py:167-187

Both actual parameter rows passed even after replacing choice.validate with a no-op in memory. Direct calls then raised Cycle detected at state 'First' in graph validation. With validation enabled the model rejected Invalid And rule and Invalid Choice operator or operand: Bad. Keep both rows and assert those errors at model construction, separately from transition checks. This closes a demonstrated test gap.

## CI1 (disproved) Poetry cache savings unverified

.github/workflows/ci.yml, ci-wins.md

The single test job installs Poetry after setup-python on Python 3.14. Stage 1 compared a fresh 3.12 install with an already populated local environment. Its 3.276 s difference excludes cache save, restore and bootstrap costs. No measured net CI saving of at least one second is established. Leave workflow and actions.lock unchanged.

## PERF1 (vetoed) Identity Pass exposes cached mutable data

foreflow.py:84-121, paths.py:48-52, 10wh.md

The proposed guard passed shared-list, self-cycle and subsequent $.x write checks. On the 20-Pass, 4000-record workload, one warmup per version and 12 alternating AB/BA pairs gave a geometric mean 22.16x speedup (minimum 10.37x). However, OutputPath can introduce a cached JMESPath object after entry copying. The shortcut returns that object directly and breaks isolation across calls. Veto on compatibility grounds even though speed clears 1.5x.

### PERF1 isolation check

Run with the same app twice, first testing the checkout and then the in-memory Candidate from 10wh.md. Use a fresh process or clear the expression cache between variants if running the candidate first.

```python
machine = StateMachine.model_validate({
    "StartAt": "A",
    "States": {
        "A": {"Type": "Pass", "OutputPath": '`{"n":0}`', "Next": "B"},
        "B": {"Type": "Pass", "End": True},
    },
})
app.execute(machine, {}).root["n"] = 7
print(app.execute(machine, {}).root)
```

The checkout returned `{"n": 0}` on the second execution. The candidate returned `{"n": 7}` with a fresh empty input. The second Pass normally detaches the literal selected by the first.
