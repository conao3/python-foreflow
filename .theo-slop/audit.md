# Stage 1 audit of ce6adc1

All ten pytest processes passed 71 tests each. Median wall time was 3.194 s
(range 2.985 to 3.612 s). No flake surfaced in 710 executions. See baseline.json.

## Findings for independent verification

- F1. On empty input, Choice treats a bare JMESPath field as present and null.
  The equivalent dollar path reports absence. Confirm the intended contract
  for bare fields. JMESPath itself collapses absent fields to null.
- F2 and F3. Integer keys inside a YAML parameter list or a nested Choice
  rule produce Python tracebacks in validate. Both cases should give the
  usual source-specific validation diagnostic. See audit.json for inputs.
- F4. Two negative Choice cases pass with rule validation disabled. Their
  self-loops independently trigger cycle rejection. Strengthen both cases.

## Retention decisions

Reviewed workflow execution, models, path and Choice utilities, CLI and all
six test modules. No confirmed dead code or safe test deletions. The similar
Task fixtures distinguish root and nested writes, static and dynamic inputs.
The JSON subprocess cases exercise ordinary stdin, tabs and surrogate pairs.
The empty-path utility branch has direct callers in tests even though merge
handles root replacement separately. Repeated Pass copies are measured in
10wh.md and counted only there.

Clock.sleep implements Wait and retry delays. Tests advance a virtual clock
or synchronize with a barrier whose timeout bounds failure. No unnecessary
sleep or victim-process sleep was flagged. No source or test changes.
