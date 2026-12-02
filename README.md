# iLO 4 console screenshots and MemTest86 monitoring

Capture a PNG from an HPE iLO 4 remote console or monitor MemTest86 with repeated captures and OCR. Python runs the capture directly; no desktop, browser, Java, or Node.js is required.

## Setup

You need Python 3.10 or newer, network access to the iLO HTTPS port (normally 443) and its remote console port (normally 17990), and an iLO account with Remote Console privilege and a suitable license.

From the project directory, install the Python packages:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

The monitor also needs Tesseract OCR and its English language data. For Debian or Ubuntu:

```sh
sudo apt install tesseract-ocr tesseract-ocr-eng
```

If you do not already have a `.env` file, create it and restrict access to it:

```sh
cp .env.example .env
chmod 600 .env
```

Edit `.env` and set `ILO_HOST`, `ILO_USER`, and `ILO_PASSWORD`. The file contains a password and is excluded from Git. Existing environment variables take precedence over `.env`; `--host` takes precedence over `ILO_HOST`.

HTTPS certificate verification is enabled by default. For an iLO using a self-signed certificate, configure Python's certificate trust store (for example with `SSL_CERT_FILE`), or add `--insecure` on a trusted management network. The remote console uses a separate TCP connection, and its encryption depends on iLO configuration.

## Take one screenshot

With the virtual environment activated and `.env` configured:

```sh
python3 screenshot.py --output screenshot.png
```

For a self-signed certificate, add `--insecure`. The output path is relative to your current directory. Use `--host` to override the configured iLO address and `python3 screenshot.py --help` to see all options.

The tool waits five seconds after receiving the first video block before saving. Increase `--wait` for slow connections and increase `--timeout` if needed. This delay does not guarantee that the whole screen has arrived. If an image is incomplete, increase the wait.

## Web interface

To start the web server and begin monitoring in one step, after completing the setup above, run `./run.sh`. Options such as `--port` and `--insecure` are passed through. Ctrl+C stops both.

After completing the setup above, start the web server from the project directory:

```sh
. .venv/bin/activate
python3 web_server.py
```

Open <http://127.0.0.1:8765/> on the same computer and click **Start monitoring**. The page shows the latest screenshot, OCR status and an approximate countdown to the next capture. The server uses `ILO_HOST`, `ILO_USER`, and `ILO_PASSWORD` from `.env`; it does not ask for them in the browser. Click **Stop** to stop the monitor. Stopping the web server with Ctrl+C also stops a monitor started by it. Only one monitor can use a capture directory at a time.

For a self-signed certificate, start the web server with `python3 web_server.py --insecure`, or set `ILO_INSECURE=true` in `.env`. By default the web interface listens only on localhost (the Docker setup differs, see below). `--port` changes its port. Keep the web server running while using the page.

Closing the browser does not stop the web server or the monitor. To run the web server in the background after closing the terminal, from the project directory:

```sh
mkdir -p captures
nohup .venv/bin/python -u web_server.py > captures/web-server.log 2>&1 < /dev/null &
echo $! > captures/web-server.pid
```

To stop that background server and any monitor it started, run `kill "$(cat captures/web-server.pid)"`. It does not automatically restart after a computer reboot; use a service manager if automatic startup is required.

## Docker

With Docker Compose (no virtual environment or local Tesseract is needed), set `ILO_HOST`, `ILO_USER` and `ILO_PASSWORD` as environment variables or in a `.env` file next to `compose.yaml`. `ILO_INSECURE` and `HOME_ASSISTANT_WEBHOOK_URL` are optional. Shell variables take precedence over `.env`. Then run:

```sh
mkdir -p captures
docker compose up -d --build
```

Open <http://127.0.0.1:8765/> on the same computer, or `http://<computer-address>:8765/` from another one. The web interface has no login: anyone who can reach the port can view screenshots and start or stop monitoring. Monitoring starts with the container. Stop `run.sh` or any other copy first, since they use the same port. Use `docker compose logs` for web server output, `captures/monitor.log` for monitor output and `docker compose down` to stop.

