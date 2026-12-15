# API and local operations

## Runtime

Python 3.11 and 3.12 are the test targets. Use the repository root as the working directory. The standard launcher uses Waitress on 127.0.0.1 with 12 threads and eight simultaneous SSE slots. Excess streams return 503 to reserve capacity for ingestion and status. Waitress serves a small local demo. Benchmark workload, authentication and proxy behavior independently before considering network access.

| Setting | Default | Scope |
|---|---|---|
| PORT | 5000 | Local app.py listener |
| BARISTAI_SOURCE | Unset | Explicit CSV or Parquet path. Parquet requires the analytics extra. |
| BARISTAI_TOKEN | Unset | Enables local session storage and ingestion. See [secure setup](mqtt.md). |
| BARISTAI_DB | instance/events.sqlite3 | SQLite file created only in capture mode |

The application reads process environment variables directly. It does not auto-load .env files. Use the [MQTT guide](mqtt.md) for bridge variables. Keep localhost and 127.0.0.1 as the hostnames. CORS is disabled. Browser reads do not require a token, including when a private source is selected. Keep the host trusted and do not forward its port.

## Python image policy

Both Docker stages inherit from one Python 3.12 slim base. Dependabot may
propose patch updates. Changes to the Python minor or major version require
a deliberate update to the tested runtime, the lockfile and CI. The Python
package metadata permits 3.11 through 3.14. CI verifies 3.11 on Windows and
3.12 on Linux. Avoid claiming support from the version bounds alone.
Use `docker compose build --pull` to refresh the moving base image.

## HTTP interface

All endpoints except the root and static assets return JSON or server-sent events. Paths below omit the local origin. Example replay request and response inspection on Windows or Linux with curl. In Windows PowerShell, use `curl.exe` to avoid its legacy alias.

```sh
curl -N "http://127.0.0.1:5000/api/process/101/stream?speed=8&after=30"
```

| Method | Path | Purpose |
|---|---|---|
| GET | /healthz | Service, capture and data source status. Checks SQLite readability when enabled. |
| GET | /api/process_ids | Available IDs, scenario names, capture and source flags |
| GET | /api/process/{id}/summary | Sample count, elapsed span, ordered phase intervals and last frame |
| GET | /api/process/{id}/timeseries | Ordered frame array, including per-sample analysis |
| GET | /api/process/{id}/stream | Read-only SSE replay. Speeds 0.5, 1, 2, 4, 8 and 16. Default 1. |
| POST | /api/live/{machine}/{session}/readings | Bearer-protected JSON. See [schema](mqtt.md#device-contract). |
| GET | /api/live/sessions | Up to 50 most recently updated sessions |
| GET | /api/live/{machine}/{session} | count, latest and final. Empty sessions return zero readings. |
| GET | /api/live/{machine}/{session}/stream | Ordered SQLite backlog followed by new events |

Replay and live frames share seq, final, time, segment_id, phase, temp, pressure, flowRate, totalVolume, brew_seconds, state and result. A result contains full-window averages and duration rounded for display, an optional score, label and feedback. Scored windows also return checks computed before display rounding. See the [rules](data.md#how-to-read-an-assessment).

**Resume.** Each data event has a 1-based id equal to seq. Last-Event-ID takes precedence over the after query parameter. A completed cursor returns 204. Other streams end with a named end event after the final frame. The dashboard closes its EventSource on the final frame. Live sessions poll every 250 ms, in batches of up to 200 rows, and send comment heartbeats during idle periods. The graph retains the selected session and the table shows its last 100 readings.

**Errors.** 400 invalid input or position, 401 missing or incorrect write token, 403 capture disabled, 404 unknown process, 409 conflicts, 413 oversized body, 415 wrong content type, 503 capacity or storage errors. Use a unique machine/session pair and strictly increasing time. Identical retries return 200. Conflicting retries never overwrite data. Caller-supplied results and unknown fields are rejected. Only the API accepts a write token. Avoid placing secrets in URLs.

## Persistence and recovery

SQLite WAL transactions serialize writes. The event log stores normalized readings and analyzed frames. Restarting reconstructs the in-progress analyzer from the ordered log. Each session is bounded at 5,000 events. The number of sessions and total disk use are not automatically limited. Monitor storage, stop the server before making offline copies and keep SQLite files and sidecars together. Apply the data owner's retention rules. Verify backups separately before retiring a database. There is no remote deletion API.

The replay container includes only the core environment, application and generated CSV. It binds through Docker Compose on loopback and runs as an unprivileged user. Do not inject a capture token into this read-only configuration. Stop with `docker compose down`. For rollback, retain a verified demo image locally and run it against synthetic data. Keep a versioned database backup before schema changes. The workflow never publishes images or credentials.

## Verification

Run the README verification commands first. Optional checks read flags from the current shell. Use a separate terminal for each profile or clear the flags afterwards.

| Flag | Check |
|---|---|
| BARISTAI_BROWSER=1 | Runs tests/test_browser.py in installed Google Chrome. Set BARISTAI_BROWSER_CHANNEL to msedge for Edge. |
| BARISTAI_SCREENSHOTS=1 | With browser checks, refresh docs/dashboard.png and docs/mobile.png using only generated data. |
| BARISTAI_TEST_MQTT_PORT=1883 | Requires an isolated loopback broker allowing anonymous QoS 1 traffic on this port. Uses a random topic and temporary database. |
| BARISTAI_SOAK=1 | With the broker flag, exercise seven simultaneous 2 Hz publishers and seven SSE viewers. One viewer disconnects at sequence 15 and resumes from that ID after 2.5 seconds. |
| BARISTAI_PRIVATE_DATA | Path to an authorized original recording for optional private regression tests only. Never set in public CI. |

Example for locally installed Chrome on PowerShell:

```powershell
$env:BARISTAI_BROWSER = "1"
uv run --no-sync pytest -q tests/test_browser.py
```

Reproduce the live checks with a dedicated test broker:

```powershell
$env:BARISTAI_TEST_MQTT_PORT = "1883"
$env:BARISTAI_SOAK = "1"
uv run --no-sync pytest -q tests/test_broker.py tests/test_streaming.py
```

A green loopback test covers software integration. Physical sensor calibration, device firmware, remote TLS provisioning, broker crash recovery and public deployment require their own environments.
