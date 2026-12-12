import unittest

from server import parse_measurement_text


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


if __name__ == "__main__":
    unittest.main()
