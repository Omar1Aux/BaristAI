"""Opt-in loopback MQTT integration. See docs/mqtt.md for the broker setup."""

import json
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from werkzeug.serving import make_server

from baristai.mqtt import bridge, publish
from baristai.send import readings


@pytest.mark.skipif(not os.getenv("BARISTAI_TEST_MQTT_PORT"), reason="no test broker configured")
def test_mqtt_to_sqlite(monkeypatch, tmp_path):
    from baristai.web import create_app

    token = secrets.token_urlsafe(32)
    suffix = secrets.token_hex(6)
    for key in os.environ.copy():
        if key.startswith("MQTT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("MQTT_BROKER", "127.0.0.1")
    monkeypatch.setenv("MQTT_PORT", os.environ["BARISTAI_TEST_MQTT_PORT"])
    monkeypatch.setenv("MQTT_TOPIC", f"baristai/test/{suffix}")
    monkeypatch.setenv("MQTT_CLIENT_ID", f"test-{suffix}")
    monkeypatch.setenv("BARISTAI_TOKEN", token)
    monkeypatch.delenv("BARISTAI_SOURCE", raising=False)
    app = create_app({"TOKEN": token, "DATABASE": str(tmp_path / "test.sqlite3")})
    client = app.test_client()
    stop, ready = Event(), Event()
    with make_server("127.0.0.1", 0, app) as server, ThreadPoolExecutor(2) as pool:
        monkeypatch.setenv("BARISTAI_URL", f"http://127.0.0.1:{server.server_port}")
        pool.submit(server.serve_forever)
        worker = pool.submit(bridge, stop, ready)
        try:
            assert ready.wait(8), "broker did not confirm subscription"
            for process in range(101, 108):
                events = list(readings("demo", str(process), process, 0))
                # QoS 1 allows duplicate delivery. Replay one reading deliberately.
                publish([events[0], *events])
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    response = client.get(f"/api/live/demo/{process}")
                    if response.status_code == 200 and response.json["final"]:
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail(f"session {process} never finalized")
                assert response.json["count"] == len(events)
                assert response.json["latest"]["seq"] == len(events)
                stream = client.get(f"/api/live/demo/{process}/stream").get_data(as_text=True)
                frames = [
                    json.loads(line[6:])
                    for line in stream.splitlines()
                    if line.startswith("data: ") and line != "data: {}"
                ]
                assert frames == client.get(f"/api/process/{process}/timeseries").json
        finally:
            stop.set()
            server.shutdown()
            worker.result(timeout=5)
