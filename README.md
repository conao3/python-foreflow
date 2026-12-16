<p align="center"><img src="docs/assets/banner.png" alt="Foreflow: Run AWS Step Functions style state machines on your own computer" width="880"></p>
<p align="center"><strong>Run AWS Step Functions style state machines on your own computer</strong></p>
<p align="center"><a href="LICENSE"><img src="https://img.shields.io/github/license/conao3/python-foreflow" alt="License"></a> <a href="https://github.com/conao3/python-foreflow/stargazers"><img src="https://img.shields.io/github/stars/conao3/python-foreflow?style=flat" alt="GitHub stars"></a></p>
<p align="center"><a href="#installation">Installation</a> | <a href="#quick-start">Quick Start</a> | <a href="#features">Features</a> | <a href="#license">License</a></p>
<h1>Foreflow</h1>

Foreflow runs a subset of AWS Step Functions-style workflows locally. Define a workflow in YAML or JSON and register local Python functions as task resources. No AWS account or service is required.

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

The resource function's `inpt` and return annotations must be Pydantic models. Foreflow validates the task input, checks the returned model and serializes its field aliases into the workflow output.

## Features

| State type | Description |
| ---------- | ----------- |
| Task | Call a registered Python resource. |
| Pass | Carry input forward, reshape it with `Parameters`, or supply a static `Result`. |
| Succeed | Finish and return the current data. |

A Task or Pass uses `Next` to name its successor, or `End: true` to finish. Foreflow checks for a missing start state, missing transition targets and cycles before executing any resource. For example, this workflow adds a label and finishes without registering a resource:

```yaml
StartAt: Label
States:
  Label:
    Type: Pass
    Result: ready
    ResultPath: status
    End: true
```

### Parameters and results

- `Parameters` supplies the input to a Task, or the result of a Pass that has no explicit `Result`.
- Top-level keys ending in `.$` are evaluated using JMESPath and the suffix is removed from the output key. Use `user.name`, not `$.user.name`. Other values are treated literally.
- A Pass with neither `Result` nor `Parameters` passes its input through.
- The default `ResultPath: ""` replaces the current data with the result. The data at the root must be an object.
- A dotted path such as `process.result` inserts the result into the original state input, not into the object built by `Parameters`. Foreflow creates missing intermediate objects and replaces non-object intermediate values.
- `ResultPath: null` discards the result and passes the original state input onward. Foreflow does not modify the input dictionary supplied by the caller.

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
