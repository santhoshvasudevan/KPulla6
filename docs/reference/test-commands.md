# Test commands

| Command | Scope |
|---------|--------|
| `make test-backend` | pytest, SQLite (`DJANGO_TEST_USE_SQLITE=1`). Does not source `.env`. Incomplete DB-target probes isolate ambient dotenv. The disposable replace launcher refuses non-harness or foreign scripts, then may hide already-running dev runservers; production fail-closed and unfiltered replace guards are unchanged, including a runserver that starts during the test. |
| `cd frontend && npm test -- --run` | Vitest |
| `make test` | Backend + frontend |
| `make test-critical` | Curated golden flows |

Add tests with every logic/API/UI change. See [workflows.md](../workflows.md) § TDD.

Agent expectation: root `AGENTS.md`
