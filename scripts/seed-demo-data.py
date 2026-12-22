#!/usr/bin/env python3
"""Thin CLI wrapper around ``app.demo.seed`` for Docker Compose & worktree scripts.

Runs inside the Docker container via:
    docker compose -f docker-compose.demo.yml exec api python /app/scripts/seed-demo-data.py

Or directly in single-container ``Dockerfile.cloud`` images (SemPKMCloud):
    python -m app.demo.seed
"""

from pathlib import Path
import sys

_app_root = str(Path(__file__).resolve().parent.parent)
if _app_root not in sys.path:
    sys.path.insert(0, _app_root)

from app.demo.seed import main

if __name__ == "__main__":
    main()
