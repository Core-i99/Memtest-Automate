# Memtest Automate

Run and record MemTest86 tests on a server through its HPE iLO 4. A web interface starts a test (optionally powering the server on first and off afterwards), follows it by reading screenshots of the remote console, and keeps a history of all tests with a screenshot every 15 minutes. No desktop, browser automation or Java is needed on the machine that runs it.

The server must boot MemTest86 by itself (for example from a USB stick or virtual media set as boot device). This tool does not change boot settings or send keystrokes.

## What you need

- Network access to the iLO HTTPS port (normally 443) and remote console port (normally 17990).
- An iLO 4 account with the **Remote Console** privilege and a license that allows the console.
- To power the server on or shut it down: the **Virtual Power and Reset** privilege as well, and iLO firmware with the Redfish API (2.30 or newer). Without it everything else works.

## Using the web interface

- **Start a test**: optionally enter a label and a description. **Power on before testing** and **Shut down after completion** are both ticked by default. The first switches the server on through iLO if it is off; if it is already on, nothing is sent. If power on fails, for example because the account lacks the privilege, the test ends with status *Error* and says why.
- **Shut down after completion** cuts the power through iLO once the test has passed or failed, after the final screenshot is stored. It works like holding the power button, because MemTest86 has no operating system to shut down gracefully. Anything MemTest86 has not yet written to its USB drive, such as a report that waits for a key press, is lost. If the command fails, the test keeps its result and shows why.
- **Tests** lists the running test and all earlier ones. Click one to see its details, screenshots and log.
- A running test shows countdowns to the next refresh of the live view and to the next interval screenshot. **History** opens a timeline of what happened when, including each screenshot (expand a row to see it) and the Home Assistant notification.
- **Edit details** changes the label and description (up to 100 and 4000 characters) of any test, running or finished.
- **Stop test** stops monitoring only; the server keeps running, also if shutdown was ticked.
- **Delete** removes a finished test and its screenshots.

Only one test runs at a time. The console is read every 30 seconds to update progress and the live image. A screenshot is kept at the first capture, then every 15 minutes, when errors first appear, and when the test finishes or is stopped. A test ends by itself when MemTest86 shows that it passed or failed. If the console already shows a finished MemTest86 screen when you start, that result is recorded straight away.

A running test continues after the application or container restarts. A power-on request is never repeated after a restart. A shutdown option stays with the test and is carried out when it finishes.

> The web interface has no login. Anyone who can reach the port can view screenshots, start, stop and delete tests, and power the server on or off. Keep it on a trusted network.

## Docker

Set `ILO_HOST`, `ILO_USER` and `ILO_PASSWORD` as environment variables or in a `.env` file next to `compose.yaml`; see [.env.example](.env.example) for the optional settings. In `.env`, put values containing `$` in single quotes. Set `ILO_INSECURE=true` for a self-signed iLO certificate on a trusted network.

```sh
mkdir -p captures
docker compose up -d --build
```

Open <http://127.0.0.1:8765/>, or `http://<computer-address>:8765/` from another computer. History and screenshots are stored in `captures/`. The container runs as user and group 1000, which must be able to write there; change `user` in `compose.yaml` if yours differ.

GitHub Actions builds, tests and publishes the image to `ghcr.io/core-i99/memtest-automate` on every push. `latest` follows the default branch. To use it instead of building locally:

```sh
docker compose pull
docker compose up -d --no-build
```

### Upgrading from the earlier monitor

Monitoring no longer starts with the container: start tests in the web interface. If your own compose file sets `command:` with `web_server.py`, remove that line. Screenshots and `results.jsonl` from the earlier version stay in `captures/` but are not shown in the history.

## Running without Docker

Python 3.10 or newer is required.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && chmod 600 .env   # then edit .env
./run.sh
```

The server listens only on localhost unless you pass `--bind 0.0.0.0`; `--port` changes the port. To only save one console screenshot:

```sh
python3 -m memtest screenshot --output screenshot.png
```

## Home Assistant notification

Optional. Create a Home Assistant automation with a [webhook trigger](https://www.home-assistant.io/triggers/webhook/) and set `HOME_ASSISTANT_WEBHOOK_URL` to its URL; treat it as a secret. When a test passes or fails, a JSON POST is sent:

```json
{"event":"memtest_finished","event_id":"...","test_id":3,"timestamp":"2026-11-28T19:00:00+00:00","state":"finished_successfully","pass_percent":100,"error_count":0,"reason":"Completion text and green result banner detected"}
```

In the automation the data is available as `trigger.json`. Failed deliveries are retried every minute, also after a restart. Delivery is at least once, so use `event_id` to deduplicate if needed. Stopped tests send nothing.

## Accuracy and limitations

The screen is not read with general OCR: each character is matched pixel for pixel against MemTest86's console font, on the character grid of its 1024x768 console. A character that does not match reads as unknown and is never guessed. Other resolutions, fonts or languages show as **Screen not recognised**. `Pass progress` is the progress of the current pass. An ECC error message counts as an error even when the error counter is zero. The [example screenshots](screenshots/README.md) come from MemTest86 Pro 11.6 and cover running without errors and successful completion; errors and a failed completion have only been tested with generated screens.

A powered-off server, missing console license, busy console or incompatible firmware prevents capture; the test shows the reason and keeps retrying until you stop it. The tool does not seize another console session. Set `ILO_SHARE_CONSOLE=true` to request a shared session when one is active.

## Development

Run `python3 -m unittest discover -s tests -v`. No test contacts a real iLO.

| Path | Contents |
| --- | --- |
| `memtest/console.py` | Remote console connection and screenshot |
| `memtest/power.py` | Power state, power on and power off through Redfish |
| `memtest/analysis.py` | Reading the console text and MemTest86 state detection |
| `memtest/font.py` | Glyphs of the console font |
| `memtest/runner.py` | Test lifecycle and the screenshot schedule |
| `memtest/store.py` | SQLite history and screenshot files |
| `memtest/web.py`, `memtest/static/` | Web interface and JSON API |

The included DVC decoder and PNG encoder are from [pedrotei/ilo-console](https://github.com/pedrotei/ilo-console), copyright Pedro Teixeira, under the MIT license in [ilo4/LICENSE](memtest/ilo4/LICENSE). The iLO 4 connection protocol was informed by [mildsunrise/ilo-protocol](https://github.com/mildsunrise/ilo-protocol).
