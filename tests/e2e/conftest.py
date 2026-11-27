from tests.core.fixtures import *  # noqa: F401,F403

import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Expose each phase's result on the test item (rep_setup, rep_call), so fixtures can react to a failure."""
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f'rep_{rep.when}', rep)
