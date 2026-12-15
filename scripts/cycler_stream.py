"""Virtual battery cycler datastream simulator.

Streams recorded laboratory cycle readings (cycles 10 and 50) sample-by-sample
with optional hardware sensor faults injected in real time before analysis.

Can be imported by server.py for Server-Sent Events (/api/stream) or run
directly from the terminal:

    .venv/bin/python scripts/cycler_stream.py --cell b3c7 --fault noise --magnitude 5
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import FAULTS, LIMITS, sensor  # noqa: E402


def _seed_for(cell_id, cycle):
    digest = hashlib.sha256(f"{cell_id}:{cycle}".encode()).digest()
    return int.from_bytes(digest[:4], "little")


def stream_cell(
    record,
    cycles=(10, 50),
    fault="clean",
    magnitude=0,
    chunk_size=36,
    delay_s=0.025,
):
    """Yield hardware-monitor packets for the selected cell and fault setting."""
    if fault not in FAULTS:
        raise ValueError(f"Unsupported fault: {fault}")
    lo, hi = LIMITS[fault]
    if not lo <= magnitude <= hi:
        raise ValueError(f"Fault magnitude {magnitude} outside [{lo}, {hi}]")

    cell_id = record["id"]
    prepared = {}
    total_samples = 0
    for ck in cycles:
        raw = record["cycles"][str(ck)]
        observed = sensor(raw, fault=fault, magnitude=magnitude, seed=_seed_for(cell_id, ck))
        t = np.asarray(observed["t"], dtype=float)
        i = np.asarray(observed["I"], dtype=float)
        v = np.asarray(observed["V"], dtype=float)
        prepared[ck] = (t, i, v)
        total_samples += len(t)

    yield {
        "event": "header",
        "cell": cell_id,
        "dataset": record["dataset"],
        "batch": record["batch"],
        "cycles": list(cycles),
        "fault": fault,
        "magnitude": magnitude,
        "totalSamples": total_samples,
    }

    sent_total = 0
    for ck in cycles:
        t, i, v = prepared[ck]
        n = len(t)
        dis_ah = 0.0
        max_gap = 0.0
        for start in range(0, n, chunk_size):
            end = min(n, start + chunk_size)
            # Track running discharge capacity and sample gap directly from stream
            if end > 1:
                seg_start = max(0, start - 1)
                dt = np.diff(t[seg_start:end])
                if len(dt):
                    max_gap = max(max_gap, float(np.max(dt)))
                    i_mid = (i[seg_start : end - 1] + i[seg_start + 1 : end]) / 2.0
                    dis_mask = i_mid < -0.1
                    if np.any(dis_mask):
                        dis_ah += float(np.sum(-i_mid[dis_mask] * dt[dis_mask] / 3600.0))

            sent_total += end - start
            yield {
                "event": "chunk",
                "cell": cell_id,
                "cycle": ck,
                "samplesInCycle": end,
                "cycleTotal": n,
                "sentTotal": sent_total,
                "totalSamples": total_samples,
                "latestT": round(float(t[end - 1]), 2),
                "latestV": round(float(v[end - 1]), 4),
                "latestI": round(float(i[end - 1]), 3),
                "dischargeAh": round(dis_ah, 4),
                "maxGapS": round(max_gap, 2),
            }
            if delay_s > 0:
                time.sleep(delay_s)

        yield {
            "event": "cycle_complete",
            "cell": cell_id,
            "cycle": ck,
            "samples": n,
            "dischargeAh": round(dis_ah, 4),
            "maxGapS": round(max_gap, 2),
        }

    yield {
        "event": "complete",
        "cell": cell_id,
        "sentTotal": sent_total,
        "totalSamples": total_samples,
    }


def _find_cell(cell_id):
    for folder in ("data/cells", "data/cells_b4", "data/hust"):
        path = ROOT / folder / f"{cell_id}.json"
        if path.exists():
            return json.loads(path.read_text())
    raise FileNotFoundError(f"Cell {cell_id} not found in data/cells, data/cells_b4, or data/hust")


def main():
    parser = argparse.ArgumentParser(description="Stream virtual battery cycler readings")
    parser.add_argument("--cell", default="b3c7", help="Cell ID (e.g. b3c7, b4c0, HUST_1-2)")
    parser.add_argument("--fault", default="clean", choices=sorted(FAULTS))
    parser.add_argument("--magnitude", type=float, default=0.0)
    parser.add_argument("--delay", type=float, default=0.03, help="Seconds between telemetry chunks")
    parser.add_argument("--chunk-size", type=int, default=40)
    args = parser.parse_args()

    record = _find_cell(args.cell)
    try:
        for pkt in stream_cell(
            record,
            fault=args.fault,
            magnitude=args.magnitude,
            chunk_size=args.chunk_size,
            delay_s=args.delay,
        ):
            print(json.dumps(pkt), flush=True)
    except BrokenPipeError:
        pass


if __name__ == "__main__":
    main()
