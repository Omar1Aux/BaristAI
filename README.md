# BaristAI · Espresso telemetry

[![Verify](https://github.com/Omar1Aux/BaristAI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Omar1Aux/BaristAI/actions/workflows/ci.yml)

An espresso machine can heat, flush and sit idle during a single recording. BaristAI reads phase IDs supplied by the device or fixture so a 42-second recording can contain a **26-second extraction**. Follow a replay, inspect individual readings or connect an MQTT publisher to the same analysis engine.

![BaristAI displaying the balanced synthetic shot, its brewing interval and sensor traces](docs/dashboard.png)

**Deutsch** · BaristAI trennt die eigentliche Brühzeit vom gesamten Maschinenzyklus. Das Dashboard zeigt Druck und Temperatur im Zeitverlauf und bewertet die Messwerte anhand transparenter Zielbereiche. Die Demo nutzt synthetische Daten.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use a **shallow checkout** of the current revision. Earlier Git history contains legacy university data. The demo needs no database setup, broker, cloud services or API keys.

```sh
git clone --depth 1 https://github.com/Omar1Aux/BaristAI.git
cd BaristAI
uv run --locked --no-dev --python 3.12 python app.py
```

Open [127.0.0.1:5000](http://127.0.0.1:5000/). The server binds to loopback. The frontend loads its SVG charts and assets locally. For Docker, use `docker compose up --build` and stop with `docker compose down`. The container runs a read-only replay demo.

### A one-minute tour

1. **101 · Balanced shot** starts with the completed report. Choose 4× and press Replay. Watch the brew clock start at zero six seconds into the recording.
2. **103 · High pressure** exceeds both the mean pressure and duration limits. Drag the slider or use its arrow keys to inspect the ramp. Selecting a recording shows the completed report. During replay, scoring waits for the brew to finish.
3. **107 · Warm-up cycle** has no brewing interval, so it receives no extraction score. Compare the [mobile view](docs/mobile.png) or open the reading log for individual observations.

## How it works

```mermaid
flowchart LR
    A[Synthetic CSV or local Parquet] --> B[Validated replay]
    C[MQTT device or simulator] --> D[QoS 1 bridge]
    D --> E[Authenticated HTTP ingestion]
    B --> F[Per-session brew analyzer]
    E --> F
    F -->|Live| G[(SQLite event log)]
    F -->|Replay| H[Historical frames]
    G --> I[Flask API and SSE]
    H --> I
    I --> J[Browser dashboard]
```

- **Data engineering** · Schema checks, UTC conversion for Parquet timestamps, explicit missing values and contiguous brew windows. [Input contract and scoring](docs/data.md)
- **IoT** · Session-scoped ordering, duplicate protection and replay from a stored event ID. [HTTP and MQTT walkthrough](docs/mqtt.md)
- **Backend** · Flask, Waitress and SQLite. Capture stays disabled until a write token is configured. [API, limits and recovery](docs/operations.md)
- **Dashboard** · Browser-native SVG, local assets, keyboard inspection and responsive layouts. The displayed score measures adherence to engineering targets. It carries no taste or probability claim.

## Offline ML experiment

Given only the first five seconds of a brew, estimate its total duration. The benchmark compares a median, a fixed midpoint, ridge regression and a random forest using expanding validation windows and a later holdout. The [experiment report](docs/experiment.md) explains the synthetic generator and the limits of these results. This benchmark uses 80 separately generated brews. It does not train on the seven dashboard scenarios. The dashboard runs rules and never loads a predictive model.

```sh
uv run --locked python -m baristai.catalog
uv run --locked --extra analytics python -m baristai.experiment --synthetic
```

## What the tests establish

The [streaming test](tests/test_streaming.py) sends synthetic events through an
MQTT broker, the bridge, HTTP ingestion, SQLite and seven simultaneous SSE
clients. One viewer disconnects and resumes by event ID. The test compares
all 313 frames with replay. Physical hardware and sensor calibration remain
unverified. Anyone who can reach the local service can read its sessions.
Keep private inputs on a trusted machine and avoid sharing the port.

## Verification

```sh
uv sync --locked --all-extras --group browser
uv run --no-sync ruff check app.py baristai tests
uv run --no-sync ruff format --check app.py baristai tests
uv run --no-sync pytest -q --cov=baristai
```

Browser, private-data and real-broker checks are opt-in. The [verification guide](docs/operations.md#verification) lists their prerequisites. [GitHub Actions](.github/workflows/ci.yml) checks Python on Windows and Linux, a Chrome walkthrough, live message recovery and the container. It does not publish an image or deploy an application.

## Origins and data rights

BaristAI began as a university Data Analytics & AI team project. The 2.0 revision preserves the project history and the original team's work on process monitoring, sensor analysis, demo scenarios and feedback. Git authorship alone does not identify every university contributor. See [credits and migration notes](docs/migration.md).

The [demo generator](baristai/demo.py) produces all seven public fixtures from scenario definitions and seeded noise. The current tree excludes university recordings, database snapshots and trained artifacts. Earlier commits and other branches still contain legacy data. A shallow checkout limits what you download and does not remove that history from GitHub. No license for third-party or university materials is implied. Do not share earlier snapshots, derived measurements or private data without the owners' permission.
