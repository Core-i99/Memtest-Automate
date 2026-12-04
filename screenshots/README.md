# MemTest86 screenshot examples

These images are examples used to test the screenshot analysis in `memtest/analysis.py`. The percentages below are **pass progress**, not the progress of the individual test.

| Image | Expected state | What it shows |
| --- | --- | --- |
| [memtest-running-91-percent.png](memtest-running-91-percent.png) | `running_no_errors` | MemTest86 is running at 91% pass progress; the error counter is zero. |
| [memtest-passed.png](memtest-passed.png) | `finished_successfully` | The pass is at 100%, and the green PASS dialog says the test is complete. |

There is currently no screenshot of a running test with errors or of a failed completion. OCR and state detection can vary with the image, display resolution, and MemTest86 version; check the saved screenshot if the result is uncertain.

Run the image-based checks from the project root with `python3 -m unittest discover -s tests -v`. They require Tesseract OCR and its English language data.
