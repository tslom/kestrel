"""pytest.ini: a stalled suite has to say where it stalled, inside an agent's 600 s Bash ceiling."""

import configparser
from pathlib import Path


def test_a_stuck_test_dumps_its_stack_well_before_the_bash_ceiling():
    cfg = configparser.ConfigParser()
    cfg.read(Path(__file__).resolve().parents[1] / "pytest.ini")
    assert 0 < int(cfg["pytest"]["faulthandler_timeout"]) <= 300
