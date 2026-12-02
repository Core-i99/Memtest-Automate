"""OCR and conservative MemTest86 state classification."""
import csv
import io
import re
import subprocess
from dataclasses import dataclass, asdict

from PIL import Image, ImageEnhance, ImageOps


@dataclass
class State:
    state: str
    pass_percent: int | None = None
    error_count: int | None = None
    reason: str = ''

    def as_dict(self):
        return asdict(self)


def ocr(image, psm=6, tsv=False, whitelist=None):
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    command = ['tesseract', 'stdin', 'stdout', '--psm', str(psm)]
    if whitelist:
        command += ['-c', f'tessedit_char_whitelist={whitelist}']
    if tsv:
        command.append('tsv')
    try:
        result = subprocess.run(command, input=buf.getvalue(), capture_output=True, timeout=30, check=True)
    except FileNotFoundError as exc:
        raise RuntimeError('Tesseract OCR is not installed or not on PATH') from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError('Tesseract OCR failed: ' + exc.stderr.decode(errors='replace').strip()) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Tesseract OCR timed out') from exc
    return result.stdout.decode('utf-8', errors='replace')


def colour_mask(image, colour):
    image = image.convert('RGB')
    channel = image.getchannel(colour)
    other = [image.getchannel(c) for c in 'RGB' if c != colour]
    # Pillow operations keep this fast even for full-size remote-console windows.
    from PIL import ImageChops
    mask = ImageChops.subtract(channel, ImageChops.lighter(*other))
    mask = mask.point(lambda x: 255 if x > 55 else 0)
    return ImageOps.invert(mask)


def find_progress(green):
    rows = list(csv.DictReader(io.StringIO(ocr(green, tsv=True)), delimiter='\t'))
    words = [r for r in rows if r['level'] == '5' and r['text'].strip()]
    for i, row in enumerate(words[:-1]):
        if row['text'].strip().lower() != 'pass':
            continue
        nxt = words[i + 1]
        if any(row[k] != nxt[k] for k in ('block_num', 'par_num', 'line_num')):
            continue
        x, y, w, h = (int(nxt[k]) for k in ('left', 'top', 'width', 'height'))
        if w <= 0 or h <= 0:
            continue
        crop = ImageOps.expand(green.crop((x, y, x + w, y + h)), border=20, fill='white')
        crop = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.NEAREST)
        text = ocr(crop, psm=8, whitelist='0123456789%').strip()
        explicit = re.fullmatch(r'(\d{1,3})%', text)
        if explicit and int(explicit.group(1)) <= 100:
            return int(explicit.group(1))
        text = nxt['text'].strip()
        # Tesseract often reads the pixel-font percent sign as 4 or 7.
        match = re.fullmatch(r'(\d{1,3})(?:%|4|7)', text)
        if match and int(match.group(1)) <= 100:
            return int(match.group(1))
    return None


def classify(text, red_text='', percent=None, green_pixels=0, red_pixels=0, image_pixels=1):
    text = text.lower()
    red_text = red_text.lower()
    if not re.search(r'mem\s*test\s*86|memtest[#8]6', text):
        # Completion overlays can hide the title, but an explicit completion is still useful.
        if not re.search(r'test\s+complete', text):
            return State('unknown', percent, reason='MemTest86 screen not identified')
    counter = re.search(r'\berrors\s*:\s*(\d+)\b', text)
    count = int(counter.group(1)) if counter else None
    error_message = bool(re.search(r'\b(?:ecc\s*)?errors?\b', red_text))
    has_errors = error_message or (count is not None and count > 0)
    complete = bool(re.search(r'test\s+complete(?:d)?\b', text))
    failed_word = bool(re.search(r'\b(?:fail(?:ed)?|failure)\b', text + ' ' + red_text))
    if complete:
        if failed_word or has_errors:
            return State('finished_failed', percent, count, 'Completion and error/failure evidence detected')
        # Completion dialogs contain large solid green PASS or red FAIL letters.
        # This is a fallback for pixelated banners that OCR cannot read.
        if green_pixels > image_pixels * .004 and green_pixels > red_pixels * 3:
            return State('finished_successfully', percent, count, 'Completion text and green result banner detected')
        if red_pixels > image_pixels * .004 and red_pixels > green_pixels * 3:
            return State('finished_failed', percent, count, 'Completion text and red result banner detected')
        return State('unknown', percent, count, 'Test complete, but result could not be established')
    if has_errors:
        return State('running_errors', percent, count, 'Error counter or red error message detected')
    if counter and count == 0 and percent is not None:
        return State('running_no_errors', percent, count, 'Zero error counter and pass progress detected')
    return State('unknown', percent, count, 'Could not reliably read progress or error status')


def analyze_png(data):
    with Image.open(io.BytesIO(data)) as im:
        image = im.convert('RGB')
    green = colour_mask(image, 'G')
    red = colour_mask(image, 'R')
    scale = 2
    def scaled(im):
        return im.resize((im.width * scale, im.height * scale), Image.Resampling.NEAREST)
    gray = ImageEnhance.Contrast(ImageOps.invert(ImageOps.grayscale(image))).enhance(2)
    text = ocr(scaled(gray)) + '\n' + ocr(scaled(green))
    red_text = ocr(scaled(red))
    percent = find_progress(scaled(green))
    return classify(text, red_text, percent, green.histogram()[0], red.histogram()[0], image.width * image.height)
