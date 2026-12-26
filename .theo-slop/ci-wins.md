# CI execution time

One opportunity in .github/workflows/ci.yml, job test. Install Poetry
before setup-python using pipx on the runner, then enable the existing
setup-python action's Poetry cache with cache-dependency-path set to
poetry.lock. Keep poetry install --no-interaction to reconcile the restored
environment. Existing action references suffice. No actions.lock change.

Measured that install command twice in this VM using Poetry 2.5.3 and
Python 3.12.14 with a new POETRY_CACHE_DIR, then the same directory.
Shell real times include project installation.

| Environment | Seconds |
| --- | ---: |
| Empty cache and no virtualenv | 3.992 |
| Existing virtualenv, zero dependency operations | 0.716 |
| Gross reduction per warm install | 3.276 |

This single pair estimates the install step only. CI targets 3.14.
Subtract cache restore overhead from 3.276 s for a local break-even
estimate. Verify net savings on a cache hit before adoption. Queue time,
pipx bootstrap and cache transfer are excluded.

The sole job already cancels stale runs by ref and times out at 15 minutes.
There is one pytest invocation, no repeated build and no --max-jobs 1.
