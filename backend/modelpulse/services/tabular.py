"""CSV parsing, schema inference and profiling. Strict by design: bad files are rejected."""

import csv
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from modelpulse.config import get_settings
from modelpulse.engines import stats
from modelpulse.errors import Invalid

# Column names with a fixed meaning in uploaded files.
RESERVED = ("prediction_id", "timestamp", "prediction", "confidence", "actual", "latency_ms")
MAX_CATEGORIES_STORED = 200


def label_text(v: Any) -> str:
    """Canonical text for a class label or category: 1, 1.0 and '1' are the same label."""
    if isinstance(v, bool | np.bool_):
        return str(bool(v))
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def read_csv(path: Path) -> pd.DataFrame:
    """Parse to text columns, with blank cells as missing. Raises Invalid on any malformation."""
    s = get_settings()
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, strict=True)
            header = [h.strip() for h in next(reader, [])]
            if not header or not any(header):
                raise Invalid("The file has no header row.")
            if any(not h for h in header):
                raise Invalid("Every column needs a name; the header contains an empty one.")
            dupes = sorted({h for h in header if header.count(h) > 1})
            if dupes:
                raise Invalid(f"Duplicate column names: {', '.join(dupes)}.")
            if len(header) > s.max_csv_columns:
                raise Invalid(f"{len(header)} columns; the limit is {s.max_csv_columns}.")
            n = 0
            for row in reader:
                if not row:
                    continue
                n += 1
                if len(row) != len(header):
                    raise Invalid(
                        f"Line {reader.line_num} has {len(row)} values but the header has "
                        f"{len(header)} columns."
                    )
                if n > s.max_csv_rows:
                    raise Invalid(f"More than {s.max_csv_rows:,} rows.")
            if n == 0:
                raise Invalid("The file has a header but no rows.")
    except UnicodeDecodeError as exc:
        raise Invalid("The file is not UTF-8 text. Export it as a UTF-8 CSV.") from exc
    except csv.Error as exc:
        raise Invalid(f"The file is not valid CSV: {exc}.") from exc
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig", skip_blank_lines=True)
    df.columns = pd.Index(header)
    df = df.astype(object)
    for c in df.columns:
        text = df[c].where(df[c].isna(), df[c].astype(str).str.strip())
        df[c] = text.where(text.notna() & (text != ""), None)
    return df


