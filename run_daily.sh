#!/bin/bash
# Wrapper called by launchd at 4pm AEST Mon–Fri

SCRIPT_DIR="/Users/kenneithyip/Documents/Code/Gmail auto reply"

# Use the same python3 that has the packages installed.
# If you used a virtualenv, replace this line with: source "$SCRIPT_DIR/.venv/bin/activate"
PYTHON=$(which python3)

cd "$SCRIPT_DIR"
"$PYTHON" gmail_checker.py --daily --output "$SCRIPT_DIR/missed_replies.html"
