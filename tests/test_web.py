"""Regression cases for process boundaries, SQLite and both SSE transports."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from baristai.catalog import load_catalog
from baristai.web import create_app

AUTH = {"Authorization": "Bearer " + "x" * 32}
BASE = "/api/live/demo/first"
START = {"seq": 1, "time": 0, "temp": 92.4, "pressure": 9, "segment_id": 1}


@pytest.fixture
def config(tmp_path):
    return {
        "DATABASE": str(tmp_path / "events.db"),
        "TOKEN": "x" * 32,
        "SOURCE": None,
        "TESTING": True,
    }


@pytest.fixture
def client(config):
    return create_app(config).test_client()


def post(client, row, base=BASE):
    return client.post(base + "/readings", json=row, headers=AUTH)


def events(response):
    assert response.status_code == 200 and response.mimetype == "text/event-stream"
    result = []
    for line in response.response:
        for part in line.splitlines():
            if part.startswith(b"data: ") and part != b"data: {}":
                result.append(json.loads(part[6:]))
    response.close()
    return result


def test_read_only_default(config):
    app = create_app({**config, "TOKEN": ""})
    c = app.test_client()
    assert c.get("/healthz").json == {"status": "ok", "capture": False, "source": "demo"}
    assert post(c, START).status_code == 403
    assert c.get("/api/live/sessions").status_code == 403
    assert not os.path.exists(config["DATABASE"])
    assert c.get("/api/process/999/summary").status_code == 404
    assert c.get("/api/process/101/stream?speed=0").status_code == 400
    assert c.get("/api/process/101/stream?after=-1").status_code == 400
    assert c.get("/api/process/101/stream?after=43").status_code == 204
    assert c.get("/api/process_ids").json["process_ids"] == list(range(101, 108))


@pytest.mark.parametrize(
    "change",
    [
        {"seq": 0},
        {"seq": True},
        {"seq": 5000},
        {"time": -1},
        {"time": "a"},
        {"segment_id": 7},
        {"temp": "cold"},
        {"pressure": float("inf")},
        {"final": "yes"},
        {"credential": "no"},
    ],
)
def test_bad_input(client, change):
    assert post(client, {**START, **change}).status_code == 400
    assert client.get(BASE).json["count"] == 0


def test_auth_and_limits(client, config):
    assert client.post(BASE + "/readings", json=START).status_code == 401
    assert post(client, START, "/api/live/abc.b/xyz").status_code == 400
    assert (
        client.post(
            BASE + "/readings", headers=AUTH, data="{}", content_type="text/plain"
        ).status_code
        == 415
    )
    assert (
        client.post(BASE + "/readings", headers=AUTH, json={"field": "a" * 9000}).status_code == 413
    )
    assert post(client, {}).status_code == 400
    assert client.get(BASE + "/stream?after=1").status_code == 400
    with pytest.raises(ValueError):
        create_app({**config, "TOKEN": "weak"})


def test_order_idempotency_and_restart(client, config):
    assert post(client, START).status_code == 201
    assert post(client, START).status_code == 200
    assert post(client, {**START, "temp": 95}).status_code == 409
    assert post(client, {**START, "seq": 3}).status_code == 409
    assert post(client, {**START, "seq": 2}).status_code == 400
    restarted = create_app(config).test_client()
    assert post(restarted, {**START, "seq": 2, "time": 1}).status_code == 201
    end = {**START, "seq": 3, "time": 2, "final": True}
    assert post(client, end).json["latest"]["result"]["duration"] == 2
    assert post(client, end).status_code == 200
    assert post(client, {**end, "seq": 4, "time": 3}).status_code == 409
    assert restarted.get(BASE).json["final"]
    assert client.get(BASE + "/stream?after=3").status_code == 204
    assert client.get("/api/live/sessions").json["sessions"][0]["count"] == 3


def test_concurrent_duplicate_writers(config):
    app = create_app(config)

    def write(_):
        return post(app.test_client(), START).status_code

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(write, range(8))) == [200] * 7 + [201]


def test_slot_release(config):
    c = create_app({**config, "STREAM_LIMIT": 1}).test_client()
    incoming = c.get(BASE + "/stream", buffered=False)
    assert c.get(BASE + "/stream").status_code == 503
    incoming.close()
    assert c.head(BASE + "/stream").status_code == 200
    assert c.get(BASE + "/stream", buffered=False).status_code == 200


def test_all_demo_paths_agree(client, monkeypatch):
    monkeypatch.setattr("baristai.web.time.sleep", lambda _: None)
    scores = {101: 100, 102: 50, 103: 50, 104: 75, 105: 80, 106: 80, 107: None}
    count = 0
    for pid, rows in load_catalog().items():
        url = f"/api/process/{pid}"
        key = f"/api/live/demo/shot-{pid}"
        expected = client.get(url + "/timeseries").json
        assert events(client.get(url + "/stream")) == expected
        assert events(client.get(url + "/stream?after=2")) == expected[2:]
        assert client.get(key).json["count"] == 0
        assert client.get(url + "/summary").json["latest"] == expected[-1]
        assert (expected[-1]["result"] or {}).get("score") == scores[pid]
        for seq, row in enumerate(rows, 1):
            sent = post(client, {**row, "seq": seq, "final": seq == len(rows)}, key)
            assert sent.status_code == 201
            assert sent.json["latest"] == expected[seq - 1]
            count += 1
        assert events(client.get(key + "/stream")) == expected
        assert events(client.get(key + "/stream", headers={"Last-Event-ID": "5"})) == expected[5:]
    assert count == 313
    assert client.get(BASE).json["count"] == 0


@pytest.mark.skipif(
    not os.getenv("BARISTAI_PRIVATE_DATA"), reason="requires authorized local input"
)
def test_private_replay(config, monkeypatch):
    monkeypatch.setattr("baristai.web.time.sleep", lambda _: None)
    c = create_app({**config, "SOURCE": os.environ["BARISTAI_PRIVATE_DATA"]}).test_client()
    for pid in c.get("/api/process_ids").json["process_ids"]:
        url = f"/api/process/{pid}"
        summary = c.get(url + "/summary").json
        frames = events(c.get(url + "/stream"))
        assert frames == c.get(url + "/timeseries").json
        assert frames[-1] == summary["latest"]
        if not any(frame["phase"] == "Brewing" for frame in frames):
            assert all(frame["result"] is None for frame in frames)
