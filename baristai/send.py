"""Replay a synthetic demo session via HTTP or MQTT."""

import argparse
import math
import time

from .catalog import load_catalog
from .mqtt import http_sink, publish, validate_identity


def readings(machine: str, session: str, process: int, speed: float):
    validate_identity(machine, session)
    if not math.isfinite(speed) or speed < 0:
        raise ValueError("speed must be 0 (unpaced) or a positive multiplier")
    rows = load_catalog().get(process)
    if not rows:
        raise ValueError("unknown demo process")
    started = time.monotonic()
    for seq, row in enumerate(rows, start=1):
        if speed:
            time.sleep(max(0, started + row["time"] / speed - time.monotonic()))
        yield {
            "machine": machine,
            "session": session,
            "seq": seq,
            "final": seq == len(rows),
            **row,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--machine", default="demo")
    parser.add_argument("--session", required=True, help="unique session ID for this shot")
    parser.add_argument("--process", type=int, default=101)
    parser.add_argument("--speed", type=float, default=1, help="time multiplier, 0 for no pacing")
    parser.add_argument("--mqtt", action="store_true", help="publish to broker instead of API")
    args = parser.parse_args()
    events = readings(args.machine, args.session, args.process, args.speed)
    try:
        if args.mqtt:
            publish(events)
            print("Demo acknowledged by broker. Check the API for bridge delivery.")
        else:
            with http_sink() as send:
                for event in events:
                    send(event)
            print("Demo accepted by API.")
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"Replay stopped: {exc}") from None


if __name__ == "__main__":
    main()
