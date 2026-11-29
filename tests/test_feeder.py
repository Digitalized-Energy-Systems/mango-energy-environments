"""FeederBehavior: device models, reference numbers, the exchange and KPIs."""

import math

import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.environments.feeder import (
    Battery,
    Electrolyser,
    FeederBehavior,
    FlexibleLoad,
    Generator,
    HeatPump,
    Household,
    PVPlant,
    clear_merit_order,
    feeder_ring,
    flex_feeder,
    pv_profile,
    quadratic_five,
)


def contract_behavior(request):
    return flex_feeder(market="uniform")


def run_steps(device, setpoints, dt_h=1.0):
    powers = []
    for k, setpoint in enumerate(setpoints):
        device.setpoint = setpoint
        powers.append(device.step(k, dt_h))
    return powers


def test_heat_pump_thermostat_heats_from_low_until_full():
    hp = HeatPump(
        "hp",
        p_max=1.0,
        cop=3.0,
        capacity_kwh=10.0,
        heat_demand=[1.0] * 6,
        heat_kwh=3.0,
        loss=0.0,
    )
    assert run_steps(hp, [None] * 6) == [0.0, -1.0, -1.0, -1.0, -1.0, 0.0]
    assert hp.state() == {"heat_kwh": 9.0, "unmet_heat_kwh": 0.0}


def test_heat_pump_keeps_its_limits_and_counts_unmet_heat():
    hp = HeatPump(
        "hp",
        p_max=2.0,
        cop=3.0,
        capacity_kwh=10.0,
        heat_demand=[0.0, 1.0],
        heat_kwh=9.0,
        loss=0.1,
    )
    assert run_steps(hp, [-5.0]) == [
        pytest.approx(-(10.0 - 9.0 + 0.9) / 3.0)
    ]  # room in the tank
    assert run_steps(hp, [5.0]) == [0.0]  # cannot feed in
    hp = HeatPump(
        "hp",
        p_max=2.0,
        cop=3.0,
        capacity_kwh=10.0,
        heat_demand=[1.0],
        heat_kwh=0.5,
        loss=0.0,
        penalty=2.0,
    )
    assert run_steps(hp, [0.0]) == [0.0]
    assert hp.state()["unmet_heat_kwh"] == 0.5 and hp.cost(0.0, 1.0) == 1.0


def test_electrolyser_follows_demand_within_its_load_range():
    def make(h2_kg=1.0, demand=0.05):
        return Electrolyser(
            "el",
            p_min=1.0,
            p_max=5.0,
            kwh_per_kg=50.0,
            storage_kg=2.0,
            h2_demand=[demand],
            h2_kg=h2_kg,
        )

    el = make()
    assert run_steps(el, [None]) == [-2.5] and el.h2_kg == pytest.approx(1.0)
    assert run_steps(make(), [-0.4]) == [-1.0]  # below p_min: runs at p_min
    assert run_steps(make(), [-9.0]) == [-5.0]
    assert run_steps(make(h2_kg=2.0), [-4.0]) == [
        pytest.approx(-2.5)
    ]  # until the storage is full
    assert run_steps(make(h2_kg=1.99, demand=0.0), [-4.0]) == [0.0]  # no room for p_min
    el = make(h2_kg=0.02)
    assert run_steps(el, [0.0]) == [0.0]
    assert el.state()["unmet_h2_kg"] == pytest.approx(0.03)
    assert el.cost(0.0, 1.0) == pytest.approx(0.3)


def test_flexible_load_runs_early_and_counts_what_is_missing_at_the_deadline():
    job = FlexibleLoad(
        "job", energy_kwh=12.0, p_max=5.0, start=1, deadline=2, penalty=1.5
    )
    assert run_steps(job, [None] * 4) == [0.0, -5.0, -5.0, 0.0]
    assert job.state() == {"remaining_kwh": 2.0, "unmet_flex_kwh": 2.0}
    job = FlexibleLoad("job", energy_kwh=6.0, p_max=5.0, start=0, deadline=1)
    assert run_steps(job, [-2.0, -9.0]) == [-2.0, -4.0]
    assert job.cost(-4.0, 1.0) == 0.0 and job.unmet_flex_kwh == 0.0


