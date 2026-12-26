<p align="center"><img src="docs/assets/banner.png" alt="foreflow: Run AWS Step Functions style state machines on your own computer" width="880"></p>
<p align="center"><strong>Run AWS Step Functions style state machines on your own computer</strong></p>
<p align="center"><a href="LICENSE"><img src="https://img.shields.io/github/license/conao3/python-foreflow" alt="License"></a> <a href="https://github.com/conao3/python-foreflow/stargazers"><img src="https://img.shields.io/github/stars/conao3/python-foreflow?style=flat" alt="GitHub stars"></a></p>
<p align="center"><a href="#installation">Installation</a> | <a href="#quick-start">Quick Start</a> | <a href="#features">Features</a> | <a href="#license">License</a></p>
<h1>foreflow</h1>

foreflow runs a subset of AWS Step Functions-style workflows locally. Define a workflow in YAML or JSON and register local Python functions as task resources. No AWS account or service is required.

## Installation

```bash
pip install foreflow
```

## Quick Start

```python
import yaml
from pydantic import BaseModel

from foreflow import Foreflow, types


class Inpt(BaseModel):
    message: str


class Outpt(BaseModel):
    greeting: str


app = Foreflow()


@app.resource("Local::Greet")
def greet(inpt: Inpt) -> Outpt:
    return Outpt(greeting=f"Hello, {inpt.message}!")


definition = """
StartAt: Greet
States:
  Greet:
    Type: Task
    Resource: Local::Greet
    Parameters:
      message.$: user.name
    ResultPath: result
    Next: Done
  Done:
    Type: Succeed
"""

machine = types.StateMachine.model_validate(yaml.safe_load(definition))
result = app.execute(machine, {"user": {"name": "Ada"}})
print(result.model_dump())
# {'user': {'name': 'Ada'}, 'result': {'greeting': 'Hello, Ada!'}}
```

The resource function's `inpt` and return annotations must be Pydantic models. foreflow validates the task input, checks the returned model and serializes its field aliases into the workflow output.

## Features

| State type | Description                                                                            |
| ---------- | -------------------------------------------------------------------------------------- |
| Task       | Call a registered Python resource.                                                     |
| Pass       | Carry input forward, reshape it with `Parameters`, or supply a static `Result`.        |
| Choice     | Take the first matching rule's `Next`, or follow `Default`.                            |
| Parallel   | Run branch machines on separate inputs and return results in branch order.             |
| Map        | Run an inline `ItemProcessor` for each array element and return results in item order. |
| Wait       | Delay until a timestamp or for a number of seconds.                                    |
| Succeed    | Finish and return the selected data.                                                   |
| Fail       | Raise `ExecutionError` with the state's `Error` and `Cause`.                           |

Task, Pass, Parallel, Map and Wait use `Next` to name a successor or `End: true` to finish. foreflow checks for missing targets and cycles in every machine before invoking resources.

Choice supports numeric, string, boolean and timestamp comparisons, path operands, `StringMatches`, type and presence tests, and nested `And`, `Or` and `Not` rules. An unmatched Choice without a default raises `States.NoChoiceMatched`.

### Parameters and results

1. `InputPath` selects the state input. The default `$` selects the whole value. A null path supplies an empty object.
2. `Parameters` builds the input for Task and Parallel or the result of Pass without a static `Result`. Keys ending in `.$` anywhere in a template evaluate a reference path such as `$.user.name` or a JMESPath expression such as `user.name`. The output key drops the suffix.
3. `ResultSelector` on Task, Map and Parallel reshapes the raw result before `ResultPath`. It uses the same template syntax as `Parameters`, with `$` referring to the result. A selector error can be handled by the state's `Retry` and `Catch`.
4. `ResultPath` on Task, Pass, Map and Parallel places the result into the original state input. Use `$.process.result` or `process.result` to insert a field, null to discard the result, or `$` (the default) or an empty string to replace the root. Results can be objects, arrays or scalars.
5. `OutputPath` selects the value sent onward. A null path yields an empty object.

### Inline Map

This machine pairs each name with its array index. For input `{"names":["Ada","Lin"]}` it returns `[{"name":"Ada","index":0},{"name":"Lin","index":1}]`.

```yaml
StartAt: Names
States:
  Names:
    Type: Map
    ItemsPath: $.names
    ItemSelector:
      name.$: $$.Map.Item.Value
      index.$: $$.Map.Item.Index
    MaxConcurrency: 2
    ItemProcessor:
      StartAt: Keep
      States:
        Keep:
          Type: Succeed
    End: true
```

In `ItemSelector`, `$` refers to the Map input. Without a selector each iteration receives the item itself. Map and Parallel use worker threads, so shared resources must be thread-safe. Inline Map runs up to 40 workers when `MaxConcurrency` is zero or omitted. Set it to 1 for serial processing.

### Delays and error handling

Wait accepts one of `Seconds`, `SecondsPath`, `Timestamp` or `TimestampPath`. Use timestamps with a timezone. For instant tests, pass `Foreflow(clock=clock)` a clock whose `now()` returns an aware datetime and whose `sleep(seconds)` advances virtual time.

A failed branch or iteration fails the whole Parallel or Map after work already running has finished. If several fail, the state reports the error of the first one in branch or item order.

Task, Map and Parallel try matching `Retry` rules before `Catch`. Use Python exception class names or Fail error names in `ErrorEquals`, or match broadly with `States.ALL`. Retries use the same clock with `IntervalSeconds`, `BackoffRate` and `MaxAttempts`. A catcher places an object containing `Error` and `Cause` at its `ResultPath` and follows its `Next`.

### Validate a workflow from the command line

```bash
foreflow validate workflow.yaml
foreflow validate - < workflow.json
```

The command checks the definition and transitions without importing or invoking resources. It exits with status 0 for a valid definition and status 1 if the file cannot be read or the workflow is invalid.

## Requirements

- Python 3.11+
- pydantic
- pyyaml
- jmespath

## License

Apache-2.0
