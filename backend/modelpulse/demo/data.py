"""Public datasets for the demo, pinned by commit and verified by checksum."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import httpx
import pandas as pd


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    sha256: str
    credit: str


TELCO = Source(
    "telco_churn.csv",
    "https://raw.githubusercontent.com/IBM/telco-customer-churn-on-icp4d/"
    "d5371f5d83a446ad5673cbcca3b814b926491f8a/data/Telco-Customer-Churn.csv",
    "16320c9c1ec72448db59aa0a26a0b95401046bef5d02fd3aeb906448e3055e91",
    "IBM Telco Customer Churn sample dataset",
)
BIKES = Source(
    "bike_hourly.csv",
    "https://raw.githubusercontent.com/udacity/deep-learning-v2-pytorch/"
    "83d69f31047c0daa0d24c500eb3ba850c3380f89/project-bikesharing/Bike-Sharing-Dataset/hour.csv",
    "e03de4ee4ef4dc376ac6e04bf829673c6269e8eba5c60fa121640fa2f829504f",
    "UCI Bike Sharing (Fanaee-T and Gama, 2013), Capital Bikeshare Washington DC, 2011-2012",
)


def fetch(source: Source, cache: Path) -> Path:
    path = cache / source.name
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        response = httpx.get(source.url, timeout=60, follow_redirects=True)
        response.raise_for_status()
        path.write_bytes(response.content)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != source.sha256:
        path.unlink()
        raise RuntimeError(f"{source.name} does not match its expected checksum; deleted it.")
    return path


CHURN_NUMERIC = ["tenure", "MonthlyCharges", "TotalCharges"]


def load_churn(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str).drop(columns=["customerID"])
    for c in CHURN_NUMERIC:  # TotalCharges is blank for customers in their first month
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


def load_bikes(path: Path) -> pd.DataFrame:
    # `casual` and `registered` add up to the target, so they are left out as leakage.
    df = pd.read_csv(path)
    keep = [
        "season", "mnth", "hr", "holiday", "weekday", "workingday", "weathersit",
        "temp", "atemp", "hum", "windspeed",
    ]  # fmt: skip
    out = df[keep].astype(float)
    out["cnt"] = df["cnt"].astype(float)
    out["year"] = df["yr"] + 2011
    return out
