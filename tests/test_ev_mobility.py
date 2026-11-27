"""EVFleetBehavior: driving, charging points, trips, site-local nets and agents bound by device name."""

import math

import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.contract import install_agents
from mango_energy_environments.environments.ev_mobility import (
    EV,
    EVFleetBehavior,
    Site,
    StationaryBattery,
    Trip,
)


def contract_behavior(request):
    """A small instance with every kind, for tests/test_contract.py."""
    return EVFleetBehavior.street_grid(evs=2, battery_kwh=10.0, dt_h=1.0)


def two_sites(*evs, batteries=(), steps=4, **site_a):
    """Site a at (0, 0) and site b 6 km east; 15-minute intervals."""
    sites = [Site("a", 0.0, 0.0, **site_a), Site("b", 6000.0, 0.0)]
    return EVFleetBehavior(sites, evs, batteries, dt_h=0.25, steps=steps)


async def run(behavior, intervals, act=None, space=False):
    """Bind a bare agent to every device, call *act*, run *intervals* intervals."""
    environment = DefaultEnvironment(
        space=behavior.space if space else None, behavior=behavior
    )
    world = create_world(environment=environment)
    agents = install_agents(world, lambda entity: Agent())
    async with world:
        if act:
            act(behavior)
        await world.step_until(intervals * behavior.dt_s)
    return world, agents


def to_b(behavior):
    behavior.act("ev", "drive_to", "b")


async def test_driving_takes_time_and_energy():
    fleet = two_sites(EV("ev", "a", soc_kwh=10.0, kwh_per_km=0.2, speed_m_s=5.0))
    await run(fleet, 1, to_b)

    assert fleet.observe("ev", "position_m") == (4500.0, 0.0)
    state = fleet.observe("ev", "state")
    assert (state["site"], state["target"]) == (None, "b")
    assert state["soc"] == pytest.approx(10.0 - 4.5 * 0.2)
    assert fleet.power["ev"] == [0.0]


async def test_an_ev_that_arrives_charges_for_the_rest_of_the_interval():
    fleet = two_sites(
        EV("ev", "a", soc_kwh=10.0, p_max_kw=6.0, kwh_per_km=0.2, speed_m_s=5.0)
    )

    def act(behavior):
        assert behavior.observe("ev", "distance_m") == {"a": 0.0, "b": 6000.0}
        assert behavior.observe("ev", "travel_h")["b"] == pytest.approx(6000 / 5 / 3600)
        to_b(behavior)

    await run(fleet, 2, act)
    # the last 1500 m take 300 s; it charges at 6 kW for the other 600 s
    assert fleet.power["ev"] == [0.0, pytest.approx(-4.0)]
    assert fleet.power["b"] == [0.0, pytest.approx(-4.0)]
    assert fleet.observe("ev", "state")["soc"] == pytest.approx(10.0 - 1.2 + 1.0)
    assert fleet.kpis()["driven_m"] == pytest.approx(6000.0)
    assert fleet.kpis()["driving_kwh"] == pytest.approx(1.2)


async def test_an_empty_ev_stops_where_it_is():
    fleet = two_sites(EV("ev", "a", soc_kwh=0.25, kwh_per_km=0.5, speed_m_s=5.0))
    await run(fleet, 2, to_b)
    assert fleet.observe("ev", "position_m") == (500.0, 0.0)
    assert fleet.observe("ev", "state") == {
        "soc": 0.0,
        "site": None,
        "target": "b",
        "away_until": None,
    }


async def test_uncontrolled_ev_charges_at_full_power_until_full():
    fleet = two_sites(EV("ev", "a", capacity_kwh=10.0, soc_kwh=8.0, p_max_kw=6.0))
    await run(fleet, 3)
    assert fleet.power["ev"] == [-6.0, pytest.approx(-2.0), 0.0]


