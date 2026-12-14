"""Load public CSV simulations or an explicitly selected local Parquet source."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from .engine import SENSORS, Analyzer, normalize_reading

DEMO = Path(__file__).resolve().parents[1] / "demo_shots.csv"
Catalog = dict[int, list[dict]]


def _insert(catalog: Catalog, process_id: int, row: dict) -> None:
    if process_id <= 0:
        raise ValueError("process_id must be positive")
    sample = normalize_reading(row)
    rows = catalog.setdefault(process_id, [])
    if rows and sample["time"] <= rows[-1]["time"]:
        raise ValueError("timestamps must increase strictly within a process")
    rows.append(sample)


def _csv(path: Path) -> Catalog:
    catalog: Catalog = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"process_id", "time", "segment_id", "temp", "pressure"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("missing required CSV columns")
        for line, row in enumerate(reader, 2):
            try:
                sample = {key: float(row[key]) if row.get(key) else None for key in SENSORS}
                sample.update(time=float(row["time"]), segment_id=int(row["segment_id"]))
                _insert(catalog, int(row["process_id"]), sample)
            except (TypeError, ValueError):
                raise ValueError(f"invalid reading on CSV row {line}") from None
    if not catalog:
        raise ValueError("empty CSV source")
    return catalog


def _parquet(path: Path) -> Catalog:
    """Convert absolute UTC timestamps to elapsed seconds per process."""
    try:
        import pandas as pd
        import pyarrow.parquet as pq
    except ImportError:
        raise RuntimeError("install the analytics extra to load Parquet") from None

    fields = pq.read_schema(path).names
    required = ["process_id", "timestamp", "segment_id", "temp", "pressure"]
    if not set(required).issubset(fields):
        raise ValueError("missing required Parquet columns")
    columns = required + [key for key in ("flowRate", "totalVolume") if key in fields]
    data = pd.read_parquet(path, columns=columns, engine="pyarrow")
    if data.empty:
        raise ValueError("empty Parquet source")
    for key in ("process_id", "segment_id"):
        if not pd.api.types.is_integer_dtype(data[key]) or data[key].isna().any():
            raise ValueError(f"{key} must contain integers")
    if not pd.api.types.is_datetime64_any_dtype(data.timestamp):
        raise ValueError("timestamp must be a datetime column")
    if data.timestamp.dt.tz is None or data.timestamp.isna().any():
        raise ValueError("timestamps must be present and timezone-aware")
    data["timestamp"] = data.timestamp.dt.tz_convert("UTC")
    for key in SENSORS:
        if key not in data:
            data[key] = None
        elif not pd.api.types.is_numeric_dtype(data[key]) or pd.api.types.is_bool_dtype(data[key]):
            raise ValueError(f"{key} must be a numeric sensor column")

    catalog: Catalog = {}
    for pid, group in data.groupby("process_id", sort=True):
        if not group.timestamp.is_monotonic_increasing:
            raise ValueError("timestamps must increase strictly within a process")
        start = group.timestamp.iloc[0]
        group = group.assign(time=(group.timestamp - start).dt.total_seconds())
        for row in group[["time", "segment_id", *SENSORS]].to_dict("records"):
            for key in SENSORS:
                row[key] = None if pd.isna(row[key]) else float(row[key])
            _insert(catalog, int(pid), row)
    return catalog


def load_catalog(path: str | Path | None = None) -> Catalog:
    source = DEMO if path is None else Path(path)
    if source.suffix.lower() == ".csv":
        return _csv(source)
    if source.suffix.lower() == ".parquet":
        return _parquet(source)
    raise ValueError("expected a CSV or Parquet file")


def profile(catalog: Catalog) -> dict:
    """Report quality and inclusion counts without writing individual observations."""
    missing = dict.fromkeys(SENSORS, 0)
    count = brews = skipped = non_brew = 0
    max_gap = 0.0
    for rows in catalog.values():
        analyzer = Analyzer(include_segments=False)
        for i, row in enumerate(rows):
            frame = analyzer.push(row, final=i == len(rows) - 1)
            count += 1
            for key in missing:
                missing[key] += frame[key] is None
            if i:
                max_gap = max(max_gap, frame["time"] - rows[i - 1]["time"])
            if frame["state"] == "non_brew":
                non_brew += 1
            if frame["result"] and (
                row["segment_id"] == 1 or (i and rows[i - 1]["segment_id"] == 1)
            ):
                brews += 1
                skipped += frame["result"]["score"] is None
    return {
        "processes": len(catalog),
        "readings": count,
        "non_brew_processes": non_brew,
        "brew_windows": brews,
        "unscored_windows": skipped,
        "missing": missing,
        "max_gap_seconds": round(max_gap, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?", default=DEMO)
    source = parser.parse_args().source
    try:
        summary = profile(load_catalog(source))
        with source.open("rb") as stream:
            summary["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
