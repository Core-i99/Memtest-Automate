#!/bin/sh
# Start the web interface. Ctrl+C stops it; a running test resumes next time.
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -u -m memtest serve "$@"
