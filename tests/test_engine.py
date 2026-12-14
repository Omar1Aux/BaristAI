import json
import os

import pytest

from baristai.catalog import load_catalog, profile
from baristai.engine import Analyzer, analyze, normalize_reading


def sample(t, segment=1, **overrides):
    return {"time": t, "segment_id": segment, "temp": 93, "pressure": 9, **overrides}


@pytest.mark.parametrize(
    "process,duration,score,reason",
    [
        (101, 26, 100, "within target"),
        (102, 18, 50, "pressure was below"),
        (103, 34, 50, "pressure was above"),
        (104, 27, 75, "temperature was below"),
        (105, 15, 80, "duration was below"),
        (106, 40, 80, "duration was above"),
    ],
)
def test_synthetic_scenarios(process, duration, score, reason):
    history = analyze(load_catalog()[process])
    start = next(frame for frame in history if frame["phase"] == "Brewing")
    assert start["brew_seconds"] == 0
    result = history[-1]["result"]
    assert history[-1]["state"] == "complete"
    assert result["duration"] == duration
    assert result["score"] == score
    assert reason in " ".join(result["feedback"])
    assert all(f["result"] is None for f in history if f["state"] != "complete")
    assert all(f["result"] == result for f in history if f["state"] == "complete")


def test_demo_is_reproducible():
    from baristai.demo import DEMO, generate

    assert DEMO.read_bytes() == generate().encode("ascii")


def test_non_brew_never_scores():
    history = analyze(load_catalog()[107])
    assert all(frame["result"] is None and frame["brew_seconds"] == 0 for frame in history)
    assert history[0]["state"] == "waiting"
    assert history[-1]["state"] == "non_brew"


def test_prefixes_match_incremental_replay_and_segments_are_immutable_snapshots():
    for rows in load_catalog().values():
        replay = analyze(rows)
        for i, frame in enumerate(replay[:-1]):
            assert analyze(rows[: i + 1], complete=False)[-1] == frame
            assert frame["segments"][-1]["end"] == frame["time"]
        json.dumps(replay, allow_nan=False)


def test_capture_can_skip_segment_history():
    rows = load_catalog()[103]
    stream = Analyzer(include_segments=False)
    for i, frame in enumerate(analyze(rows)):
        frame.pop("segments")
        assert frame == stream.push(rows[i], final=i == len(rows) - 1)


def test_fractional_brew_preserves_final_result_through_postbrew():
    frames = analyze([sample(0, 5), sample(0.9), sample(2.237), sample(3, 4), sample(5, 2)])
    assert [f["state"] for f in frames] == ["waiting", "brewing", "brewing", "complete", "complete"]
    assert frames[3]["result"]["duration"] == 1.34
    assert frames[4]["result"] == frames[3]["result"]
    assert frames[4]["brew_seconds"] == pytest.approx(1.337)


def test_multiple_windows_reset_the_clock_and_exclude_gaps():
    rows = [sample(0), sample(2), sample(3, 5), sample(30), sample(31)]
    frames = analyze(rows)
    assert frames[2]["result"]["duration"] == 2
    assert frames[3]["result"] is None
    assert frames[3]["brew_seconds"] == 0
    assert frames[4]["result"]["duration"] == 1
    assert profile({1: rows})["brew_windows"] == 2


@pytest.mark.parametrize("pressure,temp,duration", [(8.5, 90, 25), (10.5, 96, 30)])
def test_boundaries_are_inclusive(pressure, temp, duration):
    samples = [sample(0.1 + t, pressure=pressure, temp=temp) for t in range(duration + 1)]
    assert analyze(samples)[-1]["result"]["score"] == 100


@pytest.mark.parametrize(
    "rows",
    [
        [sample(0)],
        [sample(0, pressure=None), sample(2)],
        [sample(0), sample(2, temp=None)],
        [sample(0), sample(5.1)],
    ],
)
def test_insufficient_data_is_never_zero_filled_or_scored(rows):
    result = analyze(rows)[-1]["result"]
    assert result["label"] == "Insufficient data"
    assert result["score"] is None
    assert profile({1: rows})["unscored_windows"] == 1


@pytest.mark.parametrize(
    "row",
    [
        None,
        {},
        {"segment_id": 1, "time": 0, "temp": 93},
        sample(0, True),
        sample(-1),
        sample(0, 6),
        sample(0, pressure="9"),
        sample(0, temp=float("nan")),
        sample(0, flowRate=float("inf")),
        sample(0, pressure=10**400),
    ],
)
def test_invalid_readings(row):
    with pytest.raises(ValueError):
        normalize_reading(row)


def test_duplicate_time_does_not_change_state_and_final_is_terminal():
    analyzer = Analyzer()
    analyzer.push(sample(0))
    with pytest.raises(ValueError):
        analyzer.push(sample(0, 5), final=True)
    assert analyzer.push(sample(5), final=True)["result"]["duration"] == 5
    with pytest.raises(ValueError):
        analyzer.push(sample(6))


def test_malformed_catalog_never_falls_back_to_demo(tmp_path):
    path = tmp_path / "input.csv"
    with pytest.raises(FileNotFoundError):
        load_catalog(path)
    path.write_text("process_id,time,segment_id,temp,pressure\n1,0,1,93,9\n1,0,1,93,9\n")
    with pytest.raises(ValueError, match="row 3"):
        load_catalog(path)


def test_parquet_contract(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    path = tmp_path / "fixture.parquet"
    rows = pd.DataFrame(
        {
            "process_id": [1, 1],
            "timestamp": pd.date_range("2020-01-01", periods=2, freq="1150ms", tz="UTC"),
            "segment_id": [1, 1],
            "temp": [None, 93],
            "pressure": [8.8, 8.7],
        }
    )
    rows.to_parquet(path)
    records = load_catalog(path)[1]
    assert records[1]["time"] == 1.15
    assert records[0]["temp"] is None and records[1]["flowRate"] is None
    rows.iloc[::-1].to_parquet(path)
    with pytest.raises(ValueError, match="strictly"):
        load_catalog(path)


@pytest.mark.skipif(not os.getenv("BARISTAI_PRIVATE_DATA"), reason="no private reference recording")
def test_private_reference_parity():
    catalog = load_catalog(os.environ["BARISTAI_PRIVATE_DATA"])
    stats = profile(catalog)
    assert stats["processes"] == len(catalog)
    assert stats["non_brew_processes"] > 0
    assert stats["brew_windows"] + stats["non_brew_processes"] == len(catalog)
    assert stats["unscored_windows"] == 0
    for rows in catalog.values():
        incremental = Analyzer()
        frames = analyze(rows)
        for i, row in enumerate(rows):
            assert incremental.push(row, final=i == len(rows) - 1) == frames[i]
        brew = [r for r in rows if r["segment_id"] == 1]
        if not brew:
            assert all(f["result"] is None for f in frames)
        else:
            assert frames[-1]["result"]["duration"] == round(brew[-1]["time"] - brew[0]["time"], 2)
