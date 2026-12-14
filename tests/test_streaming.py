"""Opt in with BARISTAI_SOAK=1 and BARISTAI_TEST_MQTT_PORT for a loopback broker."""

import json
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import requests
from waitress import create_server

from baristai.mqtt import bridge, publish
from baristai.send import readings
from baristai.web import create_app


@pytest.fixture
def capture_server(monkeypatch, tmp_path):
    """Run the actual bridge against a disposable Waitress and SQLite instance."""
    for key in list(os.environ):
        if key.startswith("MQTT_"):
            monkeypatch.delenv(key)
    suffix = secrets.token_hex(6)
    monkeypatch.setenv("MQTT_PORT", os.environ["BARISTAI_TEST_MQTT_PORT"])
    monkeypatch.setenv("MQTT_TOPIC", f"baristai/test/{suffix}")
    monkeypatch.setenv("MQTT_CLIENT_ID", f"test-{suffix}")
    monkeypatch.setenv("BARISTAI_TOKEN", secrets.token_urlsafe(32))
    app = create_app({"DATABASE": str(tmp_path / "events.sqlite3"), "SOURCE": None})
    sockets = {}
    server = create_server(
        app, host="127.0.0.1", port=0, threads=12, max_request_body_size=8192, map=sockets
    )
    origin = f"http://127.0.0.1:{server.effective_port}"
    monkeypatch.setenv("BARISTAI_URL", origin)
    stop, ready = Event(), Event()

    def serve():
        # Stop on the server thread itself to avoid closing a socket during select().
        try:
            while not stop.is_set():
                server.asyncore.loop(timeout=0.1, map=sockets, count=1)
        finally:
            server.asyncore.close_all(sockets)
            server.task_dispatcher.shutdown()

    with ThreadPoolExecutor(2) as pool:
        serving = pool.submit(serve)
        worker = pool.submit(bridge, stop, ready)
        try:
            assert ready.wait(8), "broker did not confirm subscription"
            yield origin
        finally:
            stop.set()
            serving.result(timeout=10)
            worker.result(timeout=10)


def _read(http, url, connected, frames, *, interrupt=False):
    headers = {"Last-Event-ID": str(frames[-1]["seq"])} if frames else {}
    with http.get(url, headers=headers, stream=True, timeout=8) as response:
        assert response.status_code == 200
        assert response.headers["Content-Type"].startswith("text/event-stream")
        connected.set()
        event_id = None
        for line in response.iter_lines():
            if line == b"event: end":
                assert frames[-1]["final"] and not interrupt
                return
            if line.startswith(b"id: "):
                event_id = int(line[4:])
            if line.startswith(b"data: "):
                frame = json.loads(line[6:])
                assert frame["seq"] == event_id == len(frames) + 1
                frames.append(frame)
                if interrupt and event_id == 15:
                    return
    pytest.fail("SSE stream closed before completion")


def _watch(origin, process, connected):
    session = f"{origin}/api/live/demo/{process}"
    frames = []
    with requests.Session() as http:
        http.trust_env = False
        _read(http, f"{session}/stream", connected, frames, interrupt=process == 101)
        if process == 101:
            time.sleep(2.5)
            status = http.get(session, timeout=5).json()
            assert status["count"] > len(frames) == 15 and not status["final"]
            _read(http, f"{session}/stream", connected, frames)
        assert frames == http.get(f"{origin}/api/process/{process}/timeseries", timeout=5).json()
    return len(frames)


@pytest.mark.skipif(
    os.getenv("BARISTAI_SOAK") != "1" or not os.getenv("BARISTAI_TEST_MQTT_PORT"),
    reason="requires opt-in and a dedicated test broker",
)
def test_seven_concurrent_live_streams_with_resume(capture_server):
    connected = {process: Event() for process in range(101, 108)}
    with ThreadPoolExecutor(2 * len(connected)) as pool:
        viewers = [
            pool.submit(_watch, capture_server, process, event)
            for process, event in connected.items()
        ]
        assert all(event.wait(5) for event in connected.values())
        # The synthetic catalog samples once per second. Double speed yields 2 Hz.
        publishers = [
            pool.submit(publish, readings("demo", str(process), process, speed=2))
            for process in connected
        ]
        for job in publishers:
            job.result(timeout=45)
        assert sum(viewer.result(timeout=10) for viewer in viewers) == 313
