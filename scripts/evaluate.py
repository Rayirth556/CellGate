"""Save repeatable model splits, policy settings and sensor scenario results."""

import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import BatteryEngine


def main():
    engine = BatteryEngine()
    scenarios = [
        ("clean", 0),
        ("offset", 5),
        ("offset", -10),
        ("noise", 5),
        ("noise", 15),
        ("gain", 1),
        ("dropout", 5),
    ]
    report = {
        "split": engine.split,
        "modelSelection": engine.validation,
        "evaluationStatus": "Exploratory on previously inspected batch 3",
        "widthPolicies": {
            str(width): engine.scorecard("MATR", "clean", 0, width)
            for width in (500, 700, 900, 1200)
        },
        "policies": {
            str(n): {k: m[k] for k in ("q", "distance_limit", "width_limit")}
            for n, m in engine.models.items()
        },
        "records": {
            r["id"]: {"life": r["life"], "source": r["source"]} for r in engine.records
        },
        "dataHashes": {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for directory in ("data/cells", "data/hust")
            for p in sorted(Path(directory).glob("*.json"))
        },
        "scenarios": {},
    }
    for dataset in ("MATR", "HUST"):
        report["scenarios"][dataset] = {}
        for fault, magnitude in scenarios:
            report["scenarios"][dataset][f"{fault}:{magnitude}"] = engine.scorecard(
                dataset, fault, magnitude
            )
    Path("data/evaluation.json").write_text(
        json.dumps(report, indent=2, allow_nan=False)
    )

    gate_report = {
        "checkpoint": 50,
        "defaultMinLife": 600,
        "margin": round(float(engine.models[50]["q"]), 2),
        "distanceLimit": round(float(engine.models[50]["distance_limit"]), 2),
        "baselineAssumption": "minLife - 50 for accepted cells; 0 for full-test referrals",
        "minLifeSweep": {
            str(min_life): {
                group: engine.gate_scorecard(group, min_life=min_life, fault="clean", magnitude=0)
                for group in ("B3", "B4")
            }
            for min_life in (500, 600, 700, 800)
        },
        "scenarios": {
            group: {
                f"{fault}:{magnitude}": engine.gate_scorecard(
                    group, min_life=600, fault=fault, magnitude=magnitude
                )
                for fault, magnitude in scenarios
            }
            for group in ("B3", "B4", "HUST")
        },
    }
    Path("data/gate_evaluation.json").write_text(
        json.dumps(gate_report, indent=2, allow_nan=False)
    )
    print(
        json.dumps(
            {
                "legacyClean": {
                    dataset: results["clean:0"]
                    for dataset, results in report["scenarios"].items()
                },
                "gateClean600": {
                    group: results["clean:0"]
                    for group, results in gate_report["scenarios"].items()
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
