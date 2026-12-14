"""MQTT 3.1.1 adapter and authenticated HTTP sink for ordered readings."""

import json
import logging
import os
import re
import time
from contextlib import contextmanager
from functools import partial
from queue import Empty, Full, Queue
from threading import Event
from urllib.parse import urlsplit

import paho.mqtt.client as mqtt
import requests

LOG = logging.getLogger(__name__)
LOCAL = {"localhost", "127.0.0.1", "::1"}
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,48}")


class Rejected(ValueError):
    """Malformed or conflicting event. The producer must reconcile the stream."""


class DeliveryError(RuntimeError):
    """An event could not be delivered and must not be acknowledged."""


def decode(payload: bytes) -> dict:
    if len(payload) > 4096:
        raise Rejected("oversized message")
    try:
        data = json.loads(payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise Rejected("expected an object")
        # Reject malformed binary64 values before requests attempts serialization.
        json.dumps(data, allow_nan=False)
    except (ValueError, RecursionError):
        raise Rejected("invalid JSON") from None
    return data


def validate_identity(machine: str, session: str) -> None:
    if not all(isinstance(s, str) and IDENTIFIER.fullmatch(s) for s in (machine, session)):
        raise Rejected("invalid machine or session identifier")


def _send(http: requests.Session, base: str, data: dict) -> None:
    """Validate the destination and preserve the original sequence across retries."""
    event = data.copy()
    machine, session = event.pop("machine", None), event.pop("session", None)
    validate_identity(machine, session)
    for attempt in range(3):
        try:
            response = http.post(
                f"{base}/api/live/{machine}/{session}/readings",
                json=event,
                timeout=(2, 4),
                allow_redirects=False,
            )
        except requests.RequestException:
            pass
        else:
            status = response.status_code
            if status in {200, 201}:
                return
            if status in {400, 409, 413, 422}:
                raise Rejected(f"backend rejected reading (HTTP {status})")
            if status < 500 and status not in {408, 429}:
                raise DeliveryError(f"backend unavailable (HTTP {status})")
        if attempt < 2:
            LOG.warning("Retrying reading after transport or server failure")
            time.sleep(0.25 * 2**attempt)
    raise DeliveryError("backend unavailable after three attempts")


@contextmanager
def http_sink():
    base = os.getenv("BARISTAI_URL", "http://127.0.0.1:5000").rstrip("/")
    url = urlsplit(base)
    if not url.hostname or url.username is not None or url.path or url.query or url.fragment:
        raise ValueError("BARISTAI_URL must be an origin without credentials or path")
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in LOCAL):
        raise ValueError("remote BARISTAI_URL requires HTTPS")
    token = os.getenv("BARISTAI_TOKEN")
    if not token or not re.fullmatch(r"[!-~]{24,}", token):
        raise ValueError("set BARISTAI_TOKEN to the API write token (24+ characters)")
    with requests.Session() as http:
        http.trust_env = False
        http.headers["Authorization"] = f"Bearer {token}"
        yield partial(_send, http, base)


def broker(*, subscriber: bool):
    host = os.getenv("MQTT_BROKER", "127.0.0.1")
    ca = os.getenv("MQTT_CA_FILE") or None
    tls = host not in LOCAL or ca is not None
    port = int(os.getenv("MQTT_PORT", "8883" if tls else "1883"))
    topic = os.getenv("MQTT_TOPIC", "espresso/data")
    if not 1 <= port <= 65535 or not topic or any(c in topic for c in ("+", "#", "\x00")):
        raise ValueError("invalid MQTT_PORT or MQTT_TOPIC")
    user, password = os.getenv("MQTT_USERNAME"), os.getenv("MQTT_PASSWORD")
    if bool(user) != bool(password) or (host not in LOCAL and not user):
        raise ValueError("set both MQTT_USERNAME and MQTT_PASSWORD for broker authentication")
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=os.getenv("MQTT_CLIENT_ID", "baristai-bridge") if subscriber else "",
        clean_session=not subscriber,
        manual_ack=subscriber,
    )
    if tls:
        client.tls_set(ca_certs=ca)
    if user:
        client.username_pw_set(user, password)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client, host, port, topic


def publish(events) -> None:
    client, host, port, topic = broker(subscriber=False)
    connected = Event()

    def on_connect(client, userdata, flags, reason, properties):
        if not reason.is_failure:
            connected.set()

    client.on_connect = on_connect
    client.connect(host, port)
    client.loop_start()
    try:
        if not connected.wait(timeout=10):
            raise DeliveryError("broker connection timed out or refused")
        for event in events:
            info = client.publish(topic, json.dumps(event, allow_nan=False), qos=1)
            info.wait_for_publish(timeout=10)
            if not info.is_published():
                raise DeliveryError("broker did not acknowledge publish")
    finally:
        client.disconnect()
        client.loop_stop()


def bridge(stop: Event, ready: Event) -> None:
    """Drain readings in arrival order while Paho handles network I/O separately."""
    client, host, port, topic = broker(subscriber=True)
    inbox = Queue(maxsize=256)
    failed = Event()

    def on_connect(client, userdata, flags, reason, properties):
        if reason.is_failure or client.subscribe(topic, qos=1)[0] != mqtt.MQTT_ERR_SUCCESS:
            failed.set()

    def on_subscribe(client, userdata, mid, reasons, properties):
        if not reasons or reasons[0].value != 1:
            failed.set()
            return
        ready.set()
        LOG.info("Subscribed at QoS 1")

    def on_disconnect(client, userdata, flags, reason, properties):
        ready.clear()
        if reason.is_failure:
            LOG.warning("Disconnected from broker. Waiting for reconnect.")

    def on_message(client, userdata, message):
        try:
            inbox.put_nowait(message)
        except Full:
            failed.set()

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    with http_sink() as send:
        client.connect(host, port)
        client.loop_start()
        try:
            while not stop.is_set():
                if failed.is_set():
                    raise DeliveryError("broker refused subscription or bridge queue full")
                try:
                    message = inbox.get(timeout=0.25)
                except Empty:
                    continue
                try:
                    if message.retain or message.qos != 1:
                        raise Rejected("expected non-retained QoS 1 reading")
                    send(decode(message.payload))
                except Rejected as exc:
                    LOG.warning("Discarded event %s: %s", message.mid, exc)
                if client.ack(message.mid, message.qos) != mqtt.MQTT_ERR_SUCCESS:
                    raise DeliveryError("failed to acknowledge event")
        finally:
            client.disconnect()
            client.loop_stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        bridge(Event(), Event())
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"Bridge stopped: {exc}") from None


if __name__ == "__main__":
    main()
