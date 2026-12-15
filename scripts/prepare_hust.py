"""Extract a seeded sample from the BatteryLife HUST archive using range requests."""

import concurrent.futures
import io
import json
import pickle
from pathlib import Path
import zipfile
import fsspec
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
URL = "https://zenodo.org/api/records/19688272/files/HUST.zip/content"


class PrimitiveUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        raise ValueError("Only primitive data objects are supported")


def extract(name):
    with fsspec.open(URL, block_size=262144) as remote:
        with zipfile.ZipFile(remote) as archive:
            data = PrimitiveUnpickler(io.BytesIO(archive.read(name))).load()
    cycles = data["cycle_data"]
    hits = [
        c["cycle_number"]
        for c in cycles
        if c["cycle_number"] > 50 and max(c["discharge_capacity_in_Ah"]) < 0.88
    ]
    record = {
        "id": data["cell_id"],
        "dataset": "HUST",
        "batch": 0,
        "life": min(hits) if hits else None,
        "source": URL,
        "observedThrough": max(c["cycle_number"] for c in cycles),
        "cycles": {},
    }
    for n in (10, 20, 50):
        c = next(c for c in cycles if c["cycle_number"] == n)
        t = np.array(c["time_in_s"])
        t -= t[0]
        record["cycles"][str(n)] = {
            "t": t.tolist(),
            "I": c["current_in_A"],
            "V": c["voltage_in_V"],
        }
    path = ROOT / "data/hust" / (record["id"] + ".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record))
    # Only observed endpoints enter the coverage evaluation.
    if hits:
        (ROOT / "data/cells" / path.name).write_text(json.dumps(record))
    print(
        record["id"],
        "EOL",
        record["life"],
        "recorded through",
        record["observedThrough"],
        flush=True,
    )


if __name__ == "__main__":
    with fsspec.open(URL, block_size=262144) as remote:
        with zipfile.ZipFile(remote) as archive:
            names = sorted(n for n in archive.namelist() if n.endswith(".pkl"))
    selected = np.random.default_rng(2026).choice(names, 12, replace=False).tolist()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(extract, selected))