The container runs as user and group 1000, which must be able to write to `captures`; change `user` in `compose.yaml` if yours differ. Set `ILO_INSECURE=true` for a self-signed certificate. In `.env`, put values containing `$` in single quotes. After changing a value, run `docker compose up -d`. The container restarts after a reboot unless you stopped it, and starts monitoring again.

GitHub Actions builds, tests and publishes the image to `ghcr.io/core-i99/memtest-automate` on every push. `latest` follows the default branch. To use the published image instead of building locally:

```sh
docker compose pull
docker compose up -d --no-build
```

## Home Assistant completion notification

The webhook is optional. In Home Assistant, create an automation with a [webhook trigger](https://www.home-assistant.io/triggers/webhook/) and copy its URL. Add it to the project's `.env` file:

```dotenv
HOME_ASSISTANT_WEBHOOK_URL=http://homeassistant.local:8123/api/webhook/your-secret-webhook-id
```

Replace the URL with the one Home Assistant generated, and restart the web server or monitor so it reads the updated configuration. Treat the webhook URL as a secret. The monitor sends an HTTP POST with JSON when it detects a successful or failed completion. For example:

```json
{"event":"memtest_finished","event_id":"...","timestamp":"2026-11-28T19:00:00+00:00","state":"finished_successfully","pass_percent":100,"error_count":0,"reason":"Completion text and green result banner detected"}
```

In a Home Assistant webhook automation, the data is available as `trigger.json`. For example, a notification action could use `MemTest86: {{ trigger.json.state }}` as its message. Choose your own notification service or device in Home Assistant.

The monitor queues one event for each completion and attempts delivery before it stops. If delivery fails, the event remains queued and is retried the next time the monitor starts. A new completion is recognized after the detector sees the test running again. Delivery is at least once: if Home Assistant accepts a request but its response is lost, a retry can duplicate it. Use `event_id` to deduplicate if needed. Since completion is detected by OCR, verify the screenshot if accuracy matters.

## Monitor MemTest86

With Tesseract installed, the virtual environment activated, and `.env` configured:

```sh
python3 monitor.py
```

For a self-signed certificate, add `--insecure`. The monitor starts a new console connection approximately every 30 seconds, captures one PNG, closes the console and logs out, then analyzes the image. It keeps the 10 newest timestamped PNGs in `captures/` and appends a JSON object per capture to `captures/results.jsonl`; the JSON is also printed to the terminal. Older screenshots are deleted, but their JSON records remain, so older records can refer to images that no longer exist. Press Ctrl+C to stop it. The results log continues to grow until removed.

Use `--interval` to change the period and `--output-dir` to change where files are saved. `--wait` and `--timeout` control the initial video and connection timeout. If a capture fails, the monitor retries at the next interval. A slow capture or OCR can delay the next attempt. See `python3 monitor.py --help` for all options.

The JSON `state` is `running_no_errors`, `running_errors`, `finished_successfully`, `finished_failed`, or `unknown`. The monitor stops automatically after recording a successful or failed completion and attempting the webhook. `pass_percent` is the current **pass** progress, not the individual test's progress, and may be null when unreadable. An ECC error message counts as an error even when the main error counter is zero. OCR can misread values, and unfamiliar layouts, versions, or languages can be misclassified. Verify the saved image when accuracy matters. The current screenshots cover running without errors and successful completion; failed completion has not been validated against a real screenshot.

A blank display, missing console license, busy console, or incompatible firmware may prevent capture. The tool does not seize another console session. `--share` requests a shared session when one is active, but iLO or the existing user may reject it. If logout fails, the program warns; the iLO login session may remain until its server-side timeout.

## Development

Run `python3 -m unittest discover -s tests -v`. Image-based tests require Tesseract and English language data. The included DVC decoder and PNG encoder are from [pedrotei/ilo-console](https://github.com/pedrotei/ilo-console), copyright Pedro Teixeira, under the MIT license in [ilo4/LICENSE](ilo4/LICENSE). The iLO 4 connection protocol was informed by [mildsunrise/ilo-protocol](https://github.com/mildsunrise/ilo-protocol).
