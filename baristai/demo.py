"""Rebuild demo_shots.csv using only hand-specified scenarios and seeded noise."""

import csv
import io
import math
from random import Random

from .catalog import DEMO

# sample count, brew start, brew span, temperature target, pressure plateau
SCENARIOS = {
    101: (43, 6, 26, 93, 9.5),
    102: (35, 6, 18, 93, 6),
    103: (53, 7, 34, 93, 12.5),
    104: (45, 6, 27, 87, 9.5),
    105: (32, 5, 15, 93, 10.1),
    106: (59, 7, 40, 93, 9.5),
    107: (46, 0, 0, 93, 0),
}


def generate() -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["process_id", "segment_id", "time", "temp", "pressure", "flowRate", "totalVolume"]
    )
    rng = Random(42)
    for pid, (size, start, span, target, plateau) in SCENARIOS.items():
        volume = 0
        for t in range(size):
            age = t - start
            flow = 0
            pressure = 1.6
            if not span:
                phase = 4 if t < 40 else 5
                temp = target - 36 * math.exp(-t / 12)
            elif age < 0:
                phase = 5
                temp = target - 2.5 + t * 0.39
            elif age <= span:
                phase = 1
                temp = target + 0.65 * math.sin(age / 3) - 0.25 * math.cos(age / 5)
                pressure = 2 + (plateau - 2) * min(1, (age + 1) / 5) + 0.23 * math.sin(age / 2)
                flow = 1.4 + rng.uniform(-0.2, 0.2)
                volume += flow
            else:
                phase = 2 if age <= span + 3 else 4
                temp = target - 0.18 * (age - span)
                pressure = 1.6 + 3 * math.exp(-(age - span) / 2)
            writer.writerow(
                [
                    pid,
                    phase,
                    t,
                    round(temp + rng.uniform(-0.13, 0.13), 2),
                    round(pressure + rng.uniform(-0.12, 0.12), 2),
                    round(flow, 2),
                    round(volume, 2),
                ]
            )
    return out.getvalue()


if __name__ == "__main__":
    DEMO.write_bytes(generate().encode("ascii"))
