# Battery screening replay

CellGate screens lab-cell cycle life against a selected target using recorded measurements from cycles 10 and 50. See the [teammate guide](docs/CellGate%20-%20Teammate%20Guide.pdf) for the workflow, model results, and demo steps.

## Run the public demo

Open [CellGate on GitHub Pages](https://rayirth556.github.io/CellGate/). The first visit downloads the Python browser runtime and the sample recordings. The same Python model runs in a background browser worker via Pyodide. Uploaded readings and saved decisions stay in that browser.

The local app serves the same model through a Python HTTP server. GitHub Pages serves the static build and the browser handles the app's calculations. A future shared deployment can run the Python API on an application host if the team needs a central decision log or a physical cycler connection.

## Run locally

Install Git and [Python 3.12](https://www.python.org/downloads/). The repository includes the prepared battery recordings used by the demo. You can run the app offline after installing the Python dependencies.

**macOS or Linux**

```sh
git clone https://github.com/Rayirth556/CellGate.git
cd CellGate
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py
```

**Windows PowerShell**

```powershell
git clone https://github.com/Rayirth556/CellGate.git
cd CellGate
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py
```

Keep the terminal open and visit [localhost:8765](http://localhost:8765/). Turn on **Demo mode**, select **MATR b3c1** with the **600-cycle** target, then click **Load & check readings**. Press **Ctrl+C** in the terminal to stop the server.

## Run in GitHub Codespaces

Create a codespace from this repository. Wait for dependencies to install, then run `python server.py` in the codespace terminal. Open the CellGate preview for forwarded port 8765. The app uses a Python server for model predictions and uploads.

## What the demo does

Enable Demo mode, select a lab cell and target, then check readings, review the recommendation, and save the decision. You can then reveal recorded cycle life. Fault controls apply errors to the recorded measurements before the model processes them. The legacy dashboard is available at /legacy.

## Download or rebuild the datasets

Use the prepared recordings in the repository to reproduce the demo. Download the original datasets if you need the full cycle histories or want to rebuild the compact files. The compact files contain time, current, and voltage readings at cycles 10, 20, and 50, plus the observed lifetime when available.

| Dataset | Included in the repository | Original download |
| --- | --- | --- |
| MATR batches 1 and 2 | 79 development cells in `data/cells/` | [Original MATR project and batch files](https://data.matr.io/1/projects/5c48dd2bc625d700019f3204) |
| MATR batch 3 | 43 evaluation cells in `data/cells/` | [Original MATR project and batch files](https://data.matr.io/1/projects/5c48dd2bc625d700019f3204) |
| MATR batch 4 | 45 stress-test cells in `data/cells_b4/` | [January 2019 batch, MATLAB file](https://data.matr.io/assetstore/85/13/851331bb015245eba64586099449fa93) (2.6 GB) |
| HUST | 12 replay cells in `data/hust/` | [Original HUST dataset](https://data.mendeley.com/datasets/nsc7hnsg4s/2) or the [BatteryLife archive](https://zenodo.org/records/19688272) used by the importer |

After installing the dependencies above, run these commands from the repository root to prepare MATR batches 1–3 and the HUST replay sample. On Windows, substitute `.\.venv\Scripts\python.exe` for `.venv/bin/python`.

```sh
.venv/bin/python -c "from pathlib import Path; Path('data/cells').mkdir(parents=True, exist_ok=True)"
.venv/bin/python scripts/prepare_data.py
.venv/bin/python scripts/prepare_hust.py
```

The scripts read parts of the original archives over the network. The MATR script skips prepared files already present in `data/cells/`. The HUST script writes a fixed 12-cell sample from the BatteryLife archive to `data/hust/`. Use the checked-in `data/cells_b4/` files for the current batch-4 results. Those files come from the January 2019 archive, which the batch 1–3 script does not process.

## Reproducibility

- Original MATR files are read with HTTP range requests by scripts/prepare_data.py. The compact data/cells files retain full-resolution readings at cycles 10, 20 and 50. Source URLs and endpoints are attached to each cell.
- The end-of-life label is the original MATR cycle_life field. Records whose final discharge capacity exceeds 0.885 Ah are excluded. This tolerance retains recordings that stop immediately before the nominal 0.88 Ah endpoint.
- Continued cells b1c0–b1c4 and b2c7–b2c9/b2c15–b2c16 are excluded from both batches. Known unfinished first-batch cells and the documented third-batch acquisition problem b3c37 are excluded.
- MATR batches 1 and 2 provide development cells, split deterministically with seed 2026 into 60% fitting, 20% calibration and 20% tuning. Batch 3 provides the evaluation.
- At each checkpoint, model selection compares standardized ridge regressions with alpha 0.1, 1, 10 and 100, direct and logarithmic lifetime targets, and three feature subsets. Selection minimizes mean absolute error averaged equally over the two fitting-batch validation folds. The calibration and policy-validation cells are excluded from fitting and selection.
- Curve features compare voltage at 25 matched fractions of discharge (10% to 90%) between cycles. Interpolation onto a 256-point capacity grid and Gaussian smoothing (10 grid points) reduce sensitivity to sample jitter. Capacity integration, gap detection, and voltage coverage use the original readings.
- Uncertainty uses the larger of the finite-sample 90% calibration residual quantile and the 90th percentile cross-batch absolute residual. This cross-batch guard is empirical. Target coverage after dataset shift or selecting accepted estimates is assessed with the scorecard.
- Familiarity uses the 95th percentile cross-batch feature distance. Interval width depends on prediction errors, independently of that distance.
- A shared operator-selected full-width tolerance applies at 20 and 50 cycles. The default 700 cycles is a demo assumption. Choices of 500, 700, 900 and 1,200 cycles expose the usefulness-versus-uncertainty trade-off. Acceptance checks use width before physical clipping at zero.
- Extra cycles are recommended only when policy-validation cells show that further testing can produce a narrower accepted estimate at the chosen tolerance. This is preliminary evidence from a small development sample.
- Batch 3 has already informed the diagnosis. Updated results on it are exploratory and need independent replication.
- Missing blocks retain timestamps. A gap above the larger of 30 seconds or eight median sampling intervals flags the record. Out-of-range voltage coverage is also flagged.
- Sensor errors use physical units and repeatable seeds. The offset scale references TI BQ76952 typical voltage accuracy. Noise, gain and dropout settings are illustrative stress scenarios.
- Scripts/prepare_hust.py draws 12 HUST cells with seed 2026 from the BatteryLife archive. Only directly observed crossings of 0.88 Ah enter lifetime-coverage evaluation. Censored recordings remain in data/hust for inspection.

The current dashboard uses `index.html`, `cellgate.js`, and `cellgate.css`. The local Python server and model are in `server.py` and `engine.py`.

## Sources

[MATR original data documentation](https://github.com/rdbraatz/data-driven-prediction-of-battery-cycle-life-before-capacity-degradation)

[BatteryLife standardized dataset archive](https://zenodo.org/records/19688272)

[HUST original study data](https://data.mendeley.com/datasets/nsc7hnsg4s/2)

[TI BQ76952 specifications](https://www.ti.com/product/BQ76952)


## Earlier exploratory results before the CellGate noise fix

Across 43 previously inspected MATR batch-3 cells, 50-cycle mean absolute error is 206 cycles, compared with 223 in the initial model. Interval coverage improves from 28/43 to 38/43, with an approximately 808-cycle full width. The 20-cycle model has mean absolute error of 480 cycles, compared with 461 initially.

At the default 700-cycle tolerance, all estimates are referred for full testing and the policy avoids spending another 30 cycles on intervals that remain too wide. At a 900-cycle tolerance, all 43 cells receive the extra cycles and their later estimates are accepted. Coverage is 38/43 (88.4%). The selective policy currently provides no cycle savings over fixed 50-cycle testing at that tolerance. Evidence for useful early stopping and independent validation remain outstanding.

Run `.venv/bin/python scripts/evaluate.py` to reproduce the current results and the width-tolerance comparison. The current gate results are in [data/gate_evaluation.json](data/gate_evaluation.json).
