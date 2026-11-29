"""Power flow: PV agents that sense their voltage curtail to keep it near 1.04 pu."""

import asyncio

from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import PowerFlowBehavior, install_agents, load_oberrhein
from mango_energy_environments.network import RENEWABLE

TARGET_PU = 1.04
GAIN_PER_PU = 10.0


class VoltageCurtailment(Agent):
    """At the start of each interval: feed in a share of the available power; the share falls
    while the last interval's voltage at my bus is above TARGET_PU and rises while it is below."""

    def __init__(self):
        super().__init__()
        self.share = 1.0
        self.interval = None

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is None or k == self.interval:
            return
        self.interval = k
        vm_pu = self.port.observe("vm_pu")
        if vm_pu is not None:
            self.share -= GAIN_PER_PU * (vm_pu - TARGET_PU)
            self.share = min(1.0, max(0.0, self.share))
        available = self.port.observe("available_mw")[0]
        self.port.act("regulate", self.share * available)


async def simulate(control: bool) -> dict[str, float]:
    behavior = PowerFlowBehavior(*load_oberrhein(load_scale=0.5, pv_scale=2.0))
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    if control:  # agent ids = device names, e.g. "sgen-0"
        install_agents(
            world, lambda e: VoltageCurtailment() if e.kind == RENEWABLE else None
        )
    async with world:
        await world.step_until(behavior.steps * behavior.dt_s)
    return behavior.kpis()


async def main():
    free, curtailed = await simulate(False), await simulate(True)
    print(f"{'':20} {'free':>9} {'curtailed':>9}")
    for name in ("max_vm_pu", "voltage_violations", "curtailed_mwh", "imported_mwh"):
        print(f"{name:20} {free[name]:9.3f} {curtailed[name]:9.3f}")
    assert curtailed["voltage_violations"] < free["voltage_violations"]
    assert curtailed["max_vm_pu"] < free["max_vm_pu"]


if __name__ == "__main__":
    asyncio.run(main())
