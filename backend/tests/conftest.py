"""Shared fixtures. API and service tests run against a real, migrated PostgreSQL database."""

import io
import os
import tempfile

import numpy as np
import pandas as pd
import psycopg
import pytest
from sqlalchemy.engine import make_url

TEST_URL = os.environ.get(
    "MODELPULSE_TEST_DATABASE_URL",
    "postgresql+psycopg://modelpulse:modelpulse@localhost:5432/modelpulse_test",
)
os.environ.update(
    {
        "MODELPULSE_DATABASE_URL": TEST_URL,
        "MODELPULSE_SECRET_KEY": "test-only-secret-key-0123456789abcdef",
        "MODELPULSE_STORAGE_DIR": tempfile.mkdtemp(prefix="modelpulse-test-"),
        "MODELPULSE_REDIS_URL": "",
        "MODELPULSE_KAFKA_BOOTSTRAP_SERVERS": "",
        "MODELPULSE_LOG_LEVEL": "ERROR",
        "MODELPULSE_REQUESTS_PER_MINUTE": "100000",
        "MODELPULSE_MAX_UPLOAD_MB": "5",
        "MODELPULSE_BOOTSTRAP_ADMIN_EMAIL": "admin@example.com",
        "MODELPULSE_BOOTSTRAP_ADMIN_PASSWORD": "correct-horse-battery",
    }
)

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def database():
    from alembic.config import Config

    from alembic import command

    url = make_url(TEST_URL)
    admin = url.set(drivername="postgresql", database="postgres")
    with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{url.database}"')
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head")


@pytest.fixture(scope="session")
def app(database):
    from modelpulse.main import create_app

    return create_app()


@pytest.fixture
def db(database):
    from modelpulse.db import session_factory

    with session_factory()() as session:
        yield session


@pytest.fixture
def client(app, database):
    """An anonymous client on an empty database that holds one admin."""
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from modelpulse.cli import bootstrap_admin
    from modelpulse.db import get_engine
    from modelpulse.models import Base
    from modelpulse.ratelimit import get_limiter

    with get_engine().begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(Base.metadata.tables)} CASCADE"))
    get_limiter()._local.clear()
    bootstrap_admin()
    with TestClient(app) as c:
        yield c


def login(client, email="admin@example.com", password=PASSWORD):
    r = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin(client):
    client.headers.update(login(client))
    return client


# --- synthetic fixtures: generated for tests only -------------------------------------------


def churn_like(n, seed, shift=0.0):
    """SYNTHETIC. Label depends on x1 and plan; `shift` moves x1 by that many deviations."""
    rng = np.random.default_rng(seed)
    x1 = rng.normal(shift, 1, n)
    plan = rng.choice(["basic", "plus", "pro"], n, p=[0.5, 0.3, 0.2])
    logit = 2.5 * (x1 - shift) + np.where(plan == "basic", 1.0, -1.0)
    y = np.where(rng.random(n) < 1 / (1 + np.exp(-logit)), "yes", "no")
    return pd.DataFrame({"x1": x1, "x2": rng.uniform(0, 10, n), "plan": plan, "y": y})


def csv_file(df, name="data.csv"):
    return {"file": (name, io.BytesIO(df.to_csv(index=False).encode()), "text/csv")}


@pytest.fixture(scope="session")
def pipelines(tmp_path_factory):
    """Two genuinely fitted classification pipelines saved as skops files."""
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    from skops import io as sio

    train, out = churn_like(1500, 1), tmp_path_factory.mktemp("models")
    result = {}
    for name, est in {
        "linear": LogisticRegression(),
        "forest": RandomForestClassifier(30, max_depth=5, random_state=0),
    }.items():
        pre = ColumnTransformer(
            [
                ("num", StandardScaler(), ["x1", "x2"]),
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ["plan"]),
            ]
        )
        x = train[["x1", "x2", "plan"]].astype({"plan": object})
        model = Pipeline([("pre", pre), ("model", est)]).fit(x, train["y"].astype(object))
        path = out / f"{name}.skops"
        sio.dump(model, path)
        result[name] = (model, path)
    return result


class Setup:
    """A registered model with a reference dataset and two versions."""

    def __init__(self, client, pipelines):
        self.client, self.pipelines = client, pipelines
        self.reference = churn_like(1000, 2)
        r = client.post(
            "/api/v1/models",
            json={
                "name": "churn-test",
                "task_type": "classification",
                "config": {"positive_class": "yes"},
            },
        )
        assert r.status_code == 201, r.text
        self.model = r.json()
        r = client.post(
            f"/api/v1/models/{self.model['id']}/reference-datasets",
            files=csv_file(self.reference),
            data={"name": "ref", "target": "y"},
        )
        assert r.status_code == 201, r.text
        self.dataset = r.json()
        self.versions = {n: self._version(n) for n in ("linear", "forest")}

    def _version(self, name):
        r = self.client.post(
            f"/api/v1/models/{self.model['id']}/versions",
            json={
                "version": name,
                "model_type": "test",
                "algorithm": name,
                "framework": "scikit-learn",
                "reference_dataset_id": self.dataset["id"],
            },
        )
        assert r.status_code == 201, r.text
        vid = r.json()["id"]
        with self.pipelines[name][1].open("rb") as f:
            r = self.client.put(f"/api/v1/versions/{vid}/artifact", files={"file": ("m.skops", f)})
        assert r.status_code == 200, r.text
        return vid

    def events(self, df, name="linear", start=None, labels=True, prefix="p"):
        from datetime import UTC, datetime, timedelta

        start = start or datetime.now(UTC) - timedelta(hours=12)
        model = self.pipelines[name][0]
        x = df[["x1", "x2", "plan"]].astype({"plan": object})
        proba = model.predict_proba(x)[:, 1]
        return [
            {
                "prediction_id": f"{prefix}{i}",
                "timestamp": (start + timedelta(seconds=i)).isoformat(),
                "features": {"x1": r.x1, "x2": r.x2, "plan": r.plan},
                "prediction": "yes" if proba[i] > 0.5 else "no",
                "confidence": float(max(proba[i], 1 - proba[i])),
                "latency_ms": 2.0 + i % 5,
                **({"actual": r.y} if labels else {}),
            }
            for i, r in enumerate(df.itertuples())
        ]

    def send(self, events, name="linear"):
        r = self.client.post(
            f"/api/v1/versions/{self.versions[name]}/predictions/batch", json={"events": events}
        )
        return r

    def run(self, name="linear", **body):
        """Queue a run and execute it with the real worker code."""
        from modelpulse.services.monitoring import process_next

        r = self.client.post(f"/api/v1/versions/{self.versions[name]}/runs", json=body)
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "queued"
        while process_next():
            pass
        run = self.client.get(f"/api/v1/runs/{r.json()['id']}").json()
        assert run["status"] == "succeeded", run["error"]
        return run


@pytest.fixture
def setup(admin, pipelines):
    return Setup(admin, pipelines)
