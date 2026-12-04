import io
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from memtest.analysis import (CELL_HEIGHT, CELL_WIDTH, LEFT, TOP, analyze_png, classify, read_screen)
from memtest.font import GLYPHS

SCREENSHOTS = Path(__file__).parent.parent / 'screenshots'
GREY, GREEN, RED = (150, 150, 150), (0, 150, 0), (150, 0, 0)
TITLE = (0, 0, 'PassMark MemTest86 V11.6 Pro', GREY)


def draw(*texts, banner=None):
    """A console image with (row, column, text, colour) entries in MemTest86's font."""
    image = Image.new('RGB', (1024, 768))
    pen = ImageDraw.Draw(image)
    if banner:
        pen.rectangle((200, 520, 450, 580), fill=banner)
    for row, column, text, colour in texts:
        for offset, character in enumerate(text):
            if character == ' ':
                continue
            x, y = LEFT + (column + offset) * CELL_WIDTH, TOP + row * CELL_HEIGHT
            for dy, bits in enumerate(bytes.fromhex(GLYPHS[character])):
                for dx in range(CELL_WIDTH):
                    if bits & 0x80 >> dx:
                        image.putpixel((x + dx, y + dy), colour)
    data = io.BytesIO()
    image.save(data, format='PNG')
    return data.getvalue()


class StateTests(unittest.TestCase):
    def test_supplied_screenshots(self):
        running, passed = 'running_no_errors', 'finished_successfully'
        cases = [
            ('memtest-running-28-percent.png', running, 28),
            ('memtest-running-50-percent.png', running, 50),
            ('memtest-running-64-percent.png', running, 64),
            ('memtest-running-71-percent-sleeping.png', running, 71),
            ('memtest-running-92-percent-test-5.png', running, 92),
            ('memtest-running-92-percent-test-93.png', running, 92),
            ('memtest-passed-v11.6.png', passed, 100),
        ]
        self.assertEqual({name for name, *_ in cases}, {p.name for p in SCREENSHOTS.glob('*.png')})
        for name, expected, percent in cases:
            with self.subTest(name=name):
                result = analyze_png((SCREENSHOTS / name).read_bytes())
                self.assertEqual((result.state, result.pass_percent, result.error_count), (expected, percent, 0))

    def test_screen_text_is_read_exactly(self):
        with Image.open(SCREENSHOTS / 'memtest-running-64-percent.png') as image:
            lines = read_screen(image.convert('RGB'))[0].split('\n')
        self.assertEqual(lines[0], 'PassMark MemTest86 V11.6 Pro  Intel Xeon E5-2650 v3 @ 2.30GHz')
        self.assertEqual(lines[3], 'L2 Cache: 256 KB  39.2 GB/s | Test 9 [Modulo 20, random pattern]')
        self.assertEqual(lines[5], 'Memory: 31.8 GB    8923 MB/s| Pattern   : 0xB4FECB9A         RAM Temp : N/A')
        self.assertEqual(lines[11], 'Time:     0:31:31   AddrMode: 64-bit     Pass: 1 / 1           Errors:    0')

    def test_error_counter(self):
        result = analyze_png(draw(TITLE, (1, 30, 'Pass    42%', GREEN), (11, 62, 'Errors:   17', GREY)))
        self.assertEqual((result.state, result.pass_percent, result.error_count), ('running_errors', 42, 17))

    def test_red_error_message_overrides_zero_counter(self):
        result = analyze_png(draw(TITLE, (1, 30, 'Pass    58%', GREEN), (11, 62, 'Errors:    0', GREY),
                                  (13, 1, 'ECC Errors Detected', RED)))
        self.assertEqual((result.state, result.pass_percent), ('running_errors', 58))

    def test_failed_completion(self):
        result = analyze_png(draw(TITLE, (1, 30, 'Pass   100%', GREEN), (11, 63, 'rrors:    3', GREY),
                                  (16, 16, 'Test complete, press any key to display summary', RED), banner=RED))
        self.assertEqual((result.state, result.pass_percent, result.error_count), ('finished_failed', 100, 3))

    def test_unreadable_values_are_not_guessed(self):
        image = Image.open(io.BytesIO(draw(TITLE, (1, 30, 'Pass    42%', GREEN), (11, 62, 'Errors:    0', GREY))))
        # Damage the single digit of the error counter.
        image.putpixel((LEFT + 73 * CELL_WIDTH + 1, TOP + 11 * CELL_HEIGHT + 1), GREY)
        data = io.BytesIO()
        image.save(data, format='PNG')
        result = analyze_png(data.getvalue())
        self.assertEqual((result.state, result.error_count), ('unknown', None))

    def test_completed_and_unrelated_screens(self):
        self.assertEqual(classify('MemTest86 test complete FAIL').state, 'finished_failed')
        self.assertEqual(classify('MemTest86 test complete').state, 'unknown')
        self.assertEqual(classify('unrelated screen Pass 50% Errors: 0').state, 'unknown')
        self.assertEqual(analyze_png(draw()).state, 'unknown')


if __name__ == '__main__':
    unittest.main()
