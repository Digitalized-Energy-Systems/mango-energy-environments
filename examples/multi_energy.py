"""Power, heat and gas (monee): a line fails, an agent hears it and closes the tie line. No Gurobi."""

import asyncio
import warnings

from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import BranchFailureEvent, coupled_scenario

# monee warns on every solve that the failure cut off part of the network
warnings.filterwarnings("ignore", module="monee")


class TieLineAgent(Agent):
    """Bound to the normally open tie line: closes it when a branch fails."""

    def on_global_event(self, event):
        if isinstance(event, BranchFailureEvent):
            self.environment.act(self.aid, "switch", 1)


async def simulate(with_agent):
    behavior = coupled_scenario(fail_at=2, dt_h=0.25, steps=8)
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    if with_agent:
        world.register(TieLineAgent(), suggested_aid="tie_line", device="tie_line")
    async with world:
        await world.step_until(behavior.steps * behavior.dt_s)
    return behavior


async def main():
    alone = await simulate(with_agent=False)
    helped = await simulate(with_agent=True)
    for label, behavior in (("no agent", alone), ("tie-line agent", helped)):
        unserved = ", ".join(f"{mw:.1f}" for mw in behavior.unserved["power"])
        kpis = behavior.kpis()
        print(
            f"{label:>14}: unserved power per interval [MW] {unserved}; "
            f"{kpis['unserved_power_mwh']:.2f} MWh unserved, "
            f"{kpis['heat_deficit_mwh']:.2f} MWh heat deficit"
        )
    assert helped.unserved["power"][2] > 0 and helped.unserved["power"][3:] == [0.0] * 5
    assert helped.kpis()["unserved_power_mwh"] < alone.kpis()["unserved_power_mwh"]


if __name__ == "__main__":
    asyncio.run(main())
