import pytest

from curandero import config as config_mod


@pytest.fixture
def cfg():
    return config_mod.from_dict({"agent": {"runtime": "sim", "ledger": ""}})
