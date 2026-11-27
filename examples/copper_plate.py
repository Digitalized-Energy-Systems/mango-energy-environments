"""Copper plate: one agent per component; the generator covers what the PV leaves of the load."""

import asyncio

import numpy as np
import pandas as pd
from mango import RoleAgent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import (
    Component,
    CopperPlateBehavior,
    Network,
    install_agents,
)
from mango_energy_environments.network import LOAD, RENEWABLE, THERMAL

network = Network(
    time_index=pd.date_range("2024-01-01", periods=3, freq="h"),
    components={
        "gen": Component(
            THERMAL, "b0", np.zeros(3), np.full(3, 10.0), cost=(20.0, 0.0)
        ),
        "pv": Component(RENEWABLE, "b0", np.zeros(3), np.array([1.0, 4.0, 2.0])),
        "load": Component(
            LOAD, "b1", np.array([5.0, 6.0, 7.0]), np.array([5.0, 6.0, 7.0])
        ),
    },
    lines=[("b0", "b1")],
)


async def main():
    behavior = CopperPlateBehavior(network)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    agents = install_agents(world, lambda entity: RoleAgent())  # ids = component ids
    pv, gen, load = (agents[aid].port for aid in ("pv", "gen", "load"))

    async with world:
        available = pv.observe("p_max")
        pv.act("set_schedule", available)
        gen.act("set_schedule", load.observe("demand") - available)

    print(behavior.kpis())
    assert behavior.kpis()["max_abs_imbalance_mw"] == 0.0


if __name__ == "__main__":
    asyncio.run(main())
