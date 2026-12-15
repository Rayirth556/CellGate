import copy
import json
import unittest
from pathlib import Path
import numpy as np
from engine import (
    sensor,
    discharge,
    features,
    BatteryEngine,
    parse_csv_record,
    record_to_csv,
)
from scripts.cycler_stream import stream_cell


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads(next(Path("data/cells").glob("*.json")).read_text())
        cls.trace = cls.record["cycles"]["20"]

    def test_zero_fault_identity(self):
        reference = features(self.record, 20)[0]
        for fault in ("offset", "noise", "gain", "dropout"):
            np.testing.assert_array_equal(
                features(self.record, 20, fault, 0)[0], reference
            )

    def test_physical_fault_magnitudes(self):
        changed = sensor(self.trace, "offset", 5)
        np.testing.assert_allclose(changed["V"] - self.trace["V"], 0.005, atol=1e-12)
        original = discharge(self.trace)[0][-1]
        gain = discharge(sensor(self.trace, "gain", 1))[0][-1]
        self.assertAlmostEqual(gain / original, 1.01, places=10)

    def test_noise_reproducibility_and_gap_detection(self):
        np.testing.assert_array_equal(
            sensor(self.trace, "noise", 5)["V"], sensor(self.trace, "noise", 5)["V"]
        )
        gap = discharge(sensor(self.trace, "dropout", 10))[2]
        self.assertTrue(gap["bad"])

    def test_lifetime_is_hidden_from_features(self):
        changed = copy.deepcopy(self.record)
        changed["life"] = 99999
        changed["cycles"]["50"]["V"] = [0] * len(changed["cycles"]["50"]["V"])
        np.testing.assert_array_equal(
            features(changed, 20)[0], features(self.record, 20)[0]
        )

    def test_shared_tolerance_and_unclipped_uncertainty(self):
        engine = BatteryEngine()
        record = engine.test[0]
        for n in (20, 50):
            result = engine.evaluate(record, n, width_limit=900)
            self.assertEqual(result["widthLimit"], 900)
            self.assertAlmostEqual(result["width"], 2 * engine.models[n]["q"])
        model = engine.models[50]["model"]
        model.coef_[:] = 0
        model.intercept_ = 10
        clipped = engine.evaluate(record, 50, width_limit=200)
        self.assertEqual(clipped["low"], 0)
        self.assertLess(clipped["high"] - clipped["low"], clipped["width"])
        self.assertEqual(clipped["action"], "Full test")
        strict = engine.evaluate(record, 20, width_limit=200)
        self.assertEqual(strict["action"], "Full test")
        self.assertFalse(engine.testing_supported(200))
        # Evaluation labels must not influence model selection or calibration.
        original = engine.estimate(record, 50)
        changed = copy.deepcopy(record)
        changed["life"] = 1
        self.assertEqual(original, engine.estimate(changed, 50))

    def test_evaluation_splits_and_accounting(self):
        engine = BatteryEngine()
        parts = [set(v) for v in engine.split.values()]
        self.assertEqual(sum(map(len, parts)), len(set.union(*parts)))
        for record in engine.test:
            if record["dataset"] == "MATR":
                self.assertEqual(record["batch"], 3)
        score = engine.scorecard("MATR", "clean", 0)
        for row in score["rows"]:
            self.assertEqual(row["accepted"] + row["referred"], score["count"])
        self.assertEqual(score["rows"][2]["meanCycles"], score["rows"][3]["meanCycles"])
        record = engine.test[0]
        expected = engine.evaluate(record, 20)
        changed = copy.deepcopy(record)
        changed["life"] = 99999
        self.assertEqual(expected, engine.evaluate(changed, 20))

    def test_gate_csv_and_stream_pipeline(self):
        engine = BatteryEngine()
        record = engine.all_by_id["b3c7"]
        res = engine.evaluate_gate(record, min_life=600)
        self.assertEqual(res["action"], "ACCEPT")
        self.assertEqual(res["savedCycles"], 550)
        self.assertTrue(res["checks"]["signalOk"])
        self.assertTrue(len(res["curves"]["c10"]) > 10)
        self.assertTrue(len(res["curves"]["c50"]) > 10)

        csv_text = record_to_csv(record)
        parsed = parse_csv_record(csv_text, cell_id="b3c7_csv")
        csv_res = engine.evaluate_gate(parsed, min_life=600)
        self.assertAlmostEqual(csv_res["prediction"], res["prediction"], delta=0.5)
        self.assertEqual(csv_res["action"], res["action"])

        pkts = list(stream_cell(record, fault="dropout", magnitude=5, chunk_size=100, delay_s=0))
        self.assertEqual(pkts[0]["event"], "header")
        self.assertEqual(pkts[-1]["event"], "complete")
        dropped = engine.evaluate_gate(record, min_life=600, fault="dropout", magnitude=5)
        self.assertEqual(dropped["action"], "FULL TEST")
        self.assertFalse(dropped["checks"]["gapOk"])

    def test_gate_handles_mild_noise_in_recorded_and_uploaded_traces(self):
        engine = BatteryEngine()
        record = engine.all_by_id["b3c7"]
        noisy = engine.evaluate_gate(record, min_life=600, fault="noise", magnitude=5)
        self.assertTrue(noisy["checks"]["familiarOk"])
        self.assertEqual(noisy["action"], "ACCEPT")

        # An uploaded file carries only the measured values, without a fault flag.
        csv_text = record_to_csv(record, fault="noise", magnitude=5)
        uploaded = engine.evaluate_gate(parse_csv_record(csv_text), min_life=600)
        self.assertEqual(uploaded["action"], noisy["action"])
        self.assertAlmostEqual(uploaded["prediction"], noisy["prediction"], delta=1)

    def test_gate_per_cycle_signal_and_scorecard(self):
        engine = BatteryEngine()
        record = copy.deepcopy(engine.all_by_id["b3c7"])
        # Truncate cycle 10 discharge voltage above 2.9 V while cycle 50 stays complete
        c10 = record["cycles"]["10"]
        keep = [
            idx
            for idx, (i_val, v_val) in enumerate(zip(c10["I"], c10["V"]))
            if not (i_val < -0.1 and v_val < 3.05)
        ]
        for ch in ("t", "I", "V"):
            c10[ch] = [c10[ch][idx] for idx in keep]
        truncated = engine.evaluate_gate(record, min_life=600)
        self.assertFalse(truncated["checks"]["voltageOk"])
        self.assertFalse(truncated["checks"]["signalOk"])
        self.assertEqual(truncated["action"], "FULL TEST")
        self.assertEqual(truncated["savedCycles"], 0)

        for group, expected_n in (("B3", 43), ("B4", 45)):
            sc = engine.gate_scorecard(group, min_life=600)
            self.assertEqual(sc["count"], expected_n)
            self.assertEqual(sc["accepted"] + sc["referred"], expected_n)
            self.assertEqual(sc["wrongAccepts"], 0)


if __name__ == "__main__":
    unittest.main()