async def test_points_go_first_come_first_served_to_evs_that_want_power():
    first = EV("first", "a", capacity_kwh=40.0, soc_kwh=39.5, p_max_kw=4.0)
    second = EV("second", "a", capacity_kwh=40.0, soc_kwh=10.0, p_max_kw=4.0)
    fleet = two_sites(first, second, points=1)
    await run(fleet, 2)

    # first fills up in interval 0, then leaves its point to second
    assert fleet.power["first"] == [pytest.approx(-2.0), 0.0]
    assert fleet.power["second"] == [0.0, -4.0]
    assert fleet.observe("a", "evs") == ["first", "second"]
    assert fleet.observe("a", "free_points") == 0


async def test_an_idle_ev_frees_its_point_and_a_driving_ev_does_not_charge():
    first = EV("first", "a", soc_kwh=10.0, p_max_kw=4.0)
    second = EV("second", "a", soc_kwh=10.0, p_max_kw=4.0)
    fleet = two_sites(first, second, points=1)

    def act(behavior):
        behavior.act("first", "regulate", 0.0)
        behavior.act("second", "drive_to", "b")

    await run(fleet, 1, act)
    assert fleet.power["first"] == [0.0]
    assert fleet.power["second"] == [0.0]
    assert fleet.observe("a", "free_points") == 1


async def test_feed_in_only_with_v2g_and_within_limits():
    car = EV("car", "a", soc_kwh=1.0, p_max_kw=7.0, v2g=True)
    no_v2g = EV("no_v2g", "a", soc_kwh=10.0, p_max_kw=7.0)
    fleet = two_sites(car, no_v2g, points=2)

    def act(behavior):
        behavior.act("car", "regulate", 20.0)
        behavior.act("no_v2g", "regulate", 5.0)

    await run(fleet, 1, act)
    assert fleet.power["car"] == [pytest.approx(4.0)]  # 1 kWh in a quarter hour
    assert fleet.power["no_v2g"] == [0.0]


async def test_trips_depart_from_home_and_count_unmet_energy():
    commuter = EV(
        "commuter", "a", soc_kwh=12.0, kwh_per_km=0.2, trips=[Trip(1, 3, 50.0, 15.0)]
    )
    wanderer = EV("wanderer", "a", trips=[Trip(2, 3, 10.0, 5.0)])
    fleet = two_sites(commuter, wanderer)
    world = create_world(environment=DefaultEnvironment(behavior=fleet))
    install_agents(world, lambda entity: Agent())
    async with world:
        fleet.act("commuter", "regulate", 0.0)
        fleet.act("wanderer", "drive_to", "b")
        await world.step_until(2 * fleet.dt_s)

        assert fleet.observe("commuter", "state") == {
            "soc": pytest.approx(12.0 - 50 * 0.2),
            "site": None,
            "target": None,
            "away_until": 3,
        }
        assert fleet.observe("commuter", "trips") == [
            {"depart": 1, "back": 3, "km": 50.0, "need_kwh": 15.0}
        ]
        assert fleet.observe("commuter", "position_m") == (math.inf, math.inf)
        with pytest.raises(ValueError, match="away"):
            fleet.act("commuter", "drive_to", "b")
        # commuter: 3 kWh short of 15; wanderer is not at home: missed, its 5 kWh unmet
        assert fleet.kpis()["unmet_kwh"] == pytest.approx(3.0 + 5.0)
        assert fleet.kpis()["missed_trips"] == 1.0

        await world.step_until(fleet.dt_s)
    assert fleet.observe("commuter", "state")["site"] == "a"
    assert fleet.observe("commuter", "position_m") == (0.0, 0.0)
    assert fleet.observe("a", "evs") == ["commuter"]
    assert fleet.power["commuter"] == [0.0, 0.0, 0.0]


