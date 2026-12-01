"""Shared pytest fixtures for SemPKM backend tests.

SECRET_KEY and RATE_LIMIT_ENABLED are set before any app imports so:
1. _get_secret_key() does not write files to disk during test collection.
2. slowapi rate limiting is disabled by default across test suites (dedicated
   rate-limit tests in test_security_hardening.py / test_stage0_backend.py
   explicitly set ``limiter.enabled = True``).
"""

import os

# Must be set before any app.* imports to satisfy settings validation
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest"
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

import pytest  # noqa: E402

from app.auth import tokens  # noqa: E402
from app.auth.rate_limit import limiter  # noqa: E402


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Reset slowapi's in-memory counters before and after every test."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def reset_serializer():
    """Reset the token serializer singleton after each test.

    Prevents one test's serializer state from leaking into another.
    """
    yield
    tokens._serializer = None


@pytest.fixture
def tmp_key_dir(tmp_path):
    """Provide a temporary directory for token file operations."""
    return tmp_path
