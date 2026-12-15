# Capture live readings

The replay dashboard works without a broker. For a live demonstration, the same
synthetic shot can reach the API over HTTP or through an MQTT 3.1.1 broker.
The bridge handles ingestion only. Flask stores readings in SQLite and serves
them to the dashboard as ordered server-sent events.

## Local walkthrough

Run `uv sync --locked --extra iot` from the project root and activate the
environment in each terminal. Use `.\.venv\Scripts\Activate.ps1` on PowerShell
or `source .venv/bin/activate` in Bash.

1. Generate a temporary random token with a password manager. Use at least 24
   printable ASCII characters without spaces. Set `BARISTAI_TOKEN` to the same
   value in the server and bridge environments. A direct HTTP sender also needs
   this token. Keep it out of the MQTT payload, browser and shell history.

   For example, in each PowerShell terminal that needs the token, run

   ```powershell
   $secret = Read-Host "API write token" -AsSecureString
   $env:BARISTAI_TOKEN = [System.Net.NetworkCredential]::new("", $secret).Password
   ```

2. Start the server with `python app.py` and open
   [BaristAI](http://127.0.0.1:5000/). Keep the service on a trusted host.
   The token protects writes. Anyone who can reach the API can read sessions.
3. Check direct ingestion first with
   `python -m baristai.send --machine demo --session direct-1 --process 101 --speed 5`.
4. For MQTT, use a dedicated local broker listening only on `127.0.0.1:1883`.
   Start `python -m baristai.mqtt` in a separate terminal. Wait for
   `Subscribed at QoS 1`.
5. In another terminal run
   `python -m baristai.send --mqtt --machine demo --session broker-1 --process 101 --speed 5`.
   Inspect [session status](http://127.0.0.1:5000/api/live/demo/broker-1).
   Expect 43 events, a finalized session and the same result as `direct-1`.
   A publisher acknowledgement alone only confirms receipt by the broker.

Choose a new session ID for each shot. Reuse an ID only to replay the same
events during recovery. Use `--process 101` through `107` for the seven scenarios.
Speed defaults to real time. `--speed 0` sends without pacing. Stop the bridge
and server with Ctrl+C and close the terminals to clear temporary variables.

## Device contract

Publish non-retained UTF-8 JSON, at most 4,096 bytes per message, on
`espresso/data` with QoS 1. This is an example of a first sample.

```json
{
  "machine": "lab-1",
  "session": "shot-20261214-001",
  "seq": 1,
  "time": 0.0,
  "segment_id": 5,
  "temp": 91.3,
  "pressure": 1.9,
  "flowRate": 0,
  "totalVolume": 0,
  "final": false
}
```

- IDs accept 1–48 ASCII letters, digits, hyphens or underscores. Use one
  ordered producer per session. Sequence numbers start at 1, with no gaps.
  Increase elapsed seconds strictly from the process start. Set `final` on the
  last sample, which must arrive by sequence 5,000.
- Segment IDs map to brewing (1), flushing (2), steam (3), heating (4) and
  idle (5). Send temperature in °C and pressure in bar. Use JSON null for
  an unavailable reading. Flow and volume fields are optional.
- The bridge removes the two routing IDs and posts the remaining object to
  `/api/live/<machine>/<session>/readings`. HTTP 201 means a new reading,
  200 an identical duplicate and 409 a conflicting or out-of-order reading.

## Configuration and recovery

| Environment | Meaning |
|---|---|
| `BARISTAI_URL` | API origin, default `http://127.0.0.1:5000`. Remote origins require HTTPS. The HTTP client ignores environment proxies and rejects redirects. |
| `MQTT_BROKER`, `MQTT_PORT` | Host and port. Defaults are loopback and 1883. Remote brokers use TLS with default port 8883. |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Set together. Required for remote brokers. |
| `MQTT_CA_FILE` | Optional trusted CA bundle. Setting it enables TLS even on loopback. |
| `MQTT_TOPIC` | One literal topic. Wildcards are rejected. |
| `MQTT_CLIENT_ID` | Persistent bridge identity, default `baristai-bridge`. Use a unique, stable ID for each bridge. |

Use separate broker accounts with topic-specific publish and subscribe
permissions. Every authorized publisher on a shared topic can submit either
ID, so isolate untrusted devices on separate broker topics and bridges.
Configure broker persistence and message size limits for your deployment.

The network callback queues up to 256 readings. One consumer forwards them in
order. Timeouts and transient HTTP failures get up to three attempts.
Malformed messages and permanent input errors are logged without raw payloads,
acknowledged and discarded. A gap requires the producer to resend from the
missing sequence. If credentials fail, retries run out or the queue fills, the
bridge exits without acknowledging pending QoS 1 messages. Fix the issue,
restart with the same client ID and check the API count. Broker redelivery
depends on retained session state. Keep a producer-side copy for recovery.

## Loopback integration test

For the full development suite, restore the analytics and browser groups with
`uv sync --locked --all-extras --group browser`. The smaller IoT environment
supports the broker tests below.

With an isolated anonymous test broker on loopback, set
`$env:BARISTAI_TEST_MQTT_PORT = "1883"` in PowerShell, then run
`python -m pytest tests/test_broker.py -q`. This opt-in test uses a random topic
and client ID, a temporary database and an ephemeral HTTP server. It publishes
all 313 synthetic events plus seven duplicates, then compares every stored SSE
frame with its historical equivalent. It does not test physical hardware,
remote TLS certificates or broker recovery after a crash.
