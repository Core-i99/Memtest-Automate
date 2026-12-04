"""Reading the MemTest86 console and conservative state classification.

MemTest86 draws text in a fixed bitmap font on a fixed character grid, and the
iLO delivers its pixels unaltered. Every character is therefore matched exactly
against the known glyphs; anything else reads as "?" instead of being guessed.
"""
import io
import re
from collections import Counter
from dataclasses import dataclass, asdict

from PIL import Image, ImageChops

from .font import GLYPHS

CELL_WIDTH, CELL_HEIGHT = 8, 19
COLUMNS, ROWS = 80, 25
# Top left corner of the grid on MemTest86's 1024x768 console.
LEFT, TOP = 10, 130

CHARACTERS = {bytes.fromhex(glyph): character for character, glyph in GLYPHS.items()}


@dataclass
class State:
    state: str
    pass_percent: int | None = None
    error_count: int | None = None
    reason: str = ''

    def as_dict(self):
        return asdict(self)


def is_red(colour):
    red, green, blue = colour
    return red - max(green, blue) > 55


def read_cell(data):
    """Return (character, drawn in red) for the RGB bytes of one grid cell."""
    pixels = [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]
    background = Counter(pixels).most_common(1)[0][0]
    ink = [sum(abs(a - b) for a, b in zip(pixel, background)) > 80 for pixel in pixels]
    if not any(ink):
        return ' ', False
    rows = bytes(sum(0x80 >> x for x in range(CELL_WIDTH) if ink[y * CELL_WIDTH + x])
                 for y in range(CELL_HEIGHT))
    foreground = Counter(pixel for pixel, drawn in zip(pixels, ink) if drawn).most_common(1)[0][0]
    return CHARACTERS.get(rows, '?'), is_red(foreground) or is_red(background)


def read_screen(image):
    """Return the screen as text, and the same grid holding only its red characters."""
    lines, red_lines = [], []
    for row in range(ROWS):
        line, red_line = [], []
        for column in range(COLUMNS):
            x, y = LEFT + column * CELL_WIDTH, TOP + row * CELL_HEIGHT
            character, red = read_cell(image.crop((x, y, x + CELL_WIDTH, y + CELL_HEIGHT)).tobytes())
            line.append(character)
            red_line.append(character if red else ' ')
        lines.append(''.join(line).rstrip())
        red_lines.append(''.join(red_line).rstrip())
    return '\n'.join(lines), '\n'.join(red_lines)


def colour_pixels(image, colour):
    """Count the pixels that are clearly red ('R') or green ('G')."""
    channel = image.getchannel(colour)
    other = [image.getchannel(c) for c in 'RGB' if c != colour]
    mask = ImageChops.subtract(channel, ImageChops.lighter(*other))
    return mask.point(lambda x: 255 if x > 55 else 0).histogram()[255]


def classify(text, red_text='', green_pixels=0, red_pixels=0, image_pixels=1):
    text = text.lower()
    red_text = red_text.lower()
    complete = bool(re.search(r'test\s+complete(?:d)?\b', text))
    # Completion overlays may hide the title, but an explicit completion is still useful.
    if 'memtest86' not in text and not complete:
        return State('unknown', reason='MemTest86 screen not identified')
    progress = re.search(r'\bpass +(\d{1,3})%', text)
    percent = int(progress.group(1)) if progress and int(progress.group(1)) <= 100 else None
    # The result banner covers the first letter of "Errors". A number that runs
    # into an unreadable character is not trusted.
    counters = re.findall(r'(?<![a-z])e?rrors *: *(\d+)(?![\d?])', text)
    count = max(map(int, counters)) if counters else None
    error_message = bool(re.search(r'\b(?:ecc\s*)?errors?\b', red_text))
    has_errors = error_message or (count is not None and count > 0)
    failed_word = bool(re.search(r'\b(?:fail(?:ed)?|failure)\b', text + ' ' + red_text))
    if complete:
        if failed_word or has_errors:
            return State('finished_failed', percent, count, 'Completion and error/failure evidence detected')
        # Completion dialogs show large solid green PASS or red FAIL letters.
        if green_pixels > image_pixels * .004 and green_pixels > red_pixels * 3:
            return State('finished_successfully', percent, count, 'Completion text and green result banner detected')
        if red_pixels > image_pixels * .004 and red_pixels > green_pixels * 3:
            return State('finished_failed', percent, count, 'Completion text and red result banner detected')
        return State('unknown', percent, count, 'Test complete, but result could not be established')
    if has_errors:
        return State('running_errors', percent, count, 'Error counter or red error message detected')
    if count == 0 and percent is not None:
        return State('running_no_errors', percent, count, 'Zero error counter and pass progress detected')
    return State('unknown', percent, count, 'Could not read progress or error status')


def analyze_png(data):
    with Image.open(io.BytesIO(data)) as im:
        image = im.convert('RGB')
    text, red_text = read_screen(image)
    return classify(text, red_text, colour_pixels(image, 'G'), colour_pixels(image, 'R'),
                    image.width * image.height)
