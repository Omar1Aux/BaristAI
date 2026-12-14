# Forecasting brew duration at five seconds

Can the first five seconds of sensor readings predict when the recorded brewing phase will end? This offline experiment predicts its **total duration in seconds**. The dashboard uses deterministic target checks. There are no sensory labels, model files or model calls in the dashboard.

## Reproduce the synthetic benchmark

Run from the repository root with [uv](https://docs.astral.sh/uv/).

```sh
uv run --locked --extra analytics python -m baristai.experiment --synthetic
uv run --locked --extra analytics pytest -q tests/test_experiment.py
```

The generator produces 80 artificial brews across ten UTC dates using seed 42. A simulated resistance variable affects pressure, flow and duration. This creates a signal by design so reviewers can test the entire training and evaluation path. These figures describe only that generator.

| Candidate | Validation MAE in seconds | Future MAE in seconds |
|---|---:|---:|
| Median training duration | 3.88 | 3.94 |
| Fixed target midpoint of 27.5 s | 4.31 | 3.75 |
| Standardized ridge regression | 2.07 | — |
| Random forest regression | 1.88 | 2.65 |

This reference run used 32 validation examples across four dates and 16 final examples across two later dates. The forest had the lowest validation error. Its final error increased by 0.77 s. Only the selected candidate and the two baselines see the final evaluation block. The numbers do not estimate accuracy on a real machine.

## Evaluation design

1. Sort observations by timestamp and use the first contiguous brewing segment per process. Measure elapsed time from its first sample. The label is the span between first and last brewing samples. A recording that stops during brewing can underestimate duration.
2. Keep brews still active beyond five seconds. Exclude windows with gaps greater than five seconds or less than two complete sensor readings in the prefix. All prefix readings must be finite. The JSON report counts exclusions. Future timestamps establish label eligibility only.
3. Use observations from 0 to 5 seconds inclusive to compute mean pressure, pressure change, mean temperature, temperature change and mean flow. The feature list excludes IDs, clock dates, final volume and the completed duration. No interpolation across the cutoff occurs.
4. Reserve the latest fifth of distinct UTC brew start dates, rounded up. On earlier dates, begin with half the development dates for training, then advance one date at a time. Each fit uses only outcomes known before that validation date. Exclude validation windows whose outcomes overlap the reserved block.
5. Fit each candidate independently per fold, including any scaling. Select the smallest pooled mean absolute error (MAE) across validation brews. Refit on all completed development examples and report future MAE and root mean squared error (RMSE). Both metrics use seconds. RMSE gives larger errors more weight. A baseline can win.

## Local authorized data

```sh
uv run --locked --extra analytics python -m baristai.experiment --parquet private/telemetry.parquet
```

Supply a local file with positive integer `process_id`, timezone-aware `timestamp`, integer `segment_id` (1–5, brewing is 1), and numeric `pressure`, `temp` and `flowRate`. Duplicate process/timestamp keys are invalid. At least five eligible dates and ten completed brews in the earliest training fold are required. These minimums allow the benchmark to run. They do not establish statistical power.

The command prints aggregate JSON and writes no artifacts. Keep restricted inputs and output private. Before considering live forecasts, validate sensor calibration, distinguish machine identities, check phase completeness and evaluate on independent future sessions. Repeated tuning on the same future block requires a fresh holdout.
