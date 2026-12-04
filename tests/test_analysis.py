import shutil
import unittest
from pathlib import Path

from memtest.analysis import analyze_png, classify


class StateTests(unittest.TestCase):
    def test_ecc_error_overrides_zero_counter(self):
        state = classify('MemTest86 Pass 58% Errors: 0', 'ECC Errors Test: 7', 58)
        self.assertEqual(state.state, 'running_errors')
        self.assertEqual(state.pass_percent, 58)

    def test_completed_failed_and_unknown(self):
        self.assertEqual(classify('MemTest86 test complete FAIL', percent=100).state, 'finished_failed')
        self.assertEqual(classify('MemTest86 test complete', percent=100).state, 'unknown')
        self.assertEqual(classify('unrelated screen Errors: 0', percent=50).state, 'unknown')

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract is not installed')
    def test_supplied_screenshots(self):
        cases = [
            ('memtest-running-91-percent.png', 'running_no_errors', 91),
            ('memtest-passed.png', 'finished_successfully', 100),
        ]
        for name, expected, percent in cases:
            with self.subTest(name=name):
                result = analyze_png((Path(__file__).parent.parent / 'screenshots' / name).read_bytes())
                self.assertEqual(result.state, expected)
                self.assertEqual(result.pass_percent, percent)


if __name__ == '__main__':
    unittest.main()
