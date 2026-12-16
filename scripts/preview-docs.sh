#!/usr/bin/env bash
# Preview the static /docs marketing site, User Guide, and Walkthroughs locally
# before merging into main (GitHub Pages).
#
# Usage:
#   ./scripts/preview-docs.sh [port]
#
# Defaults to port 8099 on 127.0.0.1.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-8099}"
HOST="${HOST:-127.0.0.1}"

echo "Serving ${REPO_ROOT}/docs at http://${HOST}:${PORT}/"
echo "  Home:             http://${HOST}:${PORT}/"
echo "  User Guide:       http://${HOST}:${PORT}/guide/"
echo "  Walkthroughs:     http://${HOST}:${PORT}/walkthroughs/"
echo "    - Alice:        http://${HOST}:${PORT}/walkthroughs/#alice"
echo "    - Maya:         http://${HOST}:${PORT}/walkthroughs/#maya"
echo "    - Agents:       http://${HOST}:${PORT}/walkthroughs/#agents"
echo "    - Devon:        http://${HOST}:${PORT}/walkthroughs/#devon"
echo "    - Elena:        http://${HOST}:${PORT}/walkthroughs/#elena"
echo "Press Ctrl+C to stop."

exec python3 -m http.server "${PORT}" --bind "${HOST}" --directory "${REPO_ROOT}/docs"
