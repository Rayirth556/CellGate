"""Deterministic sensor replay, lifetime regression, calibration and evaluation."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).parent
FAULTS = {"clean", "offset", "noise", "gain", "dropout"}
LIMITS = {
    "clean": (0, 0),
    "offset": (-30, 30),
    "noise": (0, 15),
    "gain": (-5, 5),
    "dropout": (0, 10),
}


def sensor(trace, fault="clean", magnitude=0, seed=42):
    """Operate only on recorded readings, with no access to a cell lifetime."""
    t, current, voltage = [np.array(trace[k], dtype=float) for k in ("t", "I", "V")]
    if fault == "offset":
        voltage += magnitude / 1000
    elif fault == "noise":
        voltage += np.random.default_rng(seed).normal(0, magnitude / 1000, len(t))
    elif fault == "gain":
        current *= 1 + magnitude / 100
    elif fault == "dropout" and magnitude > 0:
        discharge = np.flatnonzero(current < -0.1)
        if len(discharge):
            start = discharge[len(discharge) // 2]
            length = max(1, round(len(discharge) * magnitude / 100))
            keep = np.ones(len(t), dtype=bool)
            keep[start : start + length] = False
            t, current, voltage = t[keep], current[keep], voltage[keep]
    return {"t": t, "I": current, "V": voltage}


def discharge(trace):
    t, current, voltage = [np.asarray(trace[k], dtype=float) for k in ("t", "I", "V")]
    select = current < -0.1
    t, current, voltage = t[select], current[select], voltage[select]
    if len(t) < 10 or not all(np.isfinite(a).all() for a in (t, current, voltage)):
        raise ValueError("Insufficient finite discharge measurements")
    # Reject non-monotonic timestamps before integration.
    if np.any(np.diff(t) <= 0):
        raise ValueError("Discharge timestamps must increase")
    dt = np.diff(t)
    gap = float(np.max(dt))
    typical = float(np.median(dt))
    charge = np.r_[0, np.cumsum(-(current[:-1] + current[1:]) / 2 * dt / 3600)]
    # On the LFP voltage plateau, inverting the curve magnifies millivolt
    # jitter into large capacity shifts. Compare voltage at aligned fractions
    # of discharge instead. Smooth on a uniform capacity grid so sample rate
    # does not set the filter width.
    capacity_grid = np.linspace(0, charge[-1], 256)
    voltage_grid = np.interp(capacity_grid, charge, voltage)
    smoothed_voltage = gaussian_filter1d(voltage_grid, sigma=10, mode="nearest")
    curve = np.interp(
        np.linspace(0.1, 0.9, 25) * charge[-1], capacity_grid, smoothed_voltage
    )
    voltage_min, voltage_max = float(voltage.min()), float(voltage.max())
    return (
        charge,
        curve,
        {
            "gap": gap,
            "typical": typical,
            "bad": bool(
                gap > max(30, typical * 8) or voltage_min > 2.9 or voltage_max < 3.3
            ),
            "voltageMin": voltage_min,
            "voltageMax": voltage_max,
        },
    )


def features(record, checkpoint, fault="clean", magnitude=0):
    profiles, qualities, capacities = [], [], []
    for n in (10, checkpoint):
        digest = hashlib.sha256(f"{record['id']}:{n}".encode()).digest()
        trace = sensor(
            record["cycles"][str(n)],
            fault,
            magnitude,
            int.from_bytes(digest[:4], "little"),
        )
        charge, curve, quality = discharge(trace)
        profiles.append(curve)
        capacities.append(charge[-1])
        qualities.append(quality)
    delta = profiles[1] - profiles[0]
    vector = [
        capacities[1],
        capacities[1] - capacities[0],
        float(np.mean(delta)),
        float(np.log10(np.var(delta) + 1e-10)),
        float(np.min(delta)),
        float(np.max(delta)),
    ]
    quality = dict(max(qualities, key=lambda q: q["gap"]))
    quality["bad"] = any(q["bad"] for q in qualities)
    return np.array(vector), quality, quality["bad"]


class BatteryEngine:
    def __init__(self):
        self.records = [
            json.loads(p.read_text())
            for p in sorted((ROOT / "data/cells").glob("*.json"))
        ]
        known = {r["id"] for r in self.records}
        self.records.extend(
            json.loads(p.read_text())
            for p in sorted((ROOT / "data/hust").glob("*.json"))
            if p.stem not in known
        )
        self.by_id = {r["id"]: r for r in self.records}
        self.stress_records = [
            json.loads(p.read_text())
            for p in sorted((ROOT / "data/cells_b4").glob("*.json"))
        ]
        self.all_by_id = {**self.by_id, **{r["id"]: r for r in self.stress_records}}
        development = [
            r for r in self.records if r["dataset"] == "MATR" and r["batch"] in (1, 2)
        ]
        rng = np.random.default_rng(2026)
        development = [development[i] for i in rng.permutation(len(development))]
        a, b = int(0.6 * len(development)), int(0.8 * len(development))
        if min(a, b - a, len(development) - b) < 8:
            raise ValueError(
                "Need at least 40 development cells for separated fitting, calibration and tuning"
            )
        self.train, self.calibration, self.tuning = (
            development[:a],
            development[a:b],
            development[b:],
        )
        self.test = [
            r for r in self.records if r["dataset"] == "HUST" or r["batch"] == 3
        ]
        self.models = {}
        self.validation = {}
        self.width_limit = 700.0
        for checkpoint in (20, 50):
            x = np.array([features(r, checkpoint)[0] for r in self.train])
            y = np.array([r["life"] for r in self.train])
            batches = np.array([r["batch"] for r in self.train])
            candidates = []
            for columns in ([3], [2, 3, 4, 5], list(range(6))):
                for log_target in (False, True):
                    for alpha in (0.1, 1, 10, 100):
                        predictions = np.zeros(len(y))
                        distances = np.zeros(len(y))
                        for batch in (1, 2):
                            fit, held = batches != batch, batches == batch
                            scaler = StandardScaler().fit(x[fit][:, columns])
                            z = scaler.transform(x[fit][:, columns])
                            model = Ridge(alpha=alpha).fit(
                                z, np.log(y[fit]) if log_target else y[fit]
                            )
                            validation_z = scaler.transform(x[held][:, columns])
                            values = model.predict(validation_z)
                            predictions[held] = np.exp(values) if log_target else values
                            distances[held] = np.min(
                                np.linalg.norm(validation_z[:, None, :] - z, axis=2),
                                axis=1,
                            )
                        mae = float(
                            np.mean(
                                [
                                    np.mean(
                                        abs(predictions[batches == b] - y[batches == b])
                                    )
                                    for b in (1, 2)
                                ]
                            )
                        )
                        candidates.append(
                            (mae, columns, log_target, alpha, predictions, distances)
                        )
            best = min(candidates, key=lambda c: c[0])
            mae, columns, log_target, alpha, predictions, distances = best
            scaler = StandardScaler().fit(x[:, columns])
            z = scaler.transform(x[:, columns])
            model = Ridge(alpha=alpha).fit(z, np.log(y) if log_target else y)
            m = {
                "scaler": scaler,
                "model": model,
                "z": z,
                "columns": columns,
                "log_target": log_target,
                "alpha": alpha,
                "width_limit": self.width_limit,
            }
            self.models[checkpoint] = m
            calibration_errors = [
                abs(self.estimate(r, checkpoint)[0] - r["life"])
                for r in self.calibration
            ]
            rank = math.ceil((len(calibration_errors) + 1) * 0.9)
            if rank > len(calibration_errors):
                raise ValueError(
                    "At least nine calibration cells are required for a finite 90% interval"
                )
            # Guard the calibration estimate with observed cross-batch errors.
            m["q"] = float(
                max(
                    sorted(calibration_errors)[rank - 1],
                    np.quantile(abs(predictions - y), 0.9, method="higher"),
                )
            )
            m["distance_limit"] = float(np.quantile(distances, 0.95))
            self.validation[checkpoint] = {
                "mae": mae,
                "columns": columns,
                "log_target": log_target,
                "alpha": alpha,
                "cross_batch_error_90": float(
                    np.quantile(abs(predictions - y), 0.9, method="higher")
                ),
            }
        self._policy_support = {}
        self.split = {
            k: [r["id"] for r in getattr(self, k)]
            for k in ("train", "calibration", "tuning", "test")
        }
        self.gate_catalog = [
            *[
                {
                    "id": r["id"],
                    "dataset": r["dataset"],
                    "batch": r["batch"],
                    "role": (
                        "external_replay" if r["dataset"] == "HUST" else "evaluation"
                    ),
                }
                for r in self.test
            ],
            *[
                {
                    "id": r["id"],
                    "dataset": r["dataset"],
                    "batch": r["batch"],
                    "role": "stress_test",
                }
                for r in self.stress_records
            ],
        ]

    def testing_supported(self, width_limit):
        """Use tuning outcomes to decide whether extra cycles can unlock an estimate."""
        if width_limit not in self._policy_support:
            pairs = [
                (
                    self.evaluate(r, 20, allow_more=False, width_limit=width_limit),
                    self.evaluate(r, 50, allow_more=False, width_limit=width_limit),
                )
                for r in self.tuning
            ]
            self._policy_support[width_limit] = any(
                a["action"] != "Accept estimate"
                and not a["quality"]["bad"]
                and a["distance"] <= a["distanceLimit"]
                and b["action"] == "Accept estimate"
                and b["width"] < a["width"]
                for a, b in pairs
            )
        return self._policy_support[width_limit]

    def estimate(self, record, checkpoint, fault="clean", magnitude=0):
        x, _, _ = features(record, checkpoint, fault, magnitude)
        m = self.models[checkpoint]
        z = m["scaler"].transform([x[m["columns"]]])
        distance = float(np.min(np.linalg.norm(m["z"] - z, axis=1)))
        prediction = float(m["model"].predict(z)[0])
        return (float(np.exp(prediction)) if m["log_target"] else prediction), distance

    def evaluate(
        self,
        record,
        checkpoint,
        fault="clean",
        magnitude=0,
        allow_more=True,
        width_limit=None,
    ):
        width_limit = self.width_limit if width_limit is None else width_limit
        _, quality, bad = features(record, checkpoint, fault, magnitude)
        pred, distance = self.estimate(record, checkpoint, fault, magnitude)
        m = self.models[checkpoint]
        half = m["q"]
        low, high = max(checkpoint, pred - half), max(checkpoint, pred + half)
        reasons = []
        if bad:
            reasons.append(
                "Discharge readings contain a large gap or insufficient voltage coverage."
            )
        if distance > m["distance_limit"]:
            reasons.append(
                "Measured behaviour is outside the development-set familiarity threshold."
            )
        width = 2 * half  # Physical clipping must not create artificial confidence.
        blocked = bool(reasons)
        if width > width_limit:
            reasons.append(
                f"The lifetime interval exceeds the shared {width_limit:g}-cycle width limit."
            )
        if blocked:
            action = "Full test"
        elif width > width_limit:
            action = (
                "Test longer"
                if checkpoint == 20
                and allow_more
                and self.testing_supported(width_limit)
                else "Full test"
            )
            if checkpoint == 20 and action == "Full test":
                reasons.append(
                    "Development cells provide insufficient evidence that 30 more cycles will meet this tolerance."
                )
        else:
            action = "Accept estimate"
            reasons.append(
                "Signal quality, familiarity and interval width meet the configured thresholds."
            )
        return {
            "prediction": max(0, pred - checkpoint),
            "low": max(0, low - checkpoint),
            "high": max(0, high - checkpoint),
            "width": width,
            "action": action,
            "reasons": reasons,
            "distance": distance,
            "distanceLimit": m["distance_limit"],
            "widthLimit": width_limit,
            "quality": quality,
            "checkpoint": checkpoint,
        }

    def replay(self, cell_id, checkpoint, fault, magnitude, width_limit=None):
        r = self.by_id[cell_id]
        result = self.evaluate(r, checkpoint, fault, magnitude, width_limit=width_limit)
        clean = r["cycles"][str(checkpoint)]
        observed = sensor(
            clean,
            fault,
            magnitude,
            int.from_bytes(
                hashlib.sha256(f"{cell_id}:{checkpoint}".encode()).digest()[:4],
                "little",
            ),
        )
        result["trace"] = {k: np.asarray(v).tolist() for k, v in observed.items()}
        result["reference"] = clean
        result["id"] = cell_id
        return result

    def scorecard(self, dataset, fault, magnitude, width_limit=None):
        records = [r for r in self.test if r["dataset"] == dataset]
        if not records:
            return {
                "rows": [],
                "count": 0,
                "observedCount": 0,
                "extraTested": 0,
                "narrowed": 0,
                "coveredAfterExtra": 0,
            }
        early = [
            self.evaluate(r, 20, fault, magnitude, width_limit=width_limit)
            for r in records
        ]
        late = [
            self.evaluate(r, 50, fault, magnitude, width_limit=width_limit)
            for r in records
        ]
        extra = {i for i, e in enumerate(early) if e["action"] == "Test longer"}
        widest = set(
            sorted(range(len(records)), key=lambda i: early[i]["width"], reverse=True)[
                : len(extra)
            ]
        )
        strategies = [
            ("Fixed 20 cycles", set()),
            ("Fixed 50 cycles", set(range(len(records)))),
            ("Selective testing", extra),
            ("Widest ranges · same budget", widest),
        ]
        rows = []
        for label, selection in strategies:
            final = [
                late[i] if i in selection else early[i] for i in range(len(records))
            ]
            accepted = [
                i for i, e in enumerate(final) if e["action"] == "Accept estimate"
            ]
            covers = (
                lambda i: final[i]["low"]
                <= records[i]["life"] - final[i]["checkpoint"]
                <= final[i]["high"]
            )
            labelled = [i for i in accepted if records[i]["life"] is not None]
            observed = [i for i, r in enumerate(records) if r["life"] is not None]
            hit = sum(covers(i) for i in labelled)
            rows.append(
                {
                    "strategy": label,
                    "accepted": len(accepted),
                    "covered": hit,
                    "labelledAccepted": len(labelled),
                    "coverage": hit / len(labelled) if labelled else None,
                    "allCoverage": (
                        sum(covers(i) for i in observed) / len(observed)
                        if observed
                        else None
                    ),
                    "meanCycles": 20 + 30 * len(selection) / len(records),
                    "medianWidth": (
                        float(np.median([final[i]["width"] for i in accepted]))
                        if accepted
                        else None
                    ),
                    "referred": len(records) - len(accepted),
                }
            )
        return {
            "count": len(records),
            "observedCount": len(observed),
            "rows": rows,
            "extraTested": len(extra),
            "narrowed": sum(late[i]["width"] < early[i]["width"] for i in extra),
            "coveredAfterExtra": sum(
                late[i]["low"] <= records[i]["life"] - 50 <= late[i]["high"]
                for i in extra
                if records[i]["life"] is not None
            ),
        }

    def evaluate_gate(self, record, min_life=600, fault="clean", magnitude=0):
        """Evaluate Cycle-50 lower-bound screening gate with real trace curves."""
        if not 100 <= min_life <= 2000:
            raise ValueError("Required lifetime must be between 100 and 2000 cycles")

        curves_out = {}
        capacities = {}
        qualities = {}
        for ck in (10, 50):
            digest = hashlib.sha256(f"{record['id']}:{ck}".encode()).digest()
            trace = sensor(
                record["cycles"][str(ck)],
                fault,
                magnitude,
                int.from_bytes(digest[:4], "little"),
            )
            charge, _, quality = discharge(trace)
            t_arr = np.asarray(trace["t"], dtype=float)
            i_arr = np.asarray(trace["I"], dtype=float)
            v_arr = np.asarray(trace["V"], dtype=float)
            sel = i_arr < -0.1
            v_dis = v_arr[sel]
            # Downsample discharge curve to <= 80 points for responsive plotting
            idx = np.unique(np.linspace(0, len(charge) - 1, min(80, len(charge)), dtype=int))
            curves_out[f"c{ck}"] = [
                {"q": round(float(charge[j]), 4), "v": round(float(v_dis[j]), 4)}
                for j in idx
            ]
            capacities[ck] = float(charge[-1])
            qualities[ck] = quality

        pred, distance = self.estimate(record, 50, fault, magnitude)
        m = self.models[50]
        margin = float(m["q"])
        low = max(50.0, pred - margin)
        high = max(50.0, pred + margin)
        gap_ok = all(
            q["gap"] <= max(30.0, 8.0 * q["typical"]) for q in qualities.values()
        )
        worst_quality = dict(
            max(
                qualities.values(),
                key=lambda q: q["gap"] / max(30.0, 8.0 * q["typical"]),
            )
        )
        gap_limit = max(30.0, 8.0 * worst_quality["typical"])
        common_vmin = max(q["voltageMin"] for q in qualities.values())
        common_vmax = min(q["voltageMax"] for q in qualities.values())
        voltage_ok = common_vmin <= 2.9 and common_vmax >= 3.3
        signal_ok = gap_ok and voltage_ok
        familiar_ok = distance <= float(m["distance_limit"])

        if not signal_ok:
            action = "FULL TEST"
            rec_code = "CHECK_SIGNAL"
            reason = (
                "Incomplete or gapped readings: check the log or repeat the measurement."
            )
            saved = 0
        elif not familiar_ok:
            action = "FULL TEST"
            rec_code = "REVIEW_UNFAMILIAR"
            reason = (
                "Readings differ from the model's reference cells: review before relying on the estimate."
            )
            saved = 0
        elif low >= min_life:
            action = "ACCEPT"
            rec_code = "MEETS_SCREEN"
            reason = (
                f"Estimated lower bound ({round(low):,} cycles) clears the {round(min_life):,}-cycle target."
            )
            saved = max(0, int(round(min_life - 50)))
        else:
            action = "FULL TEST"
            rec_code = "VERIFY_LIFETIME"
            reason = (
                f"Estimated lower bound ({round(low):,} cycles) is below the {round(min_life):,}-cycle target."
            )
            saved = 0

        cap10, cap50 = capacities[10], capacities[50]
        retention = (100.0 * cap50 / cap10) if cap10 > 0 else 0.0
        role = record.get(
            "role",
            "external_replay"
            if record["dataset"] == "HUST"
            else ("stress_test" if record["batch"] == 4 else "evaluation"),
        )
        return {
            "id": record["id"],
            "dataset": record["dataset"],
            "batch": record["batch"],
            "role": role,
            "chemistry": "LFP / Graphite · 1.1 Ah · 30 °C",
            "checkpoint": 50,
            "minLife": float(min_life),
            "prediction": round(pred, 1),
            "margin": round(margin, 1),
            "low": round(low, 1),
            "high": round(high, 1),
            "action": action,
            "recommendationCode": rec_code,
            "savedCycles": saved,
            "reason": reason,
            "checks": {
                "cyclesOk": True,
                "gapOk": bool(gap_ok),
                "gapSeconds": round(float(worst_quality["gap"]), 2),
                "typicalSeconds": round(float(worst_quality["typical"]), 2),
                "gapLimitSeconds": round(float(gap_limit), 1),
                "voltageOk": bool(voltage_ok),
                "voltageMin": round(float(common_vmin), 3),
                "voltageMax": round(float(common_vmax), 3),
                "signalOk": bool(signal_ok),
                "familiarOk": bool(familiar_ok),
                "distance": round(float(distance), 2),
                "distanceLimit": round(float(m["distance_limit"]), 2),
            },
            "metrics": {
                "capacity10": round(cap10, 4),
                "capacity50": round(cap50, 4),
                "retentionPct": round(retention, 2),
            },
            "curves": curves_out,
        }

    def gate_scorecard(self, group="B3", min_life=600, fault="clean", magnitude=0):
        """Evaluate Cycle-50 lower-bound gate across a cohort (B3, B4, or HUST)."""
        if group == "B3":
            records = [
                r for r in self.test if r["dataset"] == "MATR" and r["batch"] == 3
            ]
        elif group == "B4":
            records = list(self.stress_records)
        elif group == "HUST":
            records = [r for r in self.test if r["dataset"] == "HUST"]
        else:
            raise ValueError(f"Unknown cohort group: {group}")

        if not records:
            return {"group": group, "count": 0, "accepted": 0, "referred": 0}

        results = [
            self.evaluate_gate(r, min_life=min_life, fault=fault, magnitude=magnitude)
            for r in records
        ]
        accepted = sum(1 for res in results if res["action"] == "ACCEPT")
        labelled = [(r, res) for r, res in zip(records, results) if r["life"] is not None]
        wrong_accepts = sum(
            1 for r, res in labelled if res["action"] == "ACCEPT" and r["life"] < min_life
        )
        bad_total = sum(1 for r, _ in labelled if r["life"] < min_life)
        bad_refused = sum(
            1 for r, res in labelled if r["life"] < min_life and res["action"] != "ACCEPT"
        )
        good_total = sum(1 for r, _ in labelled if r["life"] >= min_life)
        good_refused = sum(
            1 for r, res in labelled if r["life"] >= min_life and res["action"] != "ACCEPT"
        )
        signal_failures = sum(1 for res in results if not res["checks"]["signalOk"])
        familiarity_flags = sum(1 for res in results if not res["checks"]["familiarOk"])
        total_saved = sum(res["savedCycles"] for res in results)
        return {
            "group": group,
            "minLife": float(min_life),
            "count": len(records),
            "labelledCount": len(labelled),
            "accepted": accepted,
            "referred": len(records) - accepted,
            "wrongAccepts": wrong_accepts,
            "badTotal": bad_total,
            "badRefused": bad_refused,
            "goodTotal": good_total,
            "goodRefused": good_refused,
            "signalFailures": signal_failures,
            "familiarityFlags": familiarity_flags,
            "savedPerAccepted": max(0, int(round(min_life - 50))) if accepted else 0,
            "meanSavedPerCell": round(total_saved / len(records), 1),
        }


def parse_csv_record(csv_text, cell_id="Uploaded-Cell"):
    """Parse a cycler CSV export containing cycles 10 and 50 into an engine record."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing headers")
    cols = {name.strip().lower(): name for name in reader.fieldnames if name}

    def pick(*aliases):
        for a in aliases:
            if a in cols:
                return cols[a]
        return None

    c_col = pick("cycle", "cycle_index", "cycle_number")
    t_col = pick("time_s", "t", "time", "elapsed_s")
    i_col = pick("current_a", "i", "current")
    v_col = pick("voltage_v", "v", "voltage")
    if not all((c_col, t_col, i_col, v_col)):
        raise ValueError(
            "CSV must include cycle, time_s, current_a, and voltage_v columns"
        )

    grouped = {"10": {"t": [], "I": [], "V": []}, "50": {"t": [], "I": [], "V": []}}
    for row in reader:
        try:
            ck = str(int(float(row[c_col])))
        except (TypeError, ValueError):
            continue
        if ck not in grouped:
            continue
        try:
            grouped[ck]["t"].append(float(row[t_col]))
            grouped[ck]["I"].append(float(row[i_col]))
            grouped[ck]["V"].append(float(row[v_col]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid numeric reading in cycle {ck}") from exc

    for ck in ("10", "50"):
        if len(grouped[ck]["t"]) < 10:
            raise ValueError(f"CSV must contain at least 10 samples for cycle {ck}")

    return {
        "id": cell_id,
        "dataset": "CSV",
        "batch": 0,
        "role": "uploaded",
        "life": None,
        "source": "Uploaded CSV",
        "cycles": grouped,
    }


def record_to_csv(record, fault="clean", magnitude=0):
    """Serialize cycles 10 and 50 of a record to cycler CSV format."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["cycle", "time_s", "current_a", "voltage_v"])
    for ck in (10, 50):
        digest = hashlib.sha256(f"{record['id']}:{ck}".encode()).digest()
        trace = sensor(
            record["cycles"][str(ck)],
            fault,
            magnitude,
            int.from_bytes(digest[:4], "little"),
        )
        for t_val, i_val, v_val in zip(trace["t"], trace["I"], trace["V"]):
            writer.writerow([ck, round(float(t_val), 4), round(float(i_val), 5), round(float(v_val), 5)])
    return buf.getvalue()
