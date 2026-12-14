"""Read-only process replay and opt-in local capture."""

import hmac
import json
import os
import re
import sqlite3
import time
from functools import lru_cache
from threading import BoundedSemaphore

from flask import Flask, Response, abort, request
from werkzeug.exceptions import HTTPException

from .catalog import load_catalog
from .engine import Analyzer, normalize_reading
from .store import MAX_ROWS, Conflict, Store

NAMES = {
    101: "Balanced shot",
    102: "Low pressure",
    103: "High pressure",
    104: "Low temperature",
    105: "Short shot",
    106: "Long shot",
    107: "Warm-up cycle",
}


def _event(frame):
    return f"id: {frame['seq']}\ndata: {json.dumps(frame, allow_nan=False)}\n\n"


def _cursor(limit):
    raw = request.headers.get("Last-Event-ID", request.args.get("after", "0"))
    if not re.fullmatch(r"[0-9]{1,9}", raw) or int(raw) > limit:
        abort(400, "Invalid stream position")
    return int(raw)


def create_app(config=None):
    app = Flask(__name__, static_folder="static")
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=8192,
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
        TOKEN=os.getenv("BARISTAI_TOKEN", ""),
        DATABASE=os.getenv("BARISTAI_DB", "instance/events.sqlite3"),
        SOURCE=os.getenv("BARISTAI_SOURCE") or None,
        STREAM_LIMIT=8,
        POLL_SECONDS=0.25,
    )
    app.config.update(config or {})
    token = app.config["TOKEN"]
    if token and (len(token) < 24 or not re.fullmatch(r"[!-~]+", token)):
        raise ValueError(
            "BARISTAI_TOKEN requires at least 24 printable ASCII characters without spaces"
        )
    db = Store(app.config["DATABASE"]) if token else None
    catalog = load_catalog(app.config["SOURCE"])
    demo = app.config["SOURCE"] is None
    slots = BoundedSemaphore(app.config["STREAM_LIMIT"])

    @app.after_request
    def headers(response):
        response.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
            }
        )
        return response

    @app.errorhandler(HTTPException)
    def problem(error):
        response = error.get_response()
        response.data = json.dumps({"error": error.description})
        response.content_type = "application/json"
        return response

    @app.errorhandler(sqlite3.Error)
    def storage_error(error):
        app.logger.error("Storage failure (%s)", type(error).__name__)
        return {"error": "Storage temporarily unavailable"}, 503

    @app.get("/")
    def dashboard():
        return app.send_static_file("index.html")

    @app.get("/healthz")
    def health():
        if db:
            with db.connect() as conn:
                conn.execute("SELECT seq FROM events LIMIT 1")
        return {"status": "ok", "capture": bool(db), "source": "demo" if demo else "local"}

    @app.get("/api/process_ids")
    def index():
        return {
            "process_ids": list(catalog),
            "names": NAMES if demo else {},
            "capture": bool(db),
            "source": "demo" if demo else "local",
        }

    @lru_cache(maxsize=12)
    def recording(process_id):
        rows = catalog.get(process_id)
        if not rows:
            abort(404, "Process not found")
        analyzer = Analyzer()
        frames = []
        for i, row in enumerate(rows, 1):
            final = i == len(rows)
            frame = analyzer.push(row, final=final)
            segments = frame.pop("segments")
            frames.append({**frame, "seq": i, "final": final})
        summary = {
            "process_id": process_id,
            "rows": len(rows),
            "process_duration": rows[-1]["time"] - rows[0]["time"],
            "segments": segments,
            "latest": frames[-1],
        }
        return frames, summary

    @app.get("/api/process/<int:process_id>/summary")
    def summary(process_id):
        return recording(process_id)[1]

    @app.get("/api/process/<int:process_id>/timeseries")
    def series(process_id):
        return recording(process_id)[0]

    def stream(generator):
        # Keep worker capacity for status and POST requests. close() also runs
        # on HEAD requests and disconnects before the first event.
        if request.method == "HEAD":
            return Response(mimetype="text/event-stream")
        if not slots.acquire(blocking=False):
            abort(503, "Too many concurrent streams")
        response = Response(
            generator, mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )
        response.call_on_close(slots.release)
        return response

    @app.get("/api/process/<int:process_id>/stream")
    def replay(process_id):
        frames, _ = recording(process_id)
        start = _cursor(len(frames))
        speed = request.args.get("speed", "1")
        if speed not in {"0.5", "1", "2", "4", "8", "16"}:
            abort(400, "Unsupported speed")
        if start == len(frames):
            return "", 204

        def generate():
            previous = frames[start]["time"]
            for frame in frames[start:]:
                # Compress long periods without data, preserve the measured clock.
                delay = min(5, (frame["time"] - previous) / float(speed))
                if delay:
                    time.sleep(delay)
                yield _event(frame)
                previous = frame["time"]
            yield "event: end\ndata: {}\n\n"

        return stream(generate())

    @app.before_request
    def validate_path():
        if request.path.startswith("/api/live/"):
            if not db:
                abort(403, "Live capture is disabled")
            for name in (request.view_args or {}).values():
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name):
                    abort(400, "Invalid machine or session")

    @app.get("/api/live/sessions")
    def list_sessions():
        return {"sessions": db.sessions()}

    @app.get("/api/live/<machine>/<session>")
    def status(machine, session):
        return db.status(machine, session)

    @app.post("/api/live/<machine>/<session>/readings")
    def ingest(machine, session):
        auth = request.headers.get("Authorization", "")
        if not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()):
            abort(401, "Bearer token required")
        try:
            body = request.get_json()
        except (RecursionError, ValueError):
            abort(400, "Invalid JSON")
        if not isinstance(body, dict) or body.keys() - {
            "seq",
            "time",
            "segment_id",
            "temp",
            "pressure",
            "flowRate",
            "totalVolume",
            "final",
        }:
            abort(400, "Expected a reading with known fields")
        seq, final = body.get("seq"), body.get("final", False)
        if type(seq) is not int or not 1 <= seq <= MAX_ROWS or type(final) is not bool:
            abort(400, "Expected an integer seq from 1 to 5000 and a boolean final")
        if seq == MAX_ROWS and not final:
            abort(400, "The last allowed reading must close the session")
        try:
            frame, created = db.append(machine, session, normalize_reading(body), seq, final)
        except ValueError as exc:
            abort(400, str(exc))
        except Conflict as exc:
            abort(409, str(exc))
        return {"latest": frame}, 201 if created else 200

    @app.get("/api/live/<machine>/<session>/stream")
    def subscribe(machine, session):
        state = db.status(machine, session)
        start = _cursor(state["count"])
        if state["final"] and start == state["count"]:
            return "", 204

        def generate():
            cursor = start
            heartbeat = time.monotonic()
            yield ": connected\n\n"
            while True:
                batch = db.after(machine, session, cursor)
                for frame in batch:
                    yield _event(frame)
                    cursor = frame["seq"]
                    if frame["final"]:
                        yield "event: end\ndata: {}\n\n"
                        return
                if not batch:
                    if time.monotonic() - heartbeat >= 10:
                        yield ": heartbeat\n\n"
                        heartbeat = time.monotonic()
                    time.sleep(app.config["POLL_SECONDS"])

        return stream(generate())

    return app
