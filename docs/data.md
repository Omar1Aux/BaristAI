# Telemetry and extraction rules

The public [demo CSV](../demo_shots.csv) contains seven synthetic scenarios. Use
it to check application behavior. It cannot establish how real coffee tastes or
how an instrument behaves outside its calibration range.

## Reproduce the input checks

From a checkout with the dependencies installed, run the following command.

```sh
python -m baristai.catalog
```

The output includes the input file's SHA-256 digest, process and reading counts,
missing values by channel, largest gap in seconds, number of brew windows, and
how many windows could not be scored. The demo has 313 readings, six brews and
one non-brewing process. Rebuild the CSV with `python -m baristai.demo` from the repository root. The generator uses seed 42 and hand-specified scenarios. This command replaces the demo CSV. The profiler prints aggregate results to the terminal.
It leaves the source file untouched.

For an authorized local recording, install the `analytics` extra and supply an
explicit path. Keep the source, identifiers, private checksums and derived
outputs outside version control. The local `private/` directory is ignored.

```sh
python -m baristai.catalog private/recording.parquet
```

`BARISTAI_SOURCE` selects a CSV or Parquet file for the application. Anyone with
access to its replay endpoints can read the selected measurements. Use private
recordings only on a trusted local machine with no network sharing. Leave this
variable unset for demos. A missing or malformed file stops loading. The
application never substitutes another dataset on error.

For maintainers with permission to use the original university recording,
`BARISTAI_PRIVATE_DATA` enables an optional regression test against that
specific file. This variable does not change the application's source.

## Input contract

| Field | Type | Meaning |
|---|---|---|
| `process_id` | Positive integer | One recording in a file. Live streams identify recordings by machine and session instead. |
| `segment_id` | Integer 1–5 | 1 brewing, 2 flushing, 3 steam, 4 heating, 5 idle. |
| `time` | Nonnegative number | Seconds from process start for CSV and live readings. |
| `timestamp` | Timezone-aware datetime | Parquet replaces `time` with this column. The loader converts to UTC and subtracts the first timestamp for each process. |
| `temp` | Number or null | Temperature, interpreted as °C in the demo. |
| `pressure` | Number or null | Pressure, interpreted as bar in the demo. |
| `flowRate` | Optional number or null | Flow reading in source units. |
| `totalVolume` | Optional number or null | Volume counter in source units. |

Timestamps must strictly increase within a process in input order. The loader
rejects duplicates and reversals. It preserves missing sensor values as null,
including empty CSV fields and missing Parquet numbers. Non-finite JSON numbers
and magnitudes above 10¹² fail validation. This is a technical input limit.
Physically plausible ranges depend on the machine. Only the six telemetry
fields used at runtime pass through normalization.

## How to read an assessment

The [analyzer](../baristai/engine.py) processes each measurement in order. A
brew starts at the first contiguous segment 1 reading with a clock of zero.
Its duration is the difference between the last and first brewing timestamps.
Leaving segment 1 or receiving the final input closes the window. A later
brew starts a fresh window. Until then, post-brew readings retain the last
assessment. The current phase and the assessment refer to different things.

| State | Interpretation |
|---|---|
| `waiting` | No brew has started. |
| `brewing` | The brew clock is running. There is no final score yet. |
| `complete` | A brew window has closed. Its result remains visible until another begins. |
| `non_brew` | Input ended without a brewing window. There is no extraction assessment. |

The final flag marks the end of the entire session. A complete window can
precede that flag. Replay uses measured timestamps even when playback is
accelerated. The server caps the delay between replayed points at five seconds.

The demo profile uses arithmetic sample means over the entire brewing window,
including ramp-up. Each sample has equal weight regardless of the interval
between points. If any brewing temperature or pressure is missing, a gap exceeds
five seconds, or fewer than two points are present, the result is
**Insufficient data** and the score is null. A missing flow or volume reading
does not affect the score.

| Measurement | Inclusive target | Deduction outside range |
|---|---:|---:|
| Mean temperature | 90–96 °C | 25 points |
| Mean pressure | 8.5–10.5 bar | 30 points |
| Brew duration | 25–30 s | 20 points |

Scoring starts at 100. Exactly 100 is **On target**, 50–99 is **Review**, and
below 50 is **Off target**. Calculations precede display rounding. These points
measure adherence to the example profile. They carry no probability or sensory
meaning. For example, demo 106 averages within temperature and pressure limits,
but takes 40 seconds. Its 80 points indicate a duration deviation.

## Calibration and ownership

Before interpreting a different source, verify the phase mapping, channel
units, sensor location, scaling, clipping, sampling frequency and target recipe
with the equipment or data owner. A high pressure observation alone cannot
establish a faulty sensor. The pipeline does not silently drop observations
above a pressure threshold or infer brewing from flow alone. Use the
[regression fixtures](../tests/test_engine.py) to review rule changes.

The university recording is excluded from the current source tree. Historical
Git revisions can still contain previously tracked data. Do not redistribute
those revisions or private results without confirming rights with the owners.
