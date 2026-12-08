"""Shared test fixtures for the OREI integration test suite."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request):
    """Load custom_components/orei_rs232 in every test that uses Home Assistant.

    Pure pyorei tests (no ``hass`` fixture) skip this, so they do not start
    a Home Assistant instance.
    """
    if "hass" in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")
