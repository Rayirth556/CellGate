"""Extract recorded early-cycle measurements directly from the original MATR files."""

import concurrent.futures
import json
from pathlib import Path
import fsspec
import h5py
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
URLS = {
    1: "https://data.matr.io/assetstore/17/63/1763448875b148d79e032c24f8937c23",
    2: "https://data.matr.io/assetstore/f7/eb/f7eb42ebc0584cba855a98d127fc6842",
    3: "https://data.matr.io/assetstore/52/f5/52f5b9a1ab3a46ad952ee29eb99495b0",
}
# Continued cells are excluded in both runs. Incomplete first-batch cells and
# the third-batch channel with documented acquisition trouble are also excluded.
EXCLUDE = {1: {0, 1, 2, 3, 4, 8, 10, 12, 13, 22}, 2: {7, 8, 9, 15, 16}, 3: {37}}


def extract(task):
    batch_number, shard = task
    directory = ROOT / "data/cells"
    with fsspec.open(URLS[batch_number], block_size=1024 * 1024) as remote:
        with h5py.File(remote, "r") as f:
            batch = f["batch"]
            for i in range(batch["cycles"].shape[0]):
                name = f"b{batch_number}c{i}"
                path = directory / f"{name}.json"
                if i % 3 != shard or i in EXCLUDE[batch_number]:
                    continue
                if path.exists() and "endCapacity" in json.loads(path.read_text()):
                    continue
                summary = f[batch["summary"][i, 0]]
                capacities = np.asarray(summary["QDischarge"]).ravel()
                cycle_numbers = np.asarray(summary["cycle"]).ravel()
                # EOL at first discharge below 80% of the 1.1 Ah nominal capacity.
                if capacities[-1] > 0.885:
                    print(name, "censored; omitted", flush=True)
                    continue
                life = int(np.asarray(f[batch["cycle_life"][i, 0]]).ravel()[0])
                cycles = f[batch["cycles"][i, 0]]
                record = {
                    "id": name,
                    "dataset": "MATR",
                    "batch": batch_number,
                    "life": life,
                    "endCapacity": float(capacities[-1]),
                    "source": URLS[batch_number],
                    "cycles": {},
                }
                for n in [10, 20, 50]:
                    # The original MATLAB cycle array is one-based.
                    channels = {
                        k: np.asarray(f[cycles[k][n - 1, 0]]).ravel()
                        for k in ["t", "I", "V"]
                    }
                    channels["t"] *= 60  # Original time is minutes; export seconds.
                    record["cycles"][str(n)] = {
                        k: np.round(v, 7).tolist() for k, v in channels.items()
                    }
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(record))
                temporary.replace(path)
                print(name, life, flush=True)


if __name__ == "__main__":
    with concurrent.futures.ProcessPoolExecutor(max_workers=9) as pool:
        list(
            pool.map(extract, [(batch, shard) for batch in URLS for shard in range(3)])
        )
