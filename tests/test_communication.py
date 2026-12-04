import random

import pytest
from mango.simulation.communication import MessagePackage

from mango_energy_environments import RetransmitCommunication


class _Draws:
    """rng stub: random() returns the given values in turn."""

    def __init__(self, *values):
        self.values = list(values)

    def random(self):
        return self.values.pop(0)


def _delays(sim, t, *links):
    packages = [MessagePackage(s, r, t, None) for s, r in links]
    return [
        (r.reached, r.delay_s)
        for r in sim.calculate_communication(t, packages).package_results
    ]


def test_no_loss_is_one_delay():
    sim = RetransmitCommunication(0.0, 1.0, random.Random(0))
    assert _delays(sim, 0.0, ("a", "b"), ("b", "a")) == [(True, 1.0), (True, 1.0)]
    assert sim.resends == 0


def test_lost_attempts_wait_doubling_timeouts():
    # lost, lost, through: waits 2 + 4, then the delay
    sim = RetransmitCommunication(0.5, 1.0, _Draws(0.1, 0.2, 0.9))
    assert _delays(sim, 0.0, ("a", "b")) == [(True, 7.0)]
    assert sim.resends == 2


def test_resent_message_holds_back_its_link_only():
    # a→b lost once (arrives at 3), the next a→b is not lost but waits for it; b→a is free
    sim = RetransmitCommunication(0.5, 1.0, _Draws(0.1, 0.9, 0.9, 0.9))
    assert _delays(sim, 0.0, ("a", "b"), ("a", "b"), ("b", "a")) == [
        (True, 3.0),
        (True, 3.0),
        (True, 1.0),
    ]


def test_certain_loss_is_rejected():
    with pytest.raises(ValueError):
        RetransmitCommunication(1.0, 1.0)
