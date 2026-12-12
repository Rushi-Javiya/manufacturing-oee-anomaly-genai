import pytest

from mfgkpi import config as C
from mfgkpi import data_gen


@pytest.fixture(scope="session")
def small_cfg():
    return C.SimConfig(start="2026-09-07", weeks=4, seed=7)


@pytest.fixture(scope="session")
def tables(small_cfg):
    return data_gen.generate_all(small_cfg)
