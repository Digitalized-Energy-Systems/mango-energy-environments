# EV fleet

```{env-card} mango_energy_environments.EVFleetBehavior
:part: overview
```

## When to use it

Use it when your question depends on *where* energy is: EVs as mobile storage, scarce charging
points, or the time and energy it takes to drive somewhere. An EV helps only at the site where it
is parked. There is no grid between the sites, so no voltages or line limits: for those, use the
[power flow](power-flow.md) environment. For devices that stay in place, or market rules, use the
[feeder](feeder.md) environment.

## How it works

The world consists of sites, EVs and stationary batteries on mango's `Area2D` space, with
positions in metres. Time advances in intervals of `dt_h` hours. At the end of each interval the
environment:

1. moves every EV with a drive target toward it and takes the energy for the way from its battery;
2. parks the EVs that arrived; they charge for the rest of the interval;
3. gives each site's charging points to the parked EVs in arrival order and applies their
   setpoints and those of the batteries;
4. computes the net of every site (PV − load + the EVs and batteries there, > 0 = surplus) and
   the sum of the site nets;
5. brings EVs back from trips and lets due trips depart, at the start of the next interval.

### Sites

A site is a place such as a car park next to a building. It has a position, `points` charging
points of up to `point_kw` each, and its own load and PV per interval.

### Driving

`port.act("drive_to", site)` sends an EV to a site, and it leaves its current site at once. Each
interval it moves `speed_m_s · dt_s` metres in a straight line and uses `kwh_per_km` per
kilometre. A driving EV neither charges nor feeds back; one with an empty battery stops where it
is.

