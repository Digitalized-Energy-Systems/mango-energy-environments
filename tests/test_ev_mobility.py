"""EVFleetBehavior: driving, charging points, trips, site-local nets and agents bound by device name."""

import copy
import json
import math
import pickle
import re
import runpy
from pathlib import Path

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

EXAMPLE = Path(__file__).parents[1] / "examples" / "ev_mobility.py"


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
    assert fleet.observe("ev", "distance_m") == {"a": 4500.0, "b": 1500.0}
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
    assert fleet.observe("ev", "distance_m") == {"a": 6000.0, "b": 0.0}
    assert fleet.observe("ev", "travel_h")["a"] == pytest.approx(6000 / 5 / 3600)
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
        "plugged": False,
        "queue_pos": None,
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
            "plugged": False,
            "queue_pos": None,
        }
        assert fleet.observe("commuter", "trips") == [
            {"depart": 1, "back": 3, "km": 50.0, "need_kwh": 15.0}
        ]
        assert fleet.observe("commuter", "position_m") == (math.inf, math.inf)
        with pytest.raises(ValueError, match="away"):
            fleet.act("commuter", "drive_to", "b")
        # commuter: 3 kWh short of 15; wanderer is not at home: missed, its 5 kWh unmet
        assert fleet.kpis()["unmet_kwh"] == pytest.approx(3.0 + 5.0)
        assert fleet.unmet_kwh == {"commuter": pytest.approx(3.0), "wanderer": 5.0}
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
    assert fleet.observe("anyone", "sites")["a"]["net"] is None

    def act(behavior):
        assert behavior.observe("a", "load_kw") == [5.0, 5.0]
        behavior.act("ev", "regulate", 3.0)
        behavior.act("battery", "regulate", -2.0)

    await run(fleet, 2, act)
    assert fleet.power["a"] == [-1.0, 0.0]
    assert fleet.power["b"] == [-2.0, -2.0]
    assert fleet.net == [-3.0, -2.0]
    kpis = fleet.kpis()
    assert math.isnan(kpis.pop("energy_cost_eur"))  # no prices
    assert kpis == {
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
    """Acts once per interval: on_step reads the public interval."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.port.observe("state")["site"]))
            if k == 0:
                self.port.act("drive_to", "b")


async def test_a_device_agent_registered_by_name_senses_and_drives():
    fleet = two_sites(EV("ev", "a", speed_m_s=10.0))
    world = create_world(environment=DefaultEnvironment(behavior=fleet))
    agent = world.register(Driver(), suggested_aid="ev", device="ev")
    async with world:
        await world.step_until(3 * fleet.dt_s)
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
    with pytest.raises(ValueError, match="load_kw"):
        two_sites(load_kw=[1.0])

    def act(behavior):
        with pytest.raises(ValueError, match="no site"):
            behavior.act("ev", "drive_to", "nowhere")
        with pytest.raises(KeyError):
            behavior.act("a", "regulate", 1.0)
        with pytest.raises(ValueError, match="not a number"):
            behavior.act("ev", "regulate", math.nan)
        with pytest.raises(ValueError, match="not a number"):
            behavior.act("ev", "schedule", [-1.0, math.nan])
        with pytest.raises(ValueError, match="not a number"):
            behavior.act("ev", "drive_to", math.nan)

    await run(two_sites(EV("ev", "a")), 0, act)


@pytest.mark.parametrize(
    "bad",
    [
        EV("ev", "a", capacity_kwh=40.0, soc_kwh=50.0),
        EV("ev", "a", capacity_kwh=-1.0),
        EV("ev", "a", soc_kwh=math.nan),
        EV("ev", "a", p_max_kw=-7.0),
        EV("ev", "a", kwh_per_km=-0.1),
        EV("ev", "a", speed_m_s=0.0),
        EV("ev", "a", trips=[Trip(1, 2, -5.0)]),
        EV("ev", "a", trips=[Trip(1, 2, 5.0, need_kwh=-1.0)]),
        StationaryBattery("ev", "a", 10.0, 2.0, soc_kwh=12.0),
        StationaryBattery("ev", "a", 10.0, -2.0),
        Site("ev", 1.0, 1.0, points=-1),
        Site("ev", 1.0, 1.0, point_kw=-11.0),
    ],
)
def test_parameters_that_would_create_energy_are_rejected(bad):
    kind = {EV: "evs", StationaryBattery: "batteries", Site: "sites"}[type(bad)]
    world = {"sites": [Site("a", 0.0, 0.0)], "evs": [], "batteries": []}
    world[kind].append(bad)
    with pytest.raises(ValueError, match="ev"):
        EVFleetBehavior(**world, steps=1)


def test_a_world_needs_a_site():
    with pytest.raises(ValueError, match="site"):
        EVFleetBehavior([], [], steps=1)


async def test_a_full_ev_without_v2g_never_feeds_in():
    fleet = two_sites(EV("ev", "a", capacity_kwh=40.0, soc_kwh=40.0))
    fleet.soc["ev"] = 50.0  # e.g. rounding: the limit must not turn into a feed-in
    await run(fleet, 1)
    assert fleet.power["ev"] == [0.0]


async def test_evs_that_arrive_in_the_same_interval_queue_in_arrival_order():
    late = EV("late", "a", speed_m_s=6000.0 / (14 * 60))  # arrives in minute 14
    early = EV("early", "a", speed_m_s=100.0)  # arrives in minute 1
    fleet = two_sites(late, early, points=0)

    def act(behavior):
        behavior.act("late", "drive_to", "b")
        behavior.act("early", "drive_to", "b")

    await run(fleet, 2, act)
    assert fleet.observe("b", "evs") == ["early", "late"]
    assert fleet.power["early"] == [pytest.approx(-7.0 * 14 / 15), -7.0]
    assert fleet.power["late"] == [0.0, 0.0]


async def test_trip_energy_the_battery_lacks_counts_as_unmet():
    ev = EV("ev", "a", soc_kwh=2.0, kwh_per_km=0.2, trips=[Trip(1, 3, 50.0, 1.0)])
    fleet = two_sites(ev, points=0)
    await run(fleet, 2)
    assert fleet.unmet_kwh == {"ev": pytest.approx(10.0 - 2.0)}
    assert fleet.kpis()["unmet_kwh"] == pytest.approx(8.0)


@pytest.mark.parametrize("dt_h", [0.5, 1.0, 2.0, 3.0])
def test_street_grid_builds_with_long_intervals(dt_h):
    for seed in range(50):
        world = EVFleetBehavior.street_grid(evs=20, dt_h=dt_h, seed=seed)
        assert world.steps == round(24 / dt_h)


async def test_energy_cost_states_and_unmet_per_ev_are_recorded():
    ev = EV("ev", "a", 10.0, 8.5, p_max_kw=4.0, trips=[Trip(2, 3, 0.0, 12.0)])
    battery = StationaryBattery("battery", "a", 5.0, 1.0, soc_kwh=5.0)
    sites = [Site("a", 0.0, 0.0, load_kw=[2.0, 2.0])]
    fleet = EVFleetBehavior(sites, [ev], [battery], steps=2, prices=[0.2, 0.3])
    await run(fleet, 2)

    assert fleet.net == [-6.0, pytest.approx(-4.0)]
    assert fleet.kpis()["energy_cost_eur"] == pytest.approx(
        (6.0 * 0.2 + 4.0 * 0.3) * 0.25
    )
    parked = {
        "site": "a",
        "target": None,
        "away_until": None,
        "plugged": True,
        "queue_pos": 0,
    }
    assert fleet.states == {
        "ev": [{"soc": 9.5, **parked}, {"soc": pytest.approx(10.0), **parked}],
        "battery": [{"soc": 5.0}, {"soc": 5.0}],
    }
    assert fleet.unmet_kwh == {"ev": pytest.approx(2.0)}
    # the EV's own exchange at the prices, the battery idles
    assert fleet.energy_cost_eur == {
        "ev": pytest.approx((4.0 * 0.2 + 2.0 * 0.3) * 0.25),
        "battery": 0.0,
    }


async def test_shared_observations_are_read_only():
    fleet = two_sites(EV("ev", "a", soc_kwh=10.0))
    _, agents = await run(fleet, 1)

    sites, spans = fleet.observe(None, "sites"), fleet.observe("ev", "travel_h")
    for mutate in (
        lambda: sites.pop("a"),
        lambda: sites["a"].update(free_points=99),
        lambda: spans.update(b=0.0),
    ):
        with pytest.raises((TypeError, AttributeError)):
            mutate()
    assert fleet.observe(None, "sites")["a"]["free_points"] == sites["a"]["free_points"]

    for shared in (sites, spans, fleet.observe("ev", "distance_m")):
        assert isinstance(shared, dict)
        assert json.loads(json.dumps(shared)) == shared
        assert pickle.loads(pickle.dumps(shared)) == shared
        assert copy.deepcopy(shared) == dict(shared) == shared
    mine = copy.deepcopy(sites)
    mine["a"]["net"] = 1.0
    assert fleet.observe(None, "sites")["a"]["net"] != 1.0
    json.dumps(agents["ev"].port.observe())


async def test_an_ev_sees_whether_it_has_a_point_and_its_place_in_the_queue():
    first = EV("first", "a", soc_kwh=10.0, p_max_kw=4.0)
    second = EV("second", "a", soc_kwh=10.0, p_max_kw=4.0)
    fleet = two_sites(first, second, points=1)

    def act(behavior):
        state = behavior.observe("second", "state")
        assert (state["plugged"], state["queue_pos"]) == (False, 1)

    await run(fleet, 1, act)
    seen = {n: fleet.observe(n, "state") for n in ("first", "second")}
    assert {n: (s["plugged"], s["queue_pos"]) for n, s in seen.items()} == {
        "first": (True, 0),
        "second": (False, 1),
    }


async def test_release_hands_an_ev_back_to_uncontrolled_charging():
    fleet = two_sites(EV("ev", "a", soc_kwh=10.0, p_max_kw=4.0), steps=2)
    world = create_world(environment=DefaultEnvironment(behavior=fleet))
    install_agents(world, lambda entity: Agent())
    async with world:
        fleet.act("ev", "schedule", [0.0, 0.0])
        await world.step_until(fleet.dt_s)
        fleet.act("ev", "release")
        await world.step_until(fleet.dt_s)
    assert fleet.power["ev"] == [0.0, -4.0]


@pytest.mark.parametrize(
    "world, message",
    [
        ({"sites": [Site("a", 0, 0, load_kw=[1.0, math.nan])]}, "a: load_kw[1]=nan"),
        ({"sites": [Site("a", 0, 0, load_kw=[-1.0, 0.0])]}, "a: load_kw[0]=-1.0"),
        ({"sites": [Site("a", 0, 0, pv_kw=[math.inf, 0.0])]}, "a: pv_kw[0]=inf"),
        ({"sites": [Site("a", 0, 0, points=1.5)]}, "a: points=1.5"),
        ({"evs": [EV("ev", "a", p_max_kw=-1)]}, "ev: p_max_kw=-1"),
        ({"evs": [EV("ev", "a", soc_kwh=50.0)]}, "ev: soc_kwh=50.0"),
        ({"evs": [EV("ev", "a", trips=[Trip(3, 4, 1.0)])]}, "ev: trips[0].depart=3"),
        ({"evs": [EV("ev", "a", trips=[Trip(0.5, 1, 1.0)])]}, "trips[0].depart=0.5"),
        ({"evs": [EV("ev", "a", trips=[Trip(0, 1.5, 1.0)])]}, "trips[0].back=1.5"),
        ({"evs": [EV("ev", "a", trips=[Trip(0, 1, math.inf)])]}, "trips[0].km=inf"),
        ({"prices": [0.3, math.nan]}, "prices[1]=nan"),
    ],
)
def test_bad_inputs_are_rejected_with_field_and_value(world, message):
    kwargs = {"sites": [Site("a", 0.0, 0.0)], "evs": [], "steps": 2, **world}
    with pytest.raises(ValueError, match=re.escape(message)):
        EVFleetBehavior(**kwargs)


async def test_the_example_agent_copes_with_an_ev_without_trips_left():
    sun_chaser = runpy.run_path(str(EXAMPLE))["SunChaser"]
    fleet = two_sites(EV("ev", "a", soc_kwh=10.0))
    world = create_world(environment=DefaultEnvironment(behavior=fleet))
    world.register(sun_chaser(), suggested_aid="ev", device="ev")
    async with world:
        await world.step_until(fleet.steps * fleet.dt_s)
    assert len(fleet.net) == fleet.steps


async def test_the_numbers_quoted_in_the_docs():
    six = EVFleetBehavior.street_grid()
    await run(six, six.steps)
    assert six.kpis()["peak_import_kw"] == pytest.approx(38.6, abs=0.05)
    evening = [e for e in six.evs.values() if any(t.need_kwh == 24.0 for t in e.trips)]
    assert len(evening) == 2

    example = runpy.run_path(str(EXAMPLE))
    fcfs = await example["one_day"](Agent)
    smart = await example["one_day"](example["SunChaser"])
    assert fcfs["peak_import_kw"] == pytest.approx(45.6, abs=0.05)
    assert smart["peak_import_kw"] == pytest.approx(31.3, abs=0.05)
    assert fcfs["unmet_kwh"] == pytest.approx(5.6, abs=0.05)
    assert smart["unmet_kwh"] == pytest.approx(10.7, abs=0.05)
    assert smart["local_imbalance_kwh"] < fcfs["local_imbalance_kwh"]