class Reflexive(Agent):
    """A reflexive battery controller: covers the deficit of the last interval."""

    def __init__(self):
        super().__init__()
        self.k = None

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is None or k == self.k:
            return
        self.k = k
        net = self.port.observe("net")
        if net is not None:
            self.port.act("regulate", -(net - self.port.observe("power")))


async def run_day(feeder, agents):
    world = create_world(environment=DefaultEnvironment(behavior=feeder))
    for name, agent in agents.items():
        world.register(
            agent, suggested_aid=name, device=name if feeder.has_device(name) else None
        )
    async with world:
        await world.step_until(feeder.steps * feeder.dt_s)
    return feeder


async def test_feeder_ring_with_reflexive_batteries_gives_the_reference_numbers():
    # reference values from an independent implementation of the same feeder and controller
    net = [-8.7, -3.83, -6.96, -6.96, -7.83, -10.44, -15.66, -17.19, -10.38, -0.81, 4.27, -0.63,
           -0.4, 1.77, 4.48, 0.93, -6.02, -10.19, -22.58, -27.32, -27.84, -22.62, -17.4, -12.18]  # fmt: skip
    battery_1 = [
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        -3,
        -2.37,
        -1.97,
        -0.66,
        0,
        0,
        3,
        3,
        2,
        0,
        0,
        0,
        0,
    ]
    battery_4 = [
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        -4,
        -3.37,
        -2.63,
        0,
        0,
        0,
        4,
        4,
        2,
        0,
        0,
        0,
        0,
    ]
    feeder = await run_day(
        feeder_ring(), {"battery_1": Reflexive(), "battery_4": Reflexive()}
    )
    assert feeder.net == pytest.approx(net, abs=1e-9)
    assert feeder.power["battery_1"] == pytest.approx(battery_1, abs=1e-9)
    assert feeder.power["battery_4"] == pytest.approx(battery_4, abs=1e-9)
    assert feeder.cost == [0.0] * 24
    assert feeder.observe("battery_1", "params") == {
        "capacity": 8.0,
        "p_max": 3.0,
        "wear": 0.0,
    }


async def test_quadratic_five_starts_at_the_initial_outputs():
    feeder = await run_day(quadratic_five(), {})
    assert feeder.power["gen_1"] == [12.0, 12.0] and feeder.net == [0.0, 10.0]
    # reference value from an independent implementation, with EUR/MWh coefficients in EUR/kWh
    assert feeder.cost[0] == pytest.approx(0.80856)


def test_clear_merit_order_covers_a_fixed_need_from_the_cheapest_offer():
    offers = {
        "b0": [(3.0, 0.04)],
        "b3": [(2.0, 0.05)],
        "b2": [(2.5, 0.075)],
        "car": [(7.0, 0.14)],
    }
    trades, price = clear_merit_order({**offers, "need": [(-6.0, math.inf)]})
    assert trades == [
        ("b0", "need", 3.0, 0.04),
        ("b3", "need", 2.0, 0.05),
        ("b2", "need", 1.0, 0.075),
    ]
    assert price == 0.075
    assert clear_merit_order({"s": [(1.0, 0.3)], "b": [(-1.0, 0.2)]}) == ([], None)


def market_feeder(market):
    hp = HeatPump(
        "hp", p_max=2.0, cop=3.0, capacity_kwh=10.0, heat_demand=[0.0]
    )  # thermostat would heat
    devices = [
        Generator("gen_a", p_max=4.0, b=0.10),
        Generator("gen_b", p_max=4.0, b=0.20),
        Household("house", [5.0]),
        hp,
    ]
    return FeederBehavior(devices, dt_h=1.0, steps=1, prices=[0.30], market=market)


class OneBid(Agent):
    def __init__(self, bid):
        super().__init__()
        self.bid = bid

    def on_step(self, env, clock, step_size_s):
        if self.port.observe("interval") == 0:
            self.port.act("bid", self.bid)


