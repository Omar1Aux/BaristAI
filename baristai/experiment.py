"""Offline forecasting benchmark. No live predictions or model artifacts."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .engine import MAX_GAP_SECONDS, PHASES

HORIZON = pd.Timedelta(seconds=5)
SENSORS = ["pressure", "temp", "flowRate"]
COLUMNS = ["process_id", "timestamp", "segment_id", *SENSORS]
FEATURES = ["pressure_mean", "pressure_change", "temp_mean", "temp_change", "flow_mean"]


def synthetic_readings(seed: int = 42) -> pd.DataFrame:
    """Artificial task with a deliberately learnable pressure/flow signal."""
    rng = np.random.default_rng(seed)
    rows = []
    for index in range(80):
        process_id = index + 1
        start = pd.Timestamp("2025-01-01", tz="UTC") + pd.Timedelta(hours=3 * index)
        resistance = rng.uniform(-1, 1)
        duration = round(27 + 8 * resistance + rng.normal(0, 2))
        for sec in range(duration + 1):
            rows.append(
                (
                    process_id,
                    start + pd.Timedelta(seconds=sec),
                    1,
                    9 + resistance + rng.normal(0, 0.6),
                    93 + rng.normal(),
                    2 - 0.5 * resistance + rng.normal(0, 0.3),
                )
            )
    return pd.DataFrame(rows, columns=COLUMNS)


def examples(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Use one first contiguous brew per process and report every exclusion."""
    if not set(COLUMNS).issubset(raw):
        raise ValueError(f"Expected columns {COLUMNS}")
    df = raw[COLUMNS].copy()
    if not isinstance(df.timestamp.dtype, pd.DatetimeTZDtype):
        raise TypeError("Expected timezone-aware timestamps")
    df["timestamp"] = df.timestamp.dt.tz_convert("UTC")
    if df[["process_id", "timestamp", "segment_id"]].isna().any().any():
        raise ValueError("Missing process, timestamp or segment")
    if df.duplicated(["process_id", "timestamp"]).any():
        raise ValueError("Duplicate process/timestamp keys")
    if not pd.api.types.is_integer_dtype(df.process_id) or (df.process_id <= 0).any():
        raise ValueError("Process IDs must be positive integers")
    if not pd.api.types.is_integer_dtype(df.segment_id) or not df.segment_id.isin(PHASES).all():
        raise ValueError("Unknown segment ID")
    df[SENSORS] = df[SENSORS].apply(pd.to_numeric, errors="raise")

    counts = Counter()
    samples = []
    for _, process in df.sort_values("timestamp").groupby("process_id", sort=False):
        brewing = process.segment_id.eq(1).to_numpy(dtype=bool)
        if not brewing.any():
            counts["no_brew"] += 1
            continue
        begin = brewing.argmax()
        length = brewing[begin:].cumprod().sum()
        brew = process.iloc[begin : begin + length]
        start, end = brew.timestamp.iloc[[0, -1]]
        if end - start <= HORIZON:
            counts["too_short"] += 1
            continue
        if brew.timestamp.diff().max() > pd.Timedelta(seconds=MAX_GAP_SECONDS):
            counts["telemetry_gap"] += 1
            continue
        prefix = brew.loc[brew.timestamp <= start + HORIZON, SENSORS]
        if len(prefix) < 2 or not np.isfinite(prefix.to_numpy(dtype=float)).all():
            counts["incomplete_prefix"] += 1
            continue
        samples.append(
            {
                "day": start.normalize(),
                "end": end,
                "duration": (end - start).total_seconds(),
                "pressure_mean": prefix.pressure.mean(),
                "pressure_change": prefix.pressure.iloc[-1] - prefix.pressure.iloc[0],
                "temp_mean": prefix.temp.mean(),
                "temp_change": prefix.temp.iloc[-1] - prefix.temp.iloc[0],
                "flow_mean": prefix.flowRate.mean(),
            }
        )
    return pd.DataFrame(samples, columns=["day", "end", "duration", *FEATURES]), dict(counts)


def split_dates(samples: pd.DataFrame):
    """Expanding training folds followed by a single reserved future block."""
    days = samples.day.sort_values().unique()
    if len(days) < 5:
        raise ValueError("Need at least five distinct UTC brew dates")
    holdout = len(days) * 4 // 5
    for i in range(holdout // 2, holdout + 1):
        # A shot from the previous day may still be running at midnight.
        train = samples[samples.end < days[i]]
        if i == holdout:
            test = samples[samples.day >= days[i]]
        else:
            test = samples[(samples.day == days[i]) & (samples.end < days[holdout])]
            if test.empty:
                raise ValueError("No complete brews for one or more validation dates")
        if len(train) < 10:
            raise ValueError("Need at least ten completed brews in the earliest training fold")
        yield train, test


def evaluate(samples: pd.DataFrame) -> dict:
    folds = list(split_dates(samples))
    train, future = folds.pop()
    models = {
        "median": DummyRegressor(strategy="median"),
        "target_midpoint": DummyRegressor(strategy="constant", constant=27.5),
        "ridge": make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "forest": RandomForestRegressor(n_estimators=100, min_samples_leaf=3, random_state=42),
    }

    def errors(name, splits):
        actual, predicted = [], []
        for fit, check in splits:
            model = clone(models[name]).fit(fit[FEATURES], fit.duration)
            actual.extend(check.duration)
            predicted.extend(model.predict(check[FEATURES]))
        return {
            "mae_seconds": float(mean_absolute_error(actual, predicted)),
            "rmse_seconds": float(root_mean_squared_error(actual, predicted)),
        }

    validation = {name: errors(name, folds) for name in models}
    winner = min(models, key=lambda name: validation[name]["mae_seconds"])
    return {
        "eligible_brews": len(samples),
        "validation_dates": len(folds),
        "validation_brews": sum(len(check) for _, check in folds),
        "validation": validation,
        "selected_by_validation_mae": winner,
        "final_training_brews": len(train),
        "future_dates": future.day.nunique(),
        "future_brews": len(future),
        "future": {
            name: errors(name, [(train, future)])
            for name in dict.fromkeys(["median", "target_midpoint", winner])
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--synthetic", action="store_true", help="Run a generated benchmark")
    source.add_argument("--parquet", type=Path, help="Local authorized raw telemetry file")
    args = parser.parse_args()
    try:
        raw = (
            synthetic_readings()
            if args.synthetic
            else pd.read_parquet(args.parquet, columns=COLUMNS)
        )
        samples, skipped = examples(raw)
        report = {
            "source": "synthetic (generated signal)" if args.synthetic else "local parquet",
            "target": "total brew duration at five seconds",
            "excluded_processes": skipped,
            **evaluate(samples),
        }
    except (ValueError, OSError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
