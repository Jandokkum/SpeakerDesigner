import unittest
import io
import zipfile
import json
import threading
import urllib.parse
import urllib.request
import urllib.error
from unittest.mock import patch

import server as backend
from server import parse_measurement_text, parse_measurement_zip, _model_token_matches, _clean_search_result


class MeasurementParserTests(unittest.TestCase):
    def test_valid_frd_preserves_source_points(self):
        raw = b"100 80 0\n200 81 1\n400 82 2\n800 83 3\n1600 84 4\n"
        result = parse_measurement_text(raw, "woofer.frd")
        self.assertEqual(result["format_hint"], "FRD")
        self.assertEqual(result["point_count"], 5)
        self.assertEqual(result["rows"][0]["values"], [100.0, 80.0, 0.0])

    def test_valid_zma(self):
        raw = b"100 8.0 0\n200 8.1 1\n400 8.2 2\n800 8.3 3\n1600 8.4 4\n"
        self.assertEqual(parse_measurement_text(raw, "woofer.zma")["point_count"], 5)

    def test_semicolon_decimal_comma(self):
        raw = ("100,0;8,0;0,0\n200,0;8,1;1,0\n400,0;8,2;2,0\n"
               "800,0;8,3;3,0\n1600,0;8,4;4,0\n").encode()
        result = parse_measurement_text(raw, "woofer.zma")
        self.assertEqual(result["rows"][0]["values"], [100.0, 8.0, 0.0])

    def test_rejects_wrong_extension(self):
        with self.assertRaises(ValueError):
            parse_measurement_text(b"100 80\n200 81\n400 82\n800 83\n1600 84\n", "woofer.txt")

    def test_rejects_non_increasing_frequency(self):
        raw = b"100 80\n200 81\n200 82\n800 83\n1600 84\n"
        with self.assertRaises(ValueError):
            parse_measurement_text(raw, "woofer.frd")

    def test_rejects_non_positive_impedance(self):
        raw = b"100 8 0\n200 8 0\n400 0 0\n800 8 0\n1600 8 0\n"
        with self.assertRaises(ValueError):
            parse_measurement_text(raw, "woofer.zma")

    def test_rejects_wrong_column_count(self):
        raw = b"100 80 0 1\n200 81 1 1\n400 82 2 1\n800 83 3 1\n1600 84 4 1\n"
        with self.assertRaises(ValueError):
            parse_measurement_text(raw, "woofer.frd")


class MeasurementZipTests(unittest.TestCase):
    def make_zip(self, members):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in members:
                archive.writestr(name, payload)
        return stream.getvalue()

    def test_mixed_archive_keeps_valid_files_and_reports_invalid(self):
        frd = b"100 80\n200 81\n400 82\n800 83\n1600 84\n"
        zma = b"100 8 0\n200 8.1 1\n400 8.2 2\n800 8.3 3\n1600 8.4 4\n"
        invalid = b"100 80\n200 81\n200 82\n800 83\n1600 84\n"
        result = parse_measurement_zip(self.make_zip([
            ("woofer.frd", frd), ("woofer.zma", zma), ("broken.frd", invalid)
        ]))
        self.assertEqual(result["archive_summary"], {
            "candidate_count": 3, "imported_count": 2, "rejected_count": 1
        })
        self.assertEqual({item["format"] for item in result["files"]}, {"FRD", "ZMA"})
        self.assertEqual(result["rejected_files"][0]["name"], "broken.frd")

    def test_all_invalid_archive_reports_rejections(self):
        result = parse_measurement_zip(self.make_zip([
            ("broken.frd", b"100 80\n200 81\n")
        ]))
        self.assertEqual(result["archive_summary"]["imported_count"], 0)
        self.assertEqual(result["archive_summary"]["rejected_count"], 1)

    def test_archive_without_measurements_is_rejected(self):
        data = self.make_zip([("readme.txt", b"not measurement data")])
        with self.assertRaisesRegex(ValueError, "geen FRD- of ZMA"):
            parse_measurement_zip(data)

    def test_corrupt_archive_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "beschadigd of ongeldig"):
            parse_measurement_zip(b"not a zip archive")

    def test_duplicate_member_names_are_rejected_without_ambiguity(self):
        frd = b"100 80\n200 81\n400 82\n800 83\n1600 84\n"
        data = self.make_zip([("same.frd", frd), ("same.frd", frd)])
        result = parse_measurement_zip(data)
        self.assertEqual(result["archive_summary"]["imported_count"], 0)
        self.assertEqual(result["archive_summary"]["rejected_count"], 2)