@pytest.mark.parametrize(
    "market, revenue, mean_price",
    [
        ("uniform", {"gen_a": 0.8, "gen_b": 0.2, "house": -1.0, "hp": 0.0}, 0.20),
        ("pay-as-bid", {"gen_a": 0.4, "gen_b": 0.2, "house": -0.6, "hp": 0.0}, 0.12),
    ],
)
async def test_exchange_awards_are_binding_and_paid_under_the_rule(
    market, revenue, mean_price
):
    bids = {
        "gen_a": [(4.0, 0.10)],
        "gen_b": [(4.0, 0.20)],
        "house": [(-5.0, 0.40)],
        "hp": [(-2.0, 0.15)],
    }
    feeder = await run_day(
        market_feeder(market), {name: OneBid(bid) for name, bid in bids.items()}
    )
    assert feeder.trades == [
        (0, "gen_a", "house", 4.0, 0.10 if market == "pay-as-bid" else 0.20),
        (0, "gen_b", "house", 1.0, 0.20),
    ]
    assert {name: p[0] for name, p in feeder.power.items()} == {
        "gen_a": 4.0,
        "gen_b": 1.0,
        "house": -5.0,
        "hp": 0.0,
    }
    assert feeder.revenue == pytest.approx(revenue)
    assert feeder.device_cost == {
        "gen_a": [pytest.approx(0.4)],
        "gen_b": [pytest.approx(0.2)],
        "house": [0.0],
        "hp": [0.0],
    }
    assert (
        feeder.observe("gen_b", "award_kw") == 1.0
        and feeder.observe("hp", "award_kw") == 0.0
    )
    assert feeder.observe("hp", "clearing_price") == 0.20
    kpis = feeder.kpis()
    assert kpis["traded_kwh"] == 5.0 and kpis["trade_price"] == pytest.approx(
        mean_price
    )
    assert kpis["cost_eur"] == pytest.approx(0.6) and kpis[
        "welfare_eur"
    ] == pytest.approx(-0.6)


async def test_bids_are_checked_and_need_a_market():
    feeder = market_feeder(None)
    world = create_world(environment=DefaultEnvironment(behavior=feeder))
    world.register(Agent(), suggested_aid="gen_a", device="gen_a")
    async with world:
        assert not feeder.has_action("gen_a", "bid")
        with pytest.raises(KeyError, match="market="):
            feeder.act("gen_a", "bid", [(1.0, 0.1)])
    feeder = market_feeder("uniform")
    world = create_world(environment=DefaultEnvironment(behavior=feeder))
    world.register(Agent(), suggested_aid="house", device="house")
    async with world:
        for bad in (1.0, [1.0, 0.1], [(math.inf, 0.1)], [(5.0, math.inf)]):
            with pytest.raises(ValueError, match="pairs"):
                feeder.act("house", "bid", bad)
        with pytest.raises(ValueError, match="itself"):
            feeder.act("house", "bid", [(2.0, 0.1), (-2.0, 0.5)])
        feeder.act("house", "bid", [(2.0, 0.5), (-2.0, 0.1)])
        feeder.act("house", "bid", [(-1.0, math.inf)])
        with pytest.raises(KeyError):
            feeder.act("house", "regulate", 1.0)
        assert feeder.observe("house", "forecast_kw") == [-5.0]


async def test_kpis_without_agents():
    devices = [
        PVPlant("pv", [2.0, 0.0]),
        Household("house", [3.0, 1.0]),
        Battery("bat", capacity=1.0, p_max=1.0, soc=1.0),
    ]
    feeder = await run_day(FeederBehavior(devices, steps=2, prices=[0.3, 0.2]), {})
    kpis = feeder.kpis()
    assert kpis["welfare_eur"] == pytest.approx(-0.3 - 0.2)
    assert kpis["max_imbalance_kw"] == 1.0 and kpis["imbalance_kwh"] == 2.0
    assert kpis["traded_kwh"] == 0.0 and math.isnan(kpis["trade_price"])
    assert feeder.grid_eur == {
        "pv": pytest.approx([0.6, 0.0]),
        "house": pytest.approx([-0.9, -0.2]),
        "bat": [0.0, 0.0],
    }
    assert flex_feeder().kpis()["unmet_heat_kwh"] == 0.0


