# MemTest86 screenshot examples

These images are examples used to test the screenshot analysis in `memtest/analysis.py`. The percentages below are **pass progress**, not the progress of the individual test.

| Image | MemTest86 | Expected state | Pass progress | What it shows |
| --- | --- | --- | --- | --- |
| [memtest-running-28-percent.png](memtest-running-28-percent.png) | 11.6 Pro | `running_no_errors` | 28% | Test 4, moving inversions. |
| [memtest-running-50-percent.png](memtest-running-50-percent.png) | 11.6 Pro | `running_no_errors` | 50% | Test 7, moving inversions. |
| [memtest-running-64-percent.png](memtest-running-64-percent.png) | 11.6 Pro | `running_no_errors` | 64% | Test 9, modulo 20. |
| [memtest-running-71-percent-sleeping.png](memtest-running-71-percent-sleeping.png) | 11.6 Pro | `running_no_errors` | 71% | Test 10 while sleeping. |
| [memtest-running-92-percent-test-5.png](memtest-running-92-percent-test-5.png) | 11.6 Pro | `running_no_errors` | 92% | Test 13 at 5%. |
| [memtest-running-92-percent-test-93.png](memtest-running-92-percent-test-93.png) | 11.6 Pro | `running_no_errors` | 92% | Test 13 at 93%. |
| [memtest-passed-v11.6.png](memtest-passed-v11.6.png) | 11.6 Pro | `finished_successfully` | 100% | The green PASS dialog. |

The error counter is zero in all of them; on the PASS dialogs it is partly covered but still readable. There is no screenshot of a test with errors or of a failed completion yet.

[memtest/font.py](../memtest/font.py) holds the console font as extracted from these images. Run the checks from the project root with `python3 -m unittest discover -s tests -v`.
