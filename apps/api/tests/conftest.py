import os

# Tests use the built-in contract sizes, never the user's local override file.
# (Set before any app module is imported.)
os.environ["SIGNALIQ_INSTRUMENTS_OVERRIDE_FILE"] = ""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Also run tests marked @pytest.mark.live (they call real external APIs).",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-live"):
        return
    skip_live = pytest.mark.skip(reason="live test: run with --run-live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
