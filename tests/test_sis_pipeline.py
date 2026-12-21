"""Offline unit tests for sis_pipeline (stdlib unittest)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sis_pipeline


class TestSisPipeline(unittest.TestCase):
    def test_build_opts_keys(self):
        opts = sis_pipeline.build_opts("21", "Term 1 Report Card", "B", None, 2,
                                       {"9A": []}, "html", "logs", "https://example/x")
        self.assertEqual(set(opts),
                         {"term", "title", "rtype", "scope", "html_dir", "shot_dir",
                          "report_card_url", "workers", "known_rosters"})

    def test_finish_run_verdicts(self):
        said = []
        logged = []
        with tempfile.TemporaryDirectory() as td:
            result_path = os.path.join(td, "bulk_result.json")
            targets = [("9A", "601"), ("9B", "602")]
            results = {
                "9A": {"cid": "601", "label": "9A", "file": "9A_Term 1.html", "status": "OK"},
                "9B": {"cid": "602", "label": "9B", "file": "9B_Term 1.html", "status": "OK"},
            }
            saved = ["a.html", "b.html"]

            def export_fn(files, log=print, progress=None):
                if progress:
                    for i, f in enumerate(files, 1):
                        progress(i, len(files), os.path.basename(f), True)
                return ({"9A_Term 1.html": {"status": "OK", "pdf": "9A_Term 1.pdf"},
                         "9B_Term 1.html": {"status": "OK", "pdf": "9B_Term 1.pdf"}}, 0)

            summary = sis_pipeline.finish_run(
                targets, results, saved, mode="class", students=None,
                html_dir=td, root=td, log=lambda *a: logged.append(" ".join(map(str, a))),
                say=lambda *a: said.append(" ".join(str(x) for x in a)),
                no_pdf=False, export_fn=export_fn, result_path=result_path)
            self.assertEqual(said, ["BULK_OK_CLASSES=2/2", "BULK_RESULT: ALL OK"])
            self.assertTrue(os.path.exists(result_path))
            with open(result_path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["9A"]["status"], "OK")
            self.assertEqual(data["9A"]["pdf"], "9A_Term 1.pdf")
            self.assertEqual(summary["n_ok"], 2)
            self.assertEqual(summary["n_targets"], 2)
            self.assertTrue(summary["pdf_ran"])
            self.assertEqual(summary["pdf_fail"], 0)

        said2 = []
        with tempfile.TemporaryDirectory() as td:
            result_path = os.path.join(td, "bulk_result.json")
            targets = [("9A", "601")]
            results = {"9A": {"cid": "601", "label": "9A", "file": "9A_Term 1.html", "status": "OK"}}
            summary = sis_pipeline.finish_run(
                targets, results, [], mode="student", students={},
                html_dir=td, root=td, log=lambda *a: None,
                say=lambda *a: said2.append(" ".join(str(x) for x in a)),
                no_pdf=True, result_path=result_path)
            self.assertFalse(any("SPLIT_CARDS" in s for s in said2))
            self.assertIn("BULK_OK_CLASSES=1/1", said2)
            self.assertIn("BULK_RESULT: ALL OK", said2)
            self.assertEqual(said2, ["BULK_OK_CLASSES=1/1", "BULK_RESULT: ALL OK"])
            self.assertFalse(summary["pdf_ran"])


if __name__ == "__main__":
    unittest.main()
