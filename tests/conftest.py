"""Keep the offline suite independent of the operator's local server settings."""
import os

import pytest


def pytest_configure(config):
    # Server metadata is built during collection. Isolate defaults before importing it.
    overrides = pytest.MonkeyPatch()
    config.add_cleanup(overrides.undo)
    for key in list(os.environ):
        if key.startswith("SEO_PULSE_") and not key.startswith("SEO_PULSE_TEST_"):
            overrides.delenv(key)
    overrides.setenv("SEO_PULSE_CONNECTOR", "fixture")