async def test_site_nets_sum_to_the_feeder_net():
    battery = StationaryBattery("battery", "b", 10.0, 2.0, soc_kwh=5.0)
    ev = EV("ev", "a", soc_kwh=10.0, p_max_kw=3.0, v2g=True)
    fleet = two_sites(ev, batteries=[battery], steps=2, load_kw=[5, 5], pv_kw=[1, 2])
    assert fleet.observe("anyone", "residual") == [4.0, 3.0]

    def act(behavior):
        assert behavior.observe("a", "load_kw") == [5.0, 5.0]
        behavior.act("ev", "regulate", 3.0)
        behavior.act("battery", "regulate", -2.0)

    await run(fleet, 2, act)
    assert fleet.power["a"] == [-1.0, 0.0]
    assert fleet.power["b"] == [-2.0, -2.0]
    assert fleet.net == [-3.0, -2.0]
    assert fleet.kpis() == {
        "peak_import_kw": 3.0,
        "import_kwh": 1.25,
        "local_imbalance_kwh": 1.25,
        "driven_m": 0.0,
        "driving_kwh": 0.0,
        "unmet_kwh": 0.0,
        "missed_trips": 0.0,
    }
    assert fleet.observe("anyone", "sites")["a"] == {
        "x_m": 0.0,
        "y_m": 0.0,
        "points": 1,
        "point_kw": 11.0,
        "free_points": 0,
        "net": 0.0,
    }


class Driver(Agent):
    """Acts once per interval: on_step finds the interval with interval_at."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def on_step(self, env, clock, step_size_s):
        k = self.environment.interval_at(clock.time)
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.environment.observe(self.aid, "state")["site"]))
            if k == 0:
                self.environment.act(self.aid, "drive_to", "b")


async def test_a_device_agent_registered_by_name_senses_and_drives():
    fleet = two_sites(EV("ev", "a", speed_m_s=10.0))
    world = create_world(environment=DefaultEnvironment(behavior=fleet))
    agent = world.register(Driver(), suggested_aid="ev", device="ev")
    async with world:
        await world.step_until(3 * fleet.dt_s)
    assert agent.environment is fleet
    assert agent.seen == [(0, "a"), (1, "b"), (2, "b")]


async def test_the_world_space_holds_the_device_positions():
    fleet = two_sites(EV("ev", "a", speed_m_s=10.0), EV("other", "a"))
    world, agents = await run(fleet, 1, to_b, space=True)
    space = world.environment.space
    assert space is fleet.space
    assert space.location(agents["ev"]).x == 6000.0
    everyone = world.agents.values()
    assert space.agents_within(agents["b"], 1.0, everyone) == [agents["ev"]]
    assert space.agents_within(agents["a"], 1.0, everyone) == [agents["other"]]


def test_street_grid_has_four_points_one_day_and_stable_evs():
    world = EVFleetBehavior.street_grid(evs=20, battery_kwh=40.0)
    assert {e.kind for e in world.entities()} == {"site", "ev", "battery"}
    assert sum(site.points for site in world.sites.values()) == 4
    assert world.steps == 96
    six = list(EVFleetBehavior.street_grid(6).evs.values())
    assert list(EVFleetBehavior.street_grid(7).evs.values())[:6] == six


async def test_bad_worlds_and_actions_are_loud():
    with pytest.raises(ValueError, match="unique"):
        two_sites(EV("a", "a"))
    with pytest.raises(ValueError, match="no site"):
        two_sites(EV("ev", "nowhere"))
    with pytest.raises(ValueError, match="sorted"):
        two_sites(EV("ev", "a", trips=[Trip(2, 3, 1.0), Trip(1, 2, 1.0)]))
    with pytest.raises(ValueError, match="profile"):
        two_sites(load_kw=[1.0])

    def act(behavior):
        with pytest.raises(ValueError, match="no site"):
            behavior.act("ev", "drive_to", "nowhere")
        with pytest.raises(KeyError):
            behavior.act("a", "regulate", 1.0)

    await run(two_sites(EV("ev", "a")), 0, act)
