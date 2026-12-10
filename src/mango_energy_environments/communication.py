"""Communication models for mango's simulation next to mango's own.

mango's :class:`~mango.simulation.communication.SimpleCommunicationSimulation` drops a lost
message (it is never resent). :class:`RetransmitCommunication` resends it, as TCP does: a loss
costs time, not the message.
"""

from __future__ import annotations

import random

from mango.simulation.communication import (
    CommunicationSimulation,
    CommunicationSimulationResult,
    MessagePackage,
    PackageResult,
)

__all__ = ["RetransmitCommunication"]


class RetransmitCommunication(CommunicationSimulation):
    """Every message arrives; a lost attempt is resent after a timeout (TCP-like).

    Arguments as mango's ``SimpleCommunicationSimulation`` without its per-link delays
    (``delay_s_directed_edge_dict``). Each attempt is lost with
    probability *loss_percent* (the same draw as mango's model). The first timeout is two
    delays (send + acknowledgement) and doubles after each further loss (RFC 6298 §5.5); there is
    no retry limit and acknowledgements are never lost. Messages on one directed link
    ``(sender, receiver)`` arrive in send order, so a resent message holds back the later ones
    (head-of-line blocking, RFC 9293). ``resends`` counts the lost attempts.

    Keeps per-link state: mango 2.4 evaluates each package once, at send time
    (``SimulationContainer.send_message``).
    """

    def __init__(
        self,
        loss_percent: float = 0.0,
        default_delay_s: float = 0.0,
        rng: random.Random | None = None,
    ):
        if not 0 <= loss_percent < 1:
            raise ValueError(f"loss_percent must be in [0, 1), got {loss_percent}")
        self.loss_percent = loss_percent
        self.default_delay_s = default_delay_s
        self._rng = rng or random
        self._last_arrival: dict[tuple[str | None, str], float] = {}
        self.resends = 0

    def calculate_communication(
        self, current_time: float, messages: list[MessagePackage]
    ) -> CommunicationSimulationResult:
        results = []
        for message in messages:
            # 2026-12-04 D-401: timeout 2 × delay, doubled per further loss, no retry limit
            wait, timeout = 0.0, 2 * self.default_delay_s
            while self._rng.random() < self.loss_percent:
                wait, timeout = wait + timeout, 2 * timeout
                self.resends += 1
            # 2026-12-04 D-402: in order per directed link (a resent message holds back later ones)
            link = (message.sender_id, message.receiver_id)
            arrival = max(
                current_time + wait + self.default_delay_s,
                self._last_arrival.get(link, current_time),
            )
            self._last_arrival[link] = arrival
            results.append(PackageResult(reached=True, delay_s=arrival - current_time))
        return CommunicationSimulationResult(package_results=results)
