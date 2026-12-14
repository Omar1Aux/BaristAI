"""One process clock and one rule set for live ingestion and historical replay."""

import math
from itertools import pairwise
from statistics import fmean

PHASES = {1: "Brewing", 2: "Flushing", 3: "Steam", 4: "Heating", 5: "Idle"}
MAX_GAP_SECONDS = 5.0
SENSORS = ("temp", "pressure", "flowRate", "totalVolume")


def _number(value: object, key: str) -> float:
    if type(value) not in (int, float) or not -1e12 <= value <= 1e12:
        raise ValueError(f"{key} must be a finite number within +/- 1e12")
    return float(value)


def normalize_reading(row: dict) -> dict:
    """Keep only public telemetry fields. Never map missing samples to zero."""
    if not isinstance(row, dict):
        raise ValueError("reading must be an object")  # noqa: TRY004 - one input error for callers
    segment = row.get("segment_id")
    if type(segment) is not int or segment not in PHASES:
        raise ValueError("segment_id must be an integer from 1 to 5")
    seconds = _number(row.get("time"), "time")
    if seconds < 0:
        raise ValueError("time cannot be negative")

    sample = {"time": seconds, "segment_id": segment}
    for key in SENSORS:
        if key in ("temp", "pressure") and key not in row:
            raise ValueError(f"{key} is required (use null for missing data)")
        value = row.get(key)
        sample[key] = None if value is None else _number(value, key)
    return sample


def _closed_window(window: list[dict]) -> dict:
    duration = window[-1]["time"] - window[0]["time"]
    temp = _mean(window, "temp")
    pressure = _mean(window, "pressure")
    metrics = {
        "temp_avg": round(temp, 2) if temp is not None else None,
        "pressure_avg": round(pressure, 2) if pressure is not None else None,
        "duration": round(duration, 2),
    }

    reasons = []
    if len(window) < 2:
        reasons.append("At least two brewing samples are needed.")
    if temp is None or pressure is None:
        reasons.append("Temperature or pressure data is missing.")
    if any(b["time"] - a["time"] > MAX_GAP_SECONDS for a, b in pairwise(window)):
        reasons.append("A gap between brew samples exceeded five seconds.")
    if reasons:
        return {**metrics, "label": "Insufficient data", "score": None, "feedback": reasons}

    # Score the full-precision values. Tiny floating-point differences from
    # subtracting fractional timestamps must not move an exact boundary.
    score = 100
    feedback = []
    checks = {}
    for key, value, low, high, penalty, name in (
        ("temp", temp, 90, 96, 25, "Mean temperature"),
        ("pressure", pressure, 8.5, 10.5, 30, "Mean pressure"),
        ("duration", duration, 25, 30, 20, "Brew duration"),
    ):
        if value < low and not math.isclose(value, low, abs_tol=1e-9, rel_tol=0):
            checks[key] = "Low"
            feedback.append(f"{name} was below target.")
        elif value > high and not math.isclose(value, high, abs_tol=1e-9, rel_tol=0):
            checks[key] = "High"
            feedback.append(f"{name} was above target.")
        else:
            checks[key] = "In range"
            continue
        score -= penalty
    label = "On target" if score == 100 else "Review" if score >= 50 else "Off target"
    return {
        **metrics,
        "label": label,
        "score": score,
        "checks": checks,
        "feedback": feedback or ["All three measurements were within target."],
    }


def _mean(window: list[dict], key: str) -> float | None:
    if any(row[key] is None for row in window):
        return None
    return fmean(row[key] for row in window)


class Analyzer:
    """State for one ordered process. Start a new instance for a new session."""

    def __init__(self, *, include_segments: bool = True) -> None:
        self._include_segments = include_segments
        self._segments: list[dict] = []
        self._window: list[dict] = []
        self._result: dict | None = None
        self._elapsed = 0.0
        self._finished = False

    def push(self, row: dict, final: bool = False) -> dict:
        if self._finished:
            raise ValueError("process is already complete")
        sample = normalize_reading(row)
        seconds = sample["time"]
        phase = PHASES[sample["segment_id"]]
        if self._segments and seconds <= self._segments[-1]["end"]:
            raise ValueError("time must increase strictly within a process")

        if not self._segments or phase != self._segments[-1]["phase"]:
            if not self._include_segments:
                self._segments.clear()
            self._segments.append({"phase": phase, "start": seconds, "end": seconds})
        else:
            self._segments[-1]["end"] = seconds

        if sample["segment_id"] == 1:
            self._result = None
            self._window.append(sample)
            self._elapsed = seconds - self._window[0]["time"]
        if self._window and (sample["segment_id"] != 1 or final):
            self._result = _closed_window(self._window)
            self._window.clear()

        if self._result is not None:
            state = "complete"
        elif self._window:
            state = "brewing"
        else:
            state = "non_brew" if final else "waiting"
        self._finished = final
        frame = {
            **sample,
            "phase": phase,
            "brew_seconds": self._elapsed,
            "state": state,
            "result": self._result,
        }
        if self._include_segments:
            frame["segments"] = [part.copy() for part in self._segments]
        return frame


def analyze(readings: list[dict], *, complete: bool = True) -> list[dict]:
    """Analyze a full recording or a prefix of one in arrival order."""
    analyzer = Analyzer()
    return [
        analyzer.push(row, final=complete and i == len(readings) - 1)
        for i, row in enumerate(readings)
    ]
