#!/bin/bash
# Start the review app. Open http://localhost:5057
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip -q install -r requirements.txt; }
.venv/bin/python app.py