`behavior.space` keys positions by device name. Pass it to the world,
`DefaultEnvironment(space=behavior.space, behavior=behavior)` as in the [example](#example), to
use `agents_within` and `distance` on your agents, e.g. to find the EVs at a site. Without it,
the environment still keeps its own positions.

:::{warning}
Move EVs only with `drive_to`. `space.move` or `space.move_toward` on an EV's agent changes its
position without the environment noticing: it still counts as parked at its old site.
:::

### Charging points

A parked EV charges or feeds back only with a point. Each interval, the EVs at a site that want
power get the points in the order they arrived: first come, first served. An EV with setpoint 0,
or a full one, leaves its point to the next. Without an agent, or after `release`, an EV charges
at full power until it is full: the uncontrolled baseline. Stationary batteries need no point
and stay idle until an agent sets a setpoint.

### Trips

Owners have trips, `Trip(depart, back, km, need_kwh)` in whole intervals, that start and end at
the EV's home site. At the start of interval `depart`:

- an EV parked at home leaves the area and uses `km · kwh_per_km`. The charge it lacks of
  `need_kwh`, or of the trip's energy if that is larger, counts as unmet;
- any other EV misses the trip, and the trip's whole need counts as unmet.

While away, the EV is at `(inf, inf)`, so `agents_within` does not find it, and `drive_to`
raises a `ValueError` (check `state["away_until"]`). It is back home at the start of interval
`back`. A trip with `depart = steps` checks the charge at the end of the run, for example what
the owner needs for the next day.

### Building your own world

```python
from mango_energy_environments import EVFleetBehavior
from mango_energy_environments.environments.ev_mobility import (
    EV,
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

The constructor rejects parameters that would break the physics with a `ValueError` that names
the device, field and value.

## Binding agents

`entities()` offers one entity per site, EV and stationary battery. The agent id is the device
name, and `bind={"device": name}`. Register agents under that name, because the space finds
positions by agent id:

```python
world.register(agent, suggested_aid="ev_0", device="ev_0")
```

{func}`~mango_energy_environments.contract.install_agents` does this for every entity;
`entity.kind` (`"ev"`, `"site"` or `"battery"`) tells them apart, and returning `None` leaves an
entity without an agent.

An agent without a device, such as a coordinator, reads only the public observations. In a world
with the space, mango gives it a random position; set one with `space.move` if it matters.

## Observations and actions

```{env-card} mango_energy_environments.EVFleetBehavior
:part: entities
```

To act once per interval, an agent compares the public observation `interval` in its `on_step`
with the interval it last acted in (see {doc}`../guide/interval-environments`). A setpoint counts
for the current interval and holds until the agent changes it or, for an EV, sends `release`. A
message sent from `on_step` without a communication delay is handled in the next interval, so
agents that negotiate, e.g. charging slots, agree during interval `k` on `k + 1`; with a delay,
it can arrive within `k`.

EVs and stationary batteries share `capacity`, `p_max`, `wear` and `soc` with the `Battery` of
the {doc}`feeder environment <feeder>`, so one battery agent runs on all of them. `sites`,
`distance_m` and `travel_h` are shared by all agents and read-only; `dict(x)` gives a copy to
change (`copy.deepcopy(x)` for `sites`).

## Public observations

```{env-card} mango_energy_environments.EVFleetBehavior
:part: public
```

`residual` holds only the sites' load and PV, not the EVs and batteries, which are the
controllable devices.

## Events

```{env-card} mango_energy_environments.EVFleetBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.EVFleetBehavior
:part: kpis
```

`peak_import_kw` and `import_kwh` see only the sum of the site nets, so an EV that moves energy
between sites changes them only through the time shift; `local_imbalance_kwh` sees each site.
The run's record holds, per interval, `power` per device (for a site, its net), `net`, `cost`
(wear) and `states` (the `state` of every EV and battery at the end of the interval, before
trips depart). Per EV it holds `unmet_kwh`, and per EV and battery `energy_cost_eur`: its own
power at the prices.

## Scenarios

`EVFleetBehavior.street_grid()` builds a ready world: one day in 15-minute intervals, three sites
on a street grid of about 5 km, and a price that is lower around noon and higher in the evening.

```{figure} figures/ev-street-grid.svg
:alt: Map of the three sites, their load, PV and price over the day, and the trips of the six EVs.

The `street_grid()` scenario: the three sites with their straight-line distances and driving times at 6 m/s, their load and PV and the price over the day, and the trips of the six EVs with seed 0.
```

- `flats`: an apartment block with an evening peak and little PV, 2 points.
- `office`: daytime load and large PV, which leaves a surplus at noon, 1 point.
- `market`: daytime load and some PV, 1 point.

EV `ev_i` (40 kWh, 7 kW, V2G) lives at site `i % 3` and is full at midnight. Its owner commutes
in the morning or runs an errand around noon, sometimes takes an evening trip, and wants 32 kWh
at midnight for the next day. Without agents, the import peaks in the evening, when the
returned commuters charge on top of the flats' evening load.

| Parameter | Default | Meaning |
|---|---|---|
| `evs` | 6 | Number of EVs; `evs=7` has the six EVs of `evs=6` and one more |
| `points` | `(2, 1, 1)` | Points at flats, office and market |
| `battery_kwh` | 0 | A stationary battery (7 kW, full) at the flats |
| `speed_m_s` | 6.0 | Speed of every EV |
| `dt_h` | 0.25 | Interval length in hours; trip times are rounded to it |
| `seed` | 0 | Seed of the trips |

`street_grid(7)` and `street_grid(6, battery_kwh=40)` add the same storage to the six EVs: once
mobile as `ev_6`, once stationary at the flats, where `ev_6` lives.

An `EVFleetBehavior` runs once: putting it into a second world raises a `RuntimeError`, so call
`street_grid()` again for every run, as the example does.

## Example

Twenty EVs share four points. A `SunChaser` charges at full power at a site with PV surplus if
its next trip leaves time to drive there and back; otherwise it charges at home, spread so that
it has what the trip needs an hour before departure. Compared with first come, first served,
the peak import (45.6 → 31.3 kW) and the local imbalance drop, but unmet energy grows: EVs that
charge slowly hold their point longer, and others queue behind them. Negotiating charging slots
addresses that.

```{literalinclude} ../../../examples/ev_mobility.py
:language: python
```

## API

{class}`~mango_energy_environments.EVFleetBehavior`,
{class}`~mango_energy_environments.environments.ev_mobility.Site`, {class}`~mango_energy_environments.environments.ev_mobility.EV`,
{class}`~mango_energy_environments.environments.ev_mobility.Trip` and
{class}`~mango_energy_environments.environments.ev_mobility.StationaryBattery` in the
[API reference](../reference/environments.md#ev-fleet).
