# Development guide

Set up the project with the README's local development steps first.

## Layout

```text
backend/modelpulse/   application package (see ARCHITECTURE.md for the layers)
backend/alembic/      database migrations
backend/tests/        unit, database and API tests
frontend/src/         pages, charts, ui components, API client
frontend/e2e/         browser workflow test
airflow/dags/         scheduled monitoring
docs/                 documentation
```

## Tests

**Backend.** `uv run pytest` creates and migrates a `modelpulse_test` database on
`localhost:5432`, so the role needs `CREATEDB`. Use `MODELPULSE_TEST_DATABASE_URL` for another
server. The named database is dropped and recreated, so never point it at one you want to keep.

- Statistics are checked against hand calculations, SciPy, scikit-learn and Evidently.
- API tests use a migrated database, real fitted models and the real worker code.
- `test_models_match_migrations` fails when a model changes without a migration.
- Set `MODELPULSE_TEST_KAFKA=localhost:9092` to test against a real broker. Without it, librdkafka's
  mock broker is used. It speaks the Kafka protocol but is not Kafka.

**Frontend.** `npm test` covers components and API behaviour with mocked responses.

**End to end.** `npm run e2e` drives a browser through the ten-step workflow with no mocks. Start the
stack first. It creates a model named `e2e-<timestamp>`.

| Variable | Default |
| --- | --- |
| `E2E_BASE_URL` | `http://localhost:4173` (`npm run build && npm run preview`) |
| `E2E_EMAIL`, `E2E_PASSWORD` | `admin@example.com`, `local-admin-password` |
| `E2E_CHROME` | Path to an installed Chrome. Otherwise run `npx playwright install chromium` |

## Common changes

**Database.** Edit `models.py`, then run
`uv run alembic revision --autogenerate --rev-id 0002 -m "describe it"`. Review the file, because
autogenerate misses some changes, such as the circular key between datasets and versions.

**Alert rule.** Add the value to `AlertKind`, a default in `services/registry.py`, the check in
`services/alerts.py`, and a migration for the check constraint and existing models.

**Explainable model type.** Add the class to `engines/explain.py` with a test that its values
reproduce the model output. If skops reports a new type, review it before adding it to
`TRUSTED_EXTRA` in `services/artifacts.py`.

**Airflow DAG.** Test it with a real run while the API and worker are up:
`MODELPULSE_API_KEY=... airflow dags test modelpulse_daily_monitoring`.

## Before a pull request

```bash
make format lint test
```

CI repeats these checks. It does not run the browser test, build the images or start a real Kafka
broker: run those by hand before a release.
