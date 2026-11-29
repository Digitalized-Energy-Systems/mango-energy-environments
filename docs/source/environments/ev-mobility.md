# EV fleet

```{env-card} mango_energy_environments.EVFleetBehavior
:part: overview
```

## When to use it

Use it when your question depends on *where* energy is: EVs as mobile storage, charging places
that are scarce, or the time and energy it takes to get there. EVs drive between charging
sites, on mango's `Area2D` space, and help only where they are parked.

The feeder is a copper plate: there are no voltages or line limits.
Locality shows up in the net of every site and in the KPI `local_imbalance_kwh`. For questions
about voltages and line loading, use a power-flow environment instead.

## Space, movement and sites

**Space.** `behavior.space` is a mango `Area2D`. Positions are in metres and keyed by device
name, so an agent registered under the name of its EV, site or battery has that device's
position. Pass the space to the world to use `agents_within` and `distance` on your agents:

```python
from mango import DefaultEnvironment, create_world

world = create_world(
    environment=DefaultEnvironment(space=behavior.space, behavior=behavior)
)
# agents within 10 m: the bound EVs and the battery at the site
near = behavior.space.agents_within(site_agent, 10.0, world.agents.values())
```

The environment keeps its own positions, so it also runs in a world without that space.

:::{warning}
Move EVs only with `drive_to`. `space.move` or `space.move_toward` on an EV's agent changes its
position without the environment noticing: it still counts as parked at its old site.
:::

**Sites** are places such as a car park next to a building. A site has a position, `points`
charging points with up to `point_kw` each, and its own load and PV per interval. Its net is
PV − load + the power of the EVs and batteries there (> 0 = surplus). The feeder net is the sum
of the site nets.

**Driving.** `act(ev, "drive_to", site)` sends an EV to a site; it leaves its current site at
once. In every interval the environment moves it `speed_m_s · dt_s` metres toward the site in a
straight line (`Area2D.move_toward`) and takes `kwh_per_km` per kilometre from its battery. A
driving EV neither charges nor feeds back. An EV that arrives during an interval charges for the
rest of it. An EV with an empty battery stops where it is.

**Charging points.** A parked EV charges or feeds back only with a point. In every interval, the
EVs at a site that want power get the points in the order they arrived: first come, first served.
EVs that arrive during the same interval queue by their arrival time. An EV with setpoint 0 does not take a point, so it leaves it to the next one. Until an agent sets
a setpoint, an EV charges at full power until it is full. That is the uncontrolled baseline.

**Trips.** Owners have trips (`Trip(depart, back, km, need_kwh)`, in whole intervals). A trip
starts and ends at the EV's home site. At the start of interval `depart`, an EV that is not
parked at home misses the trip, and the trip's whole need counts as unmet. An EV that is parked
at home leaves the area and uses `km · kwh_per_km`; any charge it has below `need_kwh`, or below
the trip's energy if that is larger, counts as unmet energy. While away,
`drive_to` raises a `ValueError` (check `state["away_until"]` first); a `regulate` is accepted
and applies after the EV's return. Its position is `(inf, inf)`, so `agents_within` does not
find it. It is back home at the start of interval `back`. A trip with `depart = steps` counts
the charge missing at the end of the run, like the 32 kWh the owners of the scenario want for
the next day; a later `depart` raises a `ValueError`.

**Stationary batteries** sit at one site and need no point. They are idle until an agent sets a
setpoint.

Build your own world from these parts:

```python
from mango_energy_environments.environments.ev_mobility import (
    EV,
    EVFleetBehavior,
    Site,
    StationaryBattery,
    Trip,
)

behavior = EVFleetBehavior(
    sites=[
        Site("home", 0, 0, points=1, load_kw=[3.0] * 96),
        Site("work", 4000, 0, points=2, pv_kw=[8.0] * 96),
    ],
    evs=[EV("car", "home", soc_kwh=20.0, v2g=True, trips=[Trip(32, 68, 30.0)])],
    batteries=[StationaryBattery("battery", "home", capacity_kwh=10.0, p_max_kw=5.0)],
    dt_h=0.25,
    steps=96,
)
```

The constructor raises a `ValueError` for a world without sites and, naming the device, field
and value, for parameters that would break the physics: a state of charge outside
`[0, capacity_kwh]`; a negative capacity, power or `kwh_per_km`; a speed ≤ 0; a number of points
that is not a whole number ≥ 0; a load or PV value that is negative or not finite; a price that
is not finite; a trip `km` or `need_kwh` that is negative or not finite; trip intervals that are
not whole numbers, not sorted, overlap, or depart after `steps`
(`car: trips[0].depart=100 must be a whole interval in [0, steps=96]: …`).

## Binding agents

`entities()` offers one entity per site, EV and stationary battery. The agent id is the device
name, and `bind={"device": name}`:

```python
world.register(agent, suggested_aid="ev_0", device="ev_0")
```

{func}`~mango_energy_environments.contract.install_agents` does this for every entity. Its
`entity.kind` (`"ev"`, `"site"` or `"battery"`) tells the device types apart; return `None` to
leave an entity without an agent:

```python
from mango_energy_environments import install_agents

install_agents(world, lambda entity: SunChaser() if entity.kind == "ev" else None)
```

Register agents under the device name, because the space finds positions by agent id. Agents without a device,
such as a coordinator, read the public observations. In a world with the space, mango gives
them a random position; set one with `space.move(agent, Position2D(x, y))` if it matters.

Every installed agent observes and acts through its port, `self.port`. To act once per
interval, an agent compares the public observation `interval` in its `on_step` with the
interval it last acted in, as the example below does; see {doc}`../guide/interval-environments`.
What it sets there counts for the current interval, but a message it sends is handled in the
next one: agents that negotiate, e.g. charging slots, agree during interval `k` on `k + 1`.