def test_prices_must_cover_the_horizon():
    house = Household("house", [1.0] * 24)
    with pytest.raises(ValueError, match="12 prices for 24 intervals"):
        FeederBehavior([house], steps=24, prices=[0.3] * 12)
    assert FeederBehavior([house], steps=2, prices=[0.1, 0.2, 0.3]).prices == [0.1, 0.2]


def test_device_names_must_be_unique_and_the_market_known():
    with pytest.raises(ValueError, match="unique"):
        FeederBehavior([Household("h", [1.0]), Household("h", [1.0])], steps=1)
    with pytest.raises(ValueError, match="market"):
        FeederBehavior([Household("h", [1.0])], steps=1, market="p2p")


@pytest.mark.parametrize(
    "devices, bids, trades, revenue, grid, undelivered",
    [
        (  # an empty battery lifts the uniform price, then buys what it sold from the grid
            [
                PVPlant("pv", [3.0]),
                Battery("bat", capacity=10.0, p_max=5.0, soc=0.0),
                Household("house", [5.0]),
            ],
            {"pv": [(3.0, 0.05)], "bat": [(2.0, 0.29)], "house": [(-5.0, 0.30)]},
            [(0, "pv", "house", 3.0, 0.29), (0, "bat", "house", 2.0, 0.29)],
            {"pv": 0.87, "bat": 0.58, "house": -1.45},
            {"pv": 0.0, "bat": -0.6, "house": 0.0},
            2.0,
        ),
        (  # a household buys 5 kW and takes 1 kW: the generator is paid for its award
            [Generator("gen", p_max=5.0, b=0.2), Household("house", [1.0])],
            {"gen": [(5.0, 0.2)], "house": [(-5.0, 0.3)]},
            [(0, "gen", "house", 5.0, 0.2)],
            {"gen": 1.0, "house": -1.0},
            {"gen": 0.0, "house": 1.2},
            4.0,
        ),
        (  # a nearly full battery buys more than it can take and sells the rest to the grid
            [
                Generator("gen", p_max=4.0, b=0.1),
                Battery("bat", capacity=10.0, p_max=3.0, soc=9.0),
            ],
            {"gen": [(4.0, 0.1)], "bat": [(-4.0, 0.5)]},
            [(0, "gen", "bat", 4.0, 0.1)],
            {"gen": 0.4, "bat": -0.4},
            {"gen": 0.0, "bat": 0.9},
            3.0,
        ),
    ],
)
async def test_awards_are_paid_in_full_and_deviations_settled_at_the_grid_price(
    devices, bids, trades, revenue, grid, undelivered
):
    feeder = FeederBehavior(devices, steps=1, prices=[0.30], market="uniform")
    await run_day(feeder, {name: OneBid(bid) for name, bid in bids.items()})
    assert feeder.trades == trades
    assert feeder.revenue == pytest.approx(revenue)
    assert {n: sum(v) for n, v in feeder.grid_eur.items()} == pytest.approx(grid)
    kpis = feeder.kpis()
    assert kpis["traded_kwh"] == pytest.approx(sum(t[3] for t in trades))
    assert kpis["undelivered_kwh"] == pytest.approx(undelivered)
    assert kpis["welfare_eur"] == pytest.approx(
        sum(map(sum, feeder.grid_eur.values())) + kpis["storage_eur"] - kpis["cost_eur"]
    )


async def test_welfare_values_the_change_in_stored_energy_at_the_mean_price():
    battery = Battery("bat", capacity=4.0, p_max=2.0, soc=2.0, wear=0.05)
    battery.setpoint = 2.0  # sells its charge in interval 0
    hp = HeatPump(
        "hp", p_max=1.0, cop=3.0, capacity_kwh=10.0, heat_demand=[0.0, 0.0], loss=0.0
    )  # the thermostat heats the empty tank
    el = Electrolyser(
        "el",
        p_min=1.0,
        p_max=5.0,
        kwh_per_kg=50.0,
        storage_kg=2.0,
        h2_demand=[0.0, 0.0],
    )
    el.setpoint = -1.0
    feeder = await run_day(
        FeederBehavior([battery, hp, el], steps=2, prices=[0.4, 0.2]), {}
    )
    assert feeder.net == [0.0, -2.0]
    kpis = feeder.kpis()
    # battery -2 kWh, tank +6 kWh heat = +2 kWh at COP 3, storage +0.04 kg = +2 kWh
    assert kpis["storage_eur"] == pytest.approx(2.0 * 0.3)
    assert kpis["welfare_eur"] == pytest.approx(-2.0 * 0.2 - 2.0 * 0.05 + 0.6)


