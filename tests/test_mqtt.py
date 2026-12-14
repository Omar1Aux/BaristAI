import os
from itertools import pairwise
from unittest.mock import Mock, patch

import pytest
import requests

from baristai.mqtt import DeliveryError, Rejected, broker, decode, http_sink
from baristai.send import readings


@pytest.fixture(autouse=True)
def config(monkeypatch):
    for key in os.environ.copy():
        if key.startswith("MQTT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("BARISTAI_URL", "http://127.0.0.1:5000")
    monkeypatch.setenv("BARISTAI_TOKEN", "x" * 24)


def test_demo_sequences():
    total = 0
    for process in range(101, 108):
        events = list(readings("demo", str(process), process, 0))
        total += len(events)
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        assert [e["final"] for e in events] == [False] * (len(events) - 1) + [True]
        assert all(a["time"] < b["time"] for a, b in pairwise(events))
    assert total == 313


@pytest.mark.parametrize("speed", [-1, float("nan"), float("inf")])
def test_invalid_pacing(speed):
    with pytest.raises(ValueError):
        list(readings("demo", "shot", 101, speed))


@pytest.mark.parametrize("payload", [b"{}", b"null", b"{", b'{"a":NaN}', b"0" * 4097, b"\xff"])
def test_invalid_messages(payload):
    with patch.object(requests.Session, "post") as post, http_sink() as send:
        with pytest.raises(Rejected):
            send(decode(payload))
        post.assert_not_called()


def test_retry_preserves_sequence_and_removes_routing_fields():
    event = next(readings("demo", "shot-1", 101, 0))
    with patch.object(requests.Session, "post") as post, patch("baristai.mqtt.time.sleep"):
        post.side_effect = [requests.Timeout, Mock(status_code=503), Mock(status_code=200)]
        with http_sink() as send:
            send(event)
        assert post.call_count == 3
        assert post.call_args_list.count(post.call_args) == 3
        assert post.call_args.args == ("http://127.0.0.1:5000/api/live/demo/shot-1/readings",)
        assert post.call_args.kwargs["allow_redirects"] is False
        sent = post.call_args.kwargs["json"]
        assert "machine" not in sent and "session" not in sent
        assert sent["seq"] == event["seq"] == 1


@pytest.mark.parametrize(
    "status,error,calls", [(409, Rejected, 1), (403, DeliveryError, 1), (500, DeliveryError, 3)]
)
def test_failed_delivery(status, error, calls):
    with patch.object(requests.Session, "post") as post, patch("baristai.mqtt.time.sleep"):
        post.return_value.status_code = status
        with http_sink() as send, pytest.raises(error):
            send(next(readings("demo", "shot", 101, 0)))
        assert post.call_count == calls


def test_invalid_path_and_origin(monkeypatch):
    with pytest.raises(Rejected):
        list(readings("demo", "../other", 101, 0))
    monkeypatch.setenv("BARISTAI_URL", "http://remote.example")
    with pytest.raises(ValueError, match="HTTPS"), http_sink():
        pass


def test_remote_broker_requires_auth_and_tls(monkeypatch):
    monkeypatch.setenv("MQTT_BROKER", "broker.example")
    with pytest.raises(ValueError, match="MQTT_USERNAME"):
        broker(subscriber=True)
    monkeypatch.setenv("MQTT_USERNAME", "test")
    monkeypatch.setenv("MQTT_PASSWORD", "test")
    with patch("baristai.mqtt.mqtt.Client") as constructor:
        client, _, port, _ = broker(subscriber=True)
        assert port == 8883
        assert constructor.call_args.kwargs["manual_ack"] is True
        assert constructor.call_args.kwargs["clean_session"] is False
        client.tls_set.assert_called_once_with(ca_certs=None)
        client.username_pw_set.assert_called_once_with("test", "test")
