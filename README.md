<p align="center"><img src="docs/assets/banner.png" alt="foreflow: Run AWS Step Functions style state machines on your own computer" width="880"></p>
<p align="center"><strong>Run AWS Step Functions style state machines on your own computer</strong></p>
<p align="center"><a href="LICENSE"><img src="https://img.shields.io/github/license/conao3/python-foreflow" alt="License"></a> <a href="https://github.com/conao3/python-foreflow/stargazers"><img src="https://img.shields.io/github/stars/conao3/python-foreflow?style=flat" alt="GitHub stars"></a></p>
<p align="center"><a href="#installation">Installation</a> | <a href="#quick-start">Quick Start</a> | <a href="#features">Features</a> | <a href="#license">License</a></p>

Testing AWS Step Functions workflows locally often involves cloud deployments or heavy container emulators. `foreflow` runs a subset of Amazon States Language YAML and JSON state machines directly in Python, binding state resources to typed Pydantic functions.

## Installation

Clone the repository and install dependencies with Poetry:

```bash
git clone https://github.com/conao3/python-foreflow.git
cd python-foreflow
poetry install
```

## Quick Start

Bind a local Python handler with `@app.resource(...)` and execute a state machine definition:

```python
from pydantic import BaseModel
from foreflow import Foreflow

app = Foreflow()


class GreetInput(BaseModel):
    name: str


class GreetOutput(BaseModel):
    message: str


@app.resource("Local::Greet")
def greet(payload: GreetInput) -> GreetOutput:
    return GreetOutput(message=f"Hello, {payload.name}!")


machine = {
    "StartAt": "Greet",
    "States": {
        "Greet": {
            "Type": "Task",
            "Resource": "Local::Greet",
            "End": True,
        }
    },
}

result = app.execute(machine, {"name": "Alice"})
print(result)
```

Output:

```python
{'message': 'Hello, Alice!'}
```

Pass a custom clock via `Foreflow(clock=...)` to test `Wait` states deterministically.

## Features

- State types: `Task`, `Pass`, `Choice`, `Parallel`, `Map`, `Wait`, `Succeed`, and `Fail`
- Data flow: `InputPath`, `Parameters` (`$` JSONPath references), and `ResultSelector`
- Typed Python resource handlers validated with Pydantic models
- Static transition cycle validation before execution
- Injectable clock (`Foreflow(clock=...)`) for fast unit tests

## License

Apache-2.0. See [LICENSE](LICENSE) for details.
