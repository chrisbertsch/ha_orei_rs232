"""Shared test fixtures for the OREI integration test suite.

pytest-homeassistant's ``hass`` fixture enables custom integrations by
default, so no ``enable_custom_integrations`` fixture is needed.
"""

import logging

import pytest


@pytest.fixture(autouse=True)
def no_deprecation_reports(caplog):
    """Fail the test if HA reports deprecated usage by this integration.

    HA logs "Detected that custom integration 'orei_rs232' ..." when the
    integration uses something deprecated, so new deprecations show up in CI
    (which also runs nightly) before they become breakages.
    """
    yield
    # caplog.records only holds the current (teardown) phase; check setup + call.
    records = caplog.get_records("setup") + caplog.get_records("call")
    reports = [
        record.getMessage()
        for record in records
        if record.levelno >= logging.WARNING
        and "custom integration 'orei_rs232'" in record.getMessage()
        and "Detected" in record.getMessage()
    ]
    assert not reports, reports