class Constant(Agent):
    def __init__(self, setpoint):
        super().__init__()
        self.setpoint = setpoint

    def on_step(self, env, clock, step_size_s):
        if self.port.observe("interval") == 0:
            self.port.act("regulate", self.setpoint)


async def test_draining_the_batteries_does_not_raise_welfare():
    idle = await run_day(flex_feeder(new_devices=False), {})
    batteries = [n for n, m in idle.models.items() if isinstance(m, Battery)]
    drained = await run_day(
        flex_feeder(new_devices=False), {n: Constant(100.0) for n in batteries}
    )
    assert all(drained.models[n].soc == 0.0 for n in batteries)
    assert drained.kpis()["welfare_eur"] < idle.kpis()["welfare_eur"]


def test_residual_reads_do_not_recompute_the_forecasts():
    calls = []

    class Counting(Household):
        def forecast(self, k):
            calls.append(k)
            return super().forecast(k)

    feeder = FeederBehavior([Counting("house", [1.0] * 24)], steps=24)
    for _ in range(10):
        assert feeder.observe("anyone", "residual") == [1.0] * 24
    assert len(calls) == 24


@pytest.mark.parametrize(
    "device, match",
    [
        (Household("house", [1.0] * 12), "house: profile has 12 values for 24"),
        (
            HeatPump("hp", p_max=1.0, cop=3.0, capacity_kwh=1.0, heat_demand=[0.0]),
            "hp: heat_demand has 1 values for 24",
        ),
        (
            FlexibleLoad("job", energy_kwh=100.0, p_max=1.0, start=0, deadline=30),
            "job: deadline 30 is after the last interval 23",
        ),
        (
            FlexibleLoad("job", energy_kwh=1.0, p_max=1.0, start=5, deadline=3),
            "job: needs 0 <= start <= deadline",
        ),
        (
            FlexibleLoad("job", energy_kwh=1.0, p_max=1.0, start=-1, deadline=3),
            "job: needs 0 <= start <= deadline",
        ),
    ],
)
def test_device_data_must_cover_the_horizon(device, match):
    with pytest.raises(ValueError, match=match):
        FeederBehavior([device], steps=24)


@pytest.mark.parametrize(
    "edit, match",
    [
        ({"flex_load": {"deadline": 30}}, "flex_load: deadline 30 is after"),
        ({"heat_pump": {"heat_demand": [1.0] * 10}}, "heat_pump: heat_demand has 10"),
    ],
)
async def test_devices_edited_after_construction_are_checked_when_the_run_starts(
    edit, match
):
    feeder = flex_feeder()
    for name, attributes in edit.items():
        for attribute, value in attributes.items():
            setattr(feeder.models[name], attribute, value)
    with pytest.raises(ValueError, match=match):
        await run_day(feeder, {})


async def test_pv_profile_and_scenarios_take_shorter_intervals():
    quarter = pv_profile(8.0, dt_h=0.25)
    assert len(quarter) == 96 and quarter[::4] == pv_profile(8.0)
    assert quarter[49] == round(8.0 * math.sin(math.pi * (12.25 - 6) / 12), 2)
    hourly, feeder = flex_feeder(), flex_feeder(dt_h=0.25)
    assert (feeder.steps, feeder.dt_h, feeder.prices[::4]) == (96, 0.25, hourly.prices)
    job = feeder.models["flex_load"]
    assert (job.start, job.deadline) == (32, 71)
    assert feeder.models["house_0"].profile[::4] == hourly.models["house_0"].profile
    assert feeder_ring(dt_h=0.5).steps == 48
    with pytest.raises(ValueError, match="dt_h"):
        flex_feeder(dt_h=0.3)
    await run_day(feeder, {})
    assert feeder.kpis()["unmet_flex_kwh"] == 0.0
