#!/bin/sh
# Start the web interface and begin monitoring. Ctrl+C stops both.
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -u web_server.py --start "$@"
