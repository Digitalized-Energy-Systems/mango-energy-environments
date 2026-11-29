"""EVs on the move: uncontrolled charging (first come, first served) against EVs that charge where
the sun shines and otherwise just in time."""

import asyncio

from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import EVFleetBehavior


class SunChaser(Agent):
    """Charges at full power at a site with PV surplus while its next trip leaves time for the
    way there and back; otherwise charges at home, spread evenly so that it has what the trip
    needs an hour before departure."""

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is not None and k != getattr(self, "k", None):
            self.k = k
            self.on_interval(k)

    def sense(self, name):
        return self.port.observe(name)

    def on_interval(self, k):
        state, params = self.sense("state"), self.sense("params")
        if state["away_until"] is not None or state["target"] is not None:
            return
        dt_h = self.sense("dt_h")
        trip = next((t for t in self.sense("trips") if t["depart"] >= k), None)
        if trip is None:  # no trip left to charge for
            self.port.act("regulate", 0.0)
            return
        hours_left = (trip["depart"] - k) * dt_h
        sites, travel = self.sense("sites"), self.sense("travel_h")
        sunny = max(sites, key=lambda s: sites[s]["net"] or 0.0)
        room_kwh = params["capacity"] - state["soc"]
        # hysteresis: driving to the sun must be worth it, staying there needs only some room
        worth_it = room_kwh > (0.5 if state["site"] == sunny else 5.0)
        in_time = hours_left > 2 * travel[sunny] + 1
        to_sun = (sites[sunny]["net"] or 0.0) > 0 and worth_it and in_time
        go = sunny if to_sun else params["home"]
        if go != state["site"]:
            self.port.act("drive_to", go)
        short_kwh = max(0.0, trip["need_kwh"] - state["soc"])
        spread_kw = min(params["p_max"], short_kwh / max(hours_left - 1, dt_h))
        self.port.act("regulate", -params["p_max"] if to_sun else -spread_kw)


async def one_day(make_agent):
    behavior = EVFleetBehavior.street_grid(evs=20)  # 4 charging points
    world = create_world(
        environment=DefaultEnvironment(space=behavior.space, behavior=behavior)
    )
    for name in behavior.evs:
        world.register(make_agent(), suggested_aid=name, device=name)
    async with world:
        await world.step_until(behavior.steps * behavior.dt_s)
    return behavior.kpis()


async def main():
    results = {
        "first come, first served": await one_day(Agent),
        "sun chaser": await one_day(SunChaser),
    }
    keys = ["peak_import_kw", "local_imbalance_kwh", "driven_m", "unmet_kwh"]
    print(f"{'':>24}" + "".join(f"{key:>21}" for key in keys))
    for label, kpis in results.items():
        print(f"{label:>24}" + "".join(f"{kpis[key]:>21.1f}" for key in keys))
    fcfs, smart = results.values()
    assert smart["peak_import_kw"] < fcfs["peak_import_kw"]


if __name__ == "__main__":
    asyncio.run(main())
