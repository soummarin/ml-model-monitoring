import io
import pickle
import zipfile

import numpy as np
import pytest
import xgboost as xgb

from tests.conftest import churn_like

API = "/api/v1"


@pytest.fixture
def model_id(admin):
    return admin.post(f"{API}/models", json={"name": "m", "task_type": "classification"}).json()[
        "id"
    ]


def upload(client, model_id, content, **data):
    body = content if isinstance(content, bytes) else content.encode()
    return client.post(
        f"{API}/models/{model_id}/reference-datasets",
        files={"file": ("../../etc/passwd.csv", io.BytesIO(body), "text/csv")},
        data={"name": "d", **data},
    )


@pytest.mark.parametrize(("content", "message"), [
    ("", "empty"),
    ("a,b\n", "no rows"),
    ("a,a\n1,2\n", "Duplicate column"),
    ("a,\n1,2\n", "needs a name"),
    ("a,b\n1,2\n1\n", "Line 3 has 1 values"),
    ("a,b\n1,2,3\n", "Line 2 has 3 values"),
    ('a,b\n"1,2\n', "not valid CSV"),
    (b"a,b\n\xff\xfe,1\n", "UTF-8"),
    ("a,y\n,x\n,z\n", "no values"),
])  # fmt: skip
def test_malformed_files_are_rejected(admin, model_id, content, message):
    r = upload(admin, model_id, content)
    assert r.status_code == 422 and message in r.json()["error"]["message"]
    assert admin.get(f"{API}/datasets").json() == []


def test_oversized_upload(admin, model_id):
    r = upload(admin, model_id, b"a\n" + b"1\n" * (3 << 20))
    assert r.status_code == 413


def test_schema_profile_and_safe_filename(admin, model_id):
    rows = ["num,cat,flag,y"] + [f"{i},{'ab'[i % 2]},{i % 2},{'yn'[i % 2]}" for i in range(40)]
    rows += ["3.5, ,1,y", rows[1]]
    d = upload(admin, model_id, "\n".join(rows), target="y", categorical="flag").json()
    kinds = {f["name"]: f["kind"] for f in d["schema"]["features"]}
    assert kinds == {"num": "numeric", "cat": "categorical", "flag": "categorical"}
    assert d["schema"]["classes"] == ["n", "y"]
    assert d["profile"]["duplicate_rows"] == 1 and d["profile"]["missing_cells"] == 1
    assert "/" not in d["filename"]


def test_identifiers_must_be_ignored_explicitly(admin, model_id):
    body = "id,x,y\n" + "\n".join(f"user-{i},{i},{'ab'[i % 2]}" for i in range(500))
    assert "identifier" in upload(admin, model_id, body, target="y").json()["error"]["message"]
    assert upload(admin, model_id, body, target="y", ignore="id").status_code == 201


def test_regression_target_must_be_numeric(admin):
    mid = admin.post(f"{API}/models", json={"name": "r", "task_type": "regression"}).json()["id"]
    r = upload(admin, mid, "x,y\n1,low\n2,high\n", target="y")
    assert r.status_code == 422 and "numeric target" in r.json()["error"]["message"]


# --- artifacts ------------------------------------------------------------------------------


def new_version(setup, **kw):
    r = setup.client.post(
        f"{API}/models/{setup.model['id']}/versions",
        json={
            "version": "x",
            "model_type": "t",
            "algorithm": "a",
            "framework": "f",
            "reference_dataset_id": setup.dataset["id"],
            **kw,
        },
    )
    return r.json()["id"]


def put(setup, vid, name, body):
    return setup.client.put(f"{API}/versions/{vid}/artifact", files={"file": (name, body)})


class Exploit:
    def __reduce__(self):
        return (print, ("executed",))


def test_pickle_is_refused(setup):
    vid = new_version(setup)
    r = put(setup, vid, "model.pkl", pickle.dumps(Exploit()))
    assert r.status_code == 422 and "execute code" in r.json()["error"]["message"]
    assert put(setup, vid, "model.skops", pickle.dumps(Exploit())).status_code == 422


def test_untrusted_types_in_skops_are_refused(setup):
    from sklearn.preprocessing import FunctionTransformer
    from skops import io as sio

    body = sio.dumps(FunctionTransformer(np.vectorize(str)))
    r = put(setup, new_version(setup), "m.skops", body)
    assert r.status_code == 422 and "not trusted" in r.json()["error"]["message"]


def test_tree_with_out_of_range_indices_is_refused(setup, pipelines):
    """A crafted tree would otherwise make compiled prediction code read arbitrary memory."""
    src, out = io.BytesIO(pipelines["forest"][1].read_bytes()), io.BytesIO()
    tampered = 0
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out, "w") as b:
        for item in a.infolist():
            data = a.read(item)
            if item.filename.endswith(".npy"):
                arr = np.load(io.BytesIO(data), allow_pickle=False)
                if arr.dtype.names and "left_child" in arr.dtype.names and not tampered:
                    arr["left_child"][0] = 10_000_000
                    buf = io.BytesIO()
                    np.save(buf, arr)
                    data, tampered = buf.getvalue(), 1
            b.writestr(item, data)
    assert tampered
    r = put(setup, new_version(setup), "m.skops", out.getvalue())
    assert r.status_code == 422 and "node indices" in r.json()["error"]["message"]


def test_artifact_must_match_the_schema_and_is_immutable(setup, pipelines, tmp_path):
    x = churn_like(100, 1)[["x1", "x2"]]
    m = xgb.XGBClassifier(n_estimators=2).fit(x.to_numpy(), (x["x1"] > 0).astype(int))
    m.save_model(tmp_path / "m.json")
    r = put(setup, new_version(setup), "m.json", (tmp_path / "m.json").read_bytes())
    assert r.status_code == 422 and "preprocessing" in r.json()["error"]["message"]
    body = pipelines["linear"][1].read_bytes()
    assert put(setup, setup.versions["linear"], "m.skops", body).status_code == 409


def test_storage_key_is_not_exposed(setup):
    v = setup.client.get(f"{API}/versions/{setup.versions['linear']}").json()
    assert "key" not in v["artifact"] and len(v["artifact"]["sha256"]) == 64


def test_duplicate_names_conflict(setup):
    c = setup.client
    body = {"name": "churn-test", "task_type": "classification"}
    assert c.post(f"{API}/models", json=body).status_code == 409
    r = c.patch(f"{API}/models/{setup.model['id']}", json={"config": {"positive_class": "maybe"}})
    assert r.status_code == 422