def to_number(col: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return (floats, mask of non-missing cells that are not finite numbers)."""
    num = pd.to_numeric(col, errors="coerce").astype(float)
    num = num.where(np.isfinite(num))
    return num, col.notna() & num.isna()


def infer_schema(
    df: pd.DataFrame,
    *,
    target: str | None,
    categorical: list[str],
    ignore: list[str],
    task: str,
) -> dict[str, Any]:
    named = [c for c in [target, *categorical, *ignore] if c]
    unknown = [c for c in named if c not in df.columns]
    if unknown:
        raise Invalid(f"These columns are not in the file: {', '.join(unknown)}.")
    if target in categorical or target in ignore:
        raise Invalid("The target column cannot also be a feature or an ignored column.")
    reserved = {c for c in RESERVED if c in df.columns and c != target}
    features = []
    for c in df.columns:
        if c == target or c in reserved or c in ignore:
            continue
        values = df[c].dropna()
        if values.empty:
            raise Invalid(f"Column '{c}' has no values. Remove it or list it as ignored.")
        numeric = c not in categorical and not to_number(df[c])[1].any()
        if not numeric and values.nunique() > max(MAX_CATEGORIES_STORED, 0.5 * len(values)):
            raise Invalid(
                f"Column '{c}' looks like an identifier or free text ({values.nunique()} distinct "
                "values). List it as ignored."
            )
        features.append(
            {
                "name": c,
                "kind": "numeric" if numeric else "categorical",
                "nullable": bool(df[c].isna().any()),
            }
        )
    if not features:
        raise Invalid("No feature columns are left after removing the target and ignored columns.")
    schema: dict[str, Any] = {
        "features": features,
        "target": target,
        "ignored": ignore,
        "prediction": "prediction" if "prediction" in reserved else None,
        "confidence": "confidence" if "confidence" in reserved else None,
        "classes": None,
    }
    for role in ("target", "prediction"):
        name = schema[role]
        if not name:
            continue
        if df[name].isna().any():
            raise Invalid(f"The {role} column '{name}' has missing values.")
        if task == "regression" and to_number(df[name])[1].any():
            raise Invalid(f"Regression needs a numeric {role}, but '{name}' contains text.")
    if task == "classification" and target:
        classes = sorted(df[target].map(label_text).unique())
        if len(classes) > 100:
            raise Invalid(f"The target has {len(classes)} distinct values; is this a regression?")
        if len(classes) < 2:
            raise Invalid("The target has only one class.")
        schema["classes"] = classes
    if schema["confidence"]:
        num, bad = to_number(df["confidence"])
        if bad.any() or ((num < 0) | (num > 1)).any():
            raise Invalid("The confidence column must hold numbers between 0 and 1.")
    return schema


def kinds(schema: dict[str, Any]) -> dict[str, str]:
    return {f["name"]: f["kind"] for f in schema["features"]}


def typed_features(df: pd.DataFrame, schema: dict[str, Any]) -> pd.DataFrame:
    """Feature frame with floats for numeric columns and text (or None) for categories."""
    out = {}
    for name, kind in kinds(schema).items():
        if kind == "numeric":
            out[name] = pd.to_numeric(df[name], errors="coerce").astype(float)
        else:
            col = df[name].astype(object)
            out[name] = pd.Series(
                [None if pd.isna(v) else label_text(v) for v in col], index=df.index, dtype=object
            )
    return pd.DataFrame(out)


def profile(df: pd.DataFrame, schema: dict[str, Any]) -> dict[str, Any]:
    kind_of = kinds(schema)
    columns, warnings = [], []
    for c in df.columns:
        role = (
            "target"
            if c == schema["target"]
            else "ignored"
            if c in schema["ignored"]
            else "feature"
            if c in kind_of
            else "reserved"
        )
        values = df[c].dropna()
        num, bad = to_number(df[c])
        kind = kind_of.get(c, "categorical" if bad.any() or values.empty else "numeric")
        info: dict[str, Any] = {
            "name": c,
            "role": role,
            "kind": kind,
            "missing": int(df[c].isna().sum()),
            "missing_share": float(df[c].isna().mean()),
            "distinct": int(values.nunique()),
        }
        if kind == "numeric":
            x = num.dropna().to_numpy()
            info["summary"] = stats.summary(x)
            if len(x):
                counts, edges = np.histogram(x, bins=min(20, max(2, len(np.unique(x)))))
                info["histogram"] = {"edges": edges.tolist(), "counts": counts.tolist()}
        else:
            top = values.astype(str).value_counts().head(20)
            info["top_values"] = [{"value": str(k), "count": int(v)} for k, v in top.items()]
            if 0 < bad.sum() < 0.05 * len(values):
                warnings.append(
                    f"'{c}' is almost numeric: {int(bad.sum())} values are not numbers, so it is "
                    "treated as categorical."
                )
        if role == "feature" and values.nunique() == 1:
            warnings.append(f"'{c}' has a single value and carries no information.")
        if role == "feature" and info["missing_share"] > 0.3:
            warnings.append(f"'{c}' is {info['missing_share']:.0%} missing.")
        columns.append(info)
    duplicates = int(df.duplicated().sum())
    if duplicates:
        warnings.append(f"{duplicates} fully duplicated rows.")
    return {
        "columns": columns,
        "duplicate_rows": duplicates,
        "missing_cells": int(df.isna().sum().sum()),
        "warnings": warnings,
    }
