import json
import sys

import pandas as pd
import pytest

from baristai.experiment import FEATURES, evaluate, examples, main, split_dates, synthetic_readings


@pytest.fixture(scope="module")
def raw():
    return synthetic_readings()


def test_target_uses_clock_but_features_stop_at_five_seconds(raw):
    brew = raw[raw.process_id == 1].copy()
    before, _ = examples(brew)
    brew.loc[6:, ["pressure", "temp", "flowRate"]] = 5000
    brew.loc[brew.index[-1], "timestamp"] += pd.Timedelta(milliseconds=400)
    after, _ = examples(brew.sample(frac=1, random_state=1))
    pd.testing.assert_frame_equal(before[FEATURES], after[FEATURES])
    assert after.duration.iat[0] == pytest.approx(before.duration.iat[0] + 0.4)
    assert before.pressure_change.iat[0] == pytest.approx(brew.pressure[5] - brew.pressure[0])


def test_only_first_contiguous_brew_used(raw):
    process = raw[raw.process_id == 1].copy()
    process.loc[:1, "segment_id"] = 4
    process.loc[12, "segment_id"] = 5
    frame, _ = examples(process)
    assert frame.duration.to_list() == [9]


def test_invalid_and_incomplete_windows(raw):
    process = raw[raw.process_id == 1].copy()
    with pytest.raises(ValueError, match="Duplicate"):
        examples(pd.concat([process, process]))
    with pytest.raises(ValueError, match="Unknown segment"):
        examples(process.assign(segment_id=8))
    with pytest.raises(TypeError, match="timezone-aware"):
        examples(process.assign(timestamp=process.timestamp.dt.tz_localize(None)))
    assert examples(process.assign(segment_id=4))[1] == {"no_brew": 1}
    assert examples(process.iloc[:6])[1] == {"too_short": 1}
    assert examples(process.drop(index=range(3, 8)))[1] == {"telemetry_gap": 1}
    process.loc[1, "temp"] = float("nan")
    assert examples(process)[1] == {"incomplete_prefix": 1}


def test_date_folds_and_cross_midnight_boundaries(raw):
    data, _ = examples(raw)
    # One previous-day outcome is unavailable until after the holdout begins.
    data.loc[63, "end"] = data.loc[64, "end"]
    folds = list(split_dates(data))
    _, holdout = folds[-1]
    assert len(holdout) == 16
    checked = set()
    for training, check in folds:
        assert training.end.max() < check.day.min()
        assert checked.isdisjoint(check.index)
        assert 63 not in training.index and 63 not in check.index
        checked.update(check.index)


def test_reject_insufficient_data(raw):
    data, _ = examples(raw)
    with pytest.raises(ValueError, match="five distinct"):
        evaluate(data.iloc[:32])
    with pytest.raises(ValueError, match="ten completed"):
        evaluate(data.iloc[::8])


def test_holdout_target_cannot_change_selection(raw):
    data, _ = examples(raw)
    before = evaluate(data)
    data.loc[64:, "duration"] += 100
    after = evaluate(data)
    assert after["validation"] == before["validation"]
    assert after["selected_by_validation_mae"] == before["selected_by_validation_mae"]
    assert after["future"] != before["future"]


@pytest.mark.parametrize("flag", ["--synthetic", "--parquet"])
def test_cli(flag, monkeypatch, capsys, tmp_path, raw):
    args = ["experiment", flag]
    if flag == "--parquet":
        path = tmp_path / "test.parquet"
        raw.to_parquet(path, index=False)
        args.append(str(path))
    monkeypatch.setattr(sys, "argv", args)
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["source"] == (
        "local parquet" if flag == "--parquet" else "synthetic (generated signal)"
    )
    assert report["eligible_brews"] == 80
    assert report["validation_brews"] == 32
    assert report["future_brews"] == 16
    assert report["selected_by_validation_mae"] in report["future"]