## Observations and actions

```{env-card} mango_energy_environments.EVFleetBehavior
:part: entities
```

EVs and stationary batteries share the keys `capacity`, `p_max`, `wear` (in `params`) and `soc`
(in `state`) with the feeder's `Battery`, so one battery agent runs on all of them. Once an agent
has set a setpoint, the EV follows it until the agent sends `port.act("release")`; then it
charges uncontrolled again. `drive_to` with anything but a site name raises a `ValueError`, and
so do `regulate` and `schedule` with a value that is not a finite number (NaN, ±inf, `None`, a
string).

An EV's `state` tells it whether it got a charging point in the last interval (`plugged`) and
its place in the queue of its site (`queue_pos`). `sites`, `distance_m` and `travel_h` are
shared by all agents and read-only: writing to them raises a `TypeError`. Otherwise they are
`dict`s, also for JSON and pickle; `dict(x)` gives a copy to change (`copy.deepcopy(x)` for
`sites`, whose site dicts are read-only, too).

## Public observations

```{env-card} mango_energy_environments.EVFleetBehavior
:part: public
```

`residual` contains only the sites' load and PV. EVs and batteries are the controllable devices,
so they are not in it.

## KPIs

```{env-card} mango_energy_environments.EVFleetBehavior
:part: kpis
```

The feeder KPIs (`peak_import_kw`, `import_kwh`) see only the sum of the sites. An EV that
charges at the office and feeds back at the flats changes the feeder net only through the time
shift; `local_imbalance_kwh` also counts what happens at each site. `driven_m`, `driving_kwh`,
`unmet_kwh` and `missed_trips` are the price of mobility. The KPI `energy_cost_eur` prices the
whole feeder net, site loads and PV included, with `prices`. The run's record has `power` per
device (for a site, its net), `net` and `cost` (wear) per interval, `states` (the `state` of
every EV and battery at the end of each interval, before trips depart: its state of charge and
where it is), `unmet_kwh` per EV and `energy_cost_eur` per EV and battery (its own power at the
prices, Σ −power · price · dt_h; NaN without prices).

## Scenarios

`EVFleetBehavior.street_grid()` builds a ready world: three sites on a street grid of
5 km × 2.3 km, one day in 15-minute intervals. The price is 0.30 EUR/kWh, 0.18–0.21 around
noon and 0.38–0.42 in the evening.

| Site | Position (m) | Points | Load | PV peak |
|---|---|---|---|---|
| `flats` | (1250, 1165) | 2 | 12 kW × a household daily shape, evening peak 21.6 kW | 8 kW |
| `office` | (3750, 2335) | 1 | 10 kW from 8 to 18 h, otherwise 2 kW | 30 kW |
| `market` | (5000, 0) | 1 | 6 kW from 8 to 18 h, otherwise 1 kW | 10 kW |

At noon the office has a PV surplus of about 20 kW, while the flats import. EV `ev_i` (40 kWh,
7 kW, V2G, 0.18 kWh/km, 6 m/s) lives at site `i % 3` (0 = flats, 1 = office, 2 = market) and
is full at midnight. Its owner commutes with probability 0.7 (30–80 km, out in the morning and
back in the afternoon) and otherwise runs an errand around noon. With probability 0.5 the owner
also takes an evening trip and needs 24 kWh for it (2 of 6 owners with seed 0). Every owner
wants 32 kWh at midnight for the next day.

| Parameter | Default | Meaning |
|---|---|---|
| `evs` | 6 | Number of EVs; `evs=7` has the six EVs of `evs=6` and one more |
| `points` | `(2, 1, 1)` | Points at flats, office and market |
| `battery_kwh` | 0 | A stationary battery (7 kW, full) at the flats |
| `speed_m_s` | 6.0 | Speed of every EV, about 22 km/h in town |
| `dt_h` | 0.25 | Interval length in hours; the day has `round(24 / dt_h)` intervals, trip times are rounded to them |
| `seed` | 0 | Seed of the trips |

`street_grid(7)` and `street_grid(6, battery_kwh=40)` add the same storage (40 kWh, 7 kW) to
the six EVs: once mobile as `ev_6`, once stationary at the flats, where `ev_6` lives, too.

Without agents, every EV charges first come, first served. The feeder peaks at 38.6 kW with
6 EVs and at 45.6 kW with 20 EVs, at 19 h, when the returned commuters charge on top of the
flats' evening peak.

A behavior runs once: putting it into a second world raises a `RuntimeError`, so call
`street_grid()` again for every run, as the example does.

## Example

Twenty EVs share four points. A `SunChaser` charges at full power at a site with PV surplus,
if its next trip leaves time to drive there and back. Otherwise it charges at home, spread
evenly so that it has what the trip needs an hour before departure. The feeder peak drops from 45.6 to 31.3 kW, and the local
imbalance drops, too. However, the unmet energy grows from 5.6 to 10.7 kWh: EVs that charge
slowly hold their point longer, and others queue behind them. That is where negotiating
charging slots comes in.

```{literalinclude} ../../../examples/ev_mobility.py
:language: python
```

## API

{class}`~mango_energy_environments.EVFleetBehavior`,
{class}`~mango_energy_environments.environments.ev_mobility.Site`, {class}`~mango_energy_environments.environments.ev_mobility.EV`,
{class}`~mango_energy_environments.environments.ev_mobility.Trip` and
{class}`~mango_energy_environments.environments.ev_mobility.StationaryBattery` in the
[API reference](../reference/environments.md#ev-mobility).
