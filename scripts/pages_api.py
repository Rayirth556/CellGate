"""Run the CellGate demo API inside the browser's Python worker."""

import json

from engine import BatteryEngine, FAULTS, LIMITS, parse_csv_record, record_to_csv
from scripts.cycler_stream import stream_cell

engine = BatteryEngine()


def dispatch(route, args):
    if route == "gate_catalog":
        model = engine.models[50]
        return {
            "cells": engine.gate_catalog,
            "limits": LIMITS,
            "margin": round(float(model["q"]), 1),
            "distanceLimit": round(float(model["distance_limit"]), 2),
        }

    if route == "upload":
        csv_text = args["csv"]
        if not csv_text or len(csv_text.encode("utf-8")) > 5 * 1024 * 1024:
            raise ValueError("Upload size must be under 5 MB")
        cell_id = args.get("filename", "uploaded.csv").rsplit(".", 1)[0]
        record = parse_csv_record(csv_text, cell_id=cell_id or "Uploaded-Cell")
    else:
        record = engine.all_by_id[args["cell"]]

    if route == "reveal":
        return {
            "life": record["life"],
            "source": record["source"],
            "observedThrough": record.get("observedThrough"),
            "dataset": record["dataset"],
            "batch": record["batch"],
        }

    fault = args.get("fault", "clean")
    value = float(args.get("value", 0))
    if fault not in FAULTS or not LIMITS[fault][0] <= value <= LIMITS[fault][1]:
        raise ValueError("Fault value outside supported range")
    if route in ("gate", "upload"):
        return engine.evaluate_gate(
            record, min_life=float(args.get("min_life", 600)),
            fault=fault, magnitude=value
        )
    if route == "stream":
        return list(stream_cell(record, fault=fault, magnitude=value, delay_s=0))
    if route == "sample-csv":
        return record_to_csv(record, fault=fault, magnitude=value)
    raise ValueError("Unknown CellGate operation")


def dispatch_json(route, arguments_json):
    try:
        return json.dumps({"data": dispatch(route, json.loads(arguments_json))}, allow_nan=False)
    except (KeyError, TypeError, ValueError) as error:
        return json.dumps({"error": str(error)})
