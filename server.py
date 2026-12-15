"""Local-only application server. Run .venv/bin/python server.py."""

from functools import lru_cache
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import urlparse, parse_qs
from engine import (
    BatteryEngine,
    FAULTS,
    LIMITS,
    parse_csv_record,
    record_to_csv,
)
from scripts.cycler_stream import stream_cell

engine = BatteryEngine()


@lru_cache(maxsize=128)
def score(dataset, fault, magnitude, width):
    return engine.scorecard(dataset, fault, magnitude, width)


class Handler(SimpleHTTPRequestHandler):
    def _send_json(self, code, data):
        payload = json.dumps(data, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/upload":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > 5 * 1024 * 1024:
                raise ValueError("Upload size must be under 5 MB")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            fault = body.get("fault", "clean")
            value = float(body.get("value", 0))
            min_life = float(body.get("min_life", 600))
            if fault not in FAULTS or not LIMITS[fault][0] <= value <= LIMITS[fault][1]:
                raise ValueError("Fault value outside supported range")
            filename = str(body.get("filename", "uploaded.csv"))
            cell_id = filename.rsplit(".", 1)[0] or "Uploaded-Cell"
            record = parse_csv_record(body["csv"], cell_id=cell_id)
            result = engine.evaluate_gate(record, min_life=min_life, fault=fault, magnitude=value)
            self._send_json(200, result)
        except (KeyError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self._send_json(400, {"error": str(error)})

    def do_GET(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            if parsed.path == "/legacy":
                self.path = "/legacy.html"
                return super().do_GET()
            if parsed.path not in (
                "/",
                "/index.html",
                "/cellgate.css",
                "/cellgate.js",
                "/legacy.html",
                "/app.js",
                "/style.css",
            ):
                self.send_error(404)
                return
            return super().do_GET()
        try:
            args = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            if parsed.path == "/api/catalog":
                result = {
                    "cells": [
                        {k: r[k] for k in ("id", "dataset", "batch")}
                        for r in engine.test
                    ],
                    "splits": {k: len(v) for k, v in engine.split.items()},
                    "hust": any(r["dataset"] == "HUST" for r in engine.test),
                }
            elif parsed.path == "/api/gate_catalog":
                result = {
                    "cells": engine.gate_catalog,
                    "limits": LIMITS,
                    "margin": round(float(engine.models[50]["q"]), 1),
                    "distanceLimit": round(float(engine.models[50]["distance_limit"]), 2),
                }
            elif parsed.path == "/api/reveal":
                record = engine.all_by_id[args["cell"]]
                result = {
                    "life": record["life"],
                    "source": record["source"],
                    "observedThrough": record.get("observedThrough"),
                    "dataset": record["dataset"],
                    "batch": record["batch"],
                }
            elif parsed.path == "/api/stream":
                cell_id = args["cell"]
                if cell_id not in engine.all_by_id:
                    raise ValueError("Unknown cell")
                fault = args.get("fault", "clean")
                value = float(args.get("value", 0))
                delay = min(0.1, max(0.0, float(args.get("delay", 0.02))))
                if fault not in FAULTS or not LIMITS[fault][0] <= value <= LIMITS[fault][1]:
                    raise ValueError("Fault value outside supported range")
                record = engine.all_by_id[cell_id]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                for pkt in stream_cell(record, fault=fault, magnitude=value, delay_s=delay):
                    line = f"data: {json.dumps(pkt)}\n\n".encode("utf-8")
                    self.wfile.write(line)
                    self.wfile.flush()
                return
            elif parsed.path == "/api/sample-csv":
                cell_id = args["cell"]
                if cell_id not in engine.all_by_id:
                    raise ValueError("Unknown cell")
                fault = args.get("fault", "clean")
                value = float(args.get("value", 0))
                if fault not in FAULTS or not LIMITS[fault][0] <= value <= LIMITS[fault][1]:
                    raise ValueError("Fault value outside supported range")
                csv_body = record_to_csv(engine.all_by_id[cell_id], fault=fault, magnitude=value).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{cell_id}_cycles_10_50.csv"',
                )
                self.send_header("Content-Length", str(len(csv_body)))
                self.end_headers()
                self.wfile.write(csv_body)
                return
            else:
                fault = args.get("fault", "clean")
                value = float(args.get("value", 0))
                width = float(args.get("width", 700))
                if not 200 <= width <= 2000:
                    raise ValueError(
                        "Width tolerance must be between 200 and 2000 cycles"
                    )
                if (
                    fault not in FAULTS
                    or not LIMITS[fault][0] <= value <= LIMITS[fault][1]
                ):
                    raise ValueError("Fault value outside supported range")
                if parsed.path == "/api/gate":
                    cell_id = args["cell"]
                    if cell_id not in engine.all_by_id:
                        raise ValueError("Unknown cell")
                    min_life = float(args.get("min_life", 600))
                    result = engine.evaluate_gate(
                        engine.all_by_id[cell_id],
                        min_life=min_life,
                        fault=fault,
                        magnitude=value,
                    )
                elif parsed.path == "/api/replay":
                    n = int(args.get("cycles", 20))
                    if n not in (20, 50) or args["cell"] not in {
                        r["id"] for r in engine.test
                    }:
                        raise ValueError("Unknown cell or observation point")
                    result = engine.replay(args["cell"], n, fault, value, width)
                elif parsed.path == "/api/score":
                    result = score(args.get("dataset", "MATR"), fault, value, width)
                else:
                    self.send_error(404)
                    return
            self._send_json(200, result)
        except (KeyError, ValueError, BrokenPipeError) as error:
            if isinstance(error, BrokenPipeError):
                return
            self._send_json(400, {"error": str(error)})


if __name__ == "__main__":
    print(
        f"Battery screening ready at http://localhost:8765 · {len(engine.test)} evaluation cells",
        flush=True,
    )
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
