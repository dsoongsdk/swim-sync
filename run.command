#!/bin/sh
# Double-click in Finder to start Swim Sync. Close this window to stop it.
cd "$(dirname "$0")" && exec .venv/bin/python app.py