class MeasurementSearchMatchTests(unittest.TestCase):
    def test_exact_model_token_matches(self):
        self.assertTrue(_model_token_matches("SEAS P14RC H395-08 measurements", "p14rc"))
        self.assertTrue(_model_token_matches("SEAS P14 RC H395", "p14rc"))
        self.assertTrue(_model_token_matches("A26-RE4 response data", "a26re4"))

    def test_model_token_does_not_match_as_substring(self):
        self.assertFalse(_model_token_matches("P14RC2 loudspeaker", "p14rc"))
        self.assertFalse(_model_token_matches("A26RE40 datasheet", "a26re4"))

    def test_search_result_is_unverified_without_exact_model_match(self):
        results = []
        _clean_search_result(
            "P14RC2 measurement FRD",
            "https://example.org/P14RC2.frd",
            "Frequency response data",
            set(), results, ["p14rc"]
        )
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["model_match"])
        self.assertEqual(results[0]["confidence"], "unverified_candidate")

    def test_spaced_model_identifier_is_confirmed(self):
        results = []
        _clean_search_result(
            "SEAS P14 RC measured response",
            "https://example.org/seas-measurements",
            "Frequency response",
            set(), results, ["p14rc"]
        )
        self.assertTrue(results[0]["model_match"])
        self.assertEqual(results[0]["matched_model_tokens"], ["p14rc"])


class MeasurementHttpApiTests(unittest.TestCase):
    def setUp(self):
        self.httpd = backend.Server(("127.0.0.1", 0), backend.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.httpd.server_address[1])

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def request_measurement(self, source_url, payload, content_type="text/plain"):
        with patch.object(backend, "validate_public_url", return_value=None), \
             patch.object(backend, "fetch_url", return_value=(content_type, payload)):
            url = self.base + "/api/measurement-fetch?url=" + urllib.parse.quote(source_url, safe="")
            try:
                response = urllib.request.urlopen(url, timeout=3)
                return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_http_api_returns_valid_frd_rows_and_source(self):
        payload = b"100 80 0\\n200 81 1\\n400 82 2\\n800 83 3\\n1600 84 4\\n"
        status, result = self.request_measurement("https://example.org/woofer.frd", payload)
        self.assertEqual(status, 200)
        self.assertEqual(result["format_hint"], "FRD")
        self.assertEqual(result["point_count"], 5)
        self.assertEqual(result["rows"][0]["values"], [100.0, 80.0, 0.0])
        self.assertEqual(result["source_url"], "https://example.org/woofer.frd")

    def test_http_api_returns_valid_zma_rows(self):
        payload = b"100 8 0\\n200 8.1 1\\n400 8.2 2\\n800 8.3 3\\n1600 8.4 4\\n"
        status, result = self.request_measurement("https://example.org/woofer.zma", payload)
        self.assertEqual(status, 200)
        self.assertEqual(result["format_hint"], "ZMA")
        self.assertEqual(result["rows"][0]["values"], [100.0, 8.0, 0.0])

    def test_http_api_returns_specific_validation_error(self):
        payload = b"100 80\\n200 81\\n200 82\\n800 83\\n1600 84\\n"
        status, result = self.request_measurement("https://example.org/broken.frd", payload)
        self.assertEqual(status, 422)
        self.assertIn("Frequenties moeten strikt oplopen", result["error"])
        self.assertEqual(result["validation"], "strict-v1")


if __name__ == "__main__":
    unittest.main()
