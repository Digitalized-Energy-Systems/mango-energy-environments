# Feeder

```{env-card} mango_energy_environments.FeederBehavior
:part: overview
```

## When to use it

Use it when your question is about what household-scale devices can do, or how agents trade
energy, and not about grid physics: the feeder has no lines, voltages or losses. For dispatch of
a whole network over a horizon, use the [copper plate](copper-plate.md); for voltages and line
loading, the [power flow](power-flow.md); for EVs that drive between sites, the
[EV fleet](ev-mobility.md).

## How it works

A feeder is a list of devices on one copper plate. The upstream grid absorbs whatever the
devices do not balance, at the grid price of the interval. Each interval k:

1. During k, agents set setpoints (`regulate`, `schedule`) and, with a market, bids.
2. At the end of k, the exchange clears the bids, and every device steps once within its own
   limits: a controllable device at its award if it bid, else at its setpoint or, without one,
   by its default behaviour; an uncontrolled device by its profile.
3. The feeder records each device's power, cost and state, exchanges the net power with the
   upstream grid and moves on to k + 1.

### Devices

A device is a plain Python object. PV plants and households are *uncontrolled*: they follow
their profile and ignore setpoints. All other models are *controllable*. The constructors, in
argument order (`name` is also the agent id):

```python
from mango_energy_environments.environments.feeder import (
    Battery,
    Electrolyser,
    FlexibleLoad,
    Generator,
    HeatPump,
    Household,
    PVPlant,
)

PVPlant(name, profile)  # kW
Household(name, profile)  # kW, > 0
Generator(name, p_max, b, a=0.0, p_min=0.0)  # b in EUR/kWh, a in EUR/kW²h
Battery(
    name, capacity, p_max, soc=0.0, wear=0.0
)  # capacity, soc in kWh; p_max in kW; wear in EUR/kWh
HeatPump(
    name,
    p_max,
    cop,
    capacity_kwh,
    heat_demand,
    heat_kwh=0.0,
    loss=0.01,
    low=0.25,
    penalty=1.0,
)
Electrolyser(
    name, p_min, p_max, kwh_per_kg, storage_kg, h2_demand, h2_kg=0.0, penalty=10.0
)
FlexibleLoad(name, energy_kwh, p_max, start, deadline, penalty=1.0)
```

`profile`, `heat_demand` and `h2_demand` hold one value per interval; `soc`, `heat_kwh` and
`h2_kg` are the initial state.

| Model | Without an agent | State | Cost per interval |
|---|---|---|---|
| `PVPlant` | feeds in `profile[k]` | — | — |
| `Household` | consumes `profile[k]` | — | — |
| `Generator` | setpoint 0, so it runs at `p_min` | — | `(a P² + b P) dt_h` |
| `Battery` | setpoint 0: idle | `soc` | `wear · abs(P) · dt_h` |
| `HeatPump` | thermostat | `heat_kwh`, `unmet_heat_kwh` | `penalty` per kWh of unmet heat |
| `Electrolyser` | follows the hydrogen demand | `h2_kg`, `unmet_h2_kg` | `penalty` per kg of unmet hydrogen |
| `FlexibleLoad` | full power from `start` | `remaining_kwh`, `unmet_flex_kwh` | `penalty` per kWh missing at the deadline |

The heat pump draws up to `p_max` kW (setpoint `-p` draws `p`) and puts `cop` times as much heat
into a tank that loses the fraction `loss` per hour and serves `heat_demand`. Its thermostat
heats at full power once the tank falls below the fraction `low` of its capacity, until it is
full. The electrolyser is off or draws `p_min` to `p_max` kW (a setpoint between 0 and `-p_min`
runs it at `p_min`) into a hydrogen storage that serves `h2_demand`. The flexible load needs
`energy_kwh` between intervals `start` and `deadline`, both included. Demand an empty store
cannot serve, or energy still missing at the deadline, is unmet and costs `penalty`.

An agent reads its device's constructor arguments as `params` (without the initial state, `low`
and `penalty`), its current state as `state` and, for an uncontrolled device, its profile ahead
as `forecast_kw`.

### Writing your own device

Subclass `Device` and implement `step(k, dt_h)`: update the state and return the power of
interval k. Set `controllable = True` if it follows `self.setpoint`; the feeder starts from the
setpoint the device has when the feeder is created (`Device` sets 0; set `None` to start in
your default behaviour, as below). Override `cost`, `params`, `state` and `stored_kwh` as needed; unmet demand reported
in `state()` under `unmet_heat_kwh`, `unmet_h2_kg` or `unmet_flex_kwh` adds to that KPI. An
uncontrolled device implements `forecast(k)`, which the feeder reads once, at the start of the
run, for the public `residual`. Pass the device to `FeederBehavior` with the others:

```python
from mango_energy_environments.environments.feeder import Device


class CurtailablePV(Device):
    controllable = True

    def __init__(self, name, profile):
        super().__init__(name)
        self.setpoint = None  # no setpoint yet: feed in everything
        self.profile = profile

    def step(self, k, dt_h):
        if self.setpoint is None:
            return self.profile[k]
        return max(0.0, min(self.profile[k], self.setpoint))
```

### Market

With `market="uniform"` or `market="pay-as-bid"`, the feeder runs an exchange: it sorts bids and
matches them, it does not optimise. Each interval k:

1. **Bid.** During k, any bound agent, PV plants and households included, may bid with
   `self.port.act("bid", [(kw, price), ...])`: kw > 0 sells, kw < 0 buys, price in EUR/kWh. A
   new bid replaces the earlier one and is valid for k only. A buy at `math.inf` is a fixed
   need.
2. **Clear.** At the end of k, sell offers from the cheapest meet buy bids from the dearest
   while the buy price covers the sell price; ties go to the smaller bidder id. The clearing
   price is that of the most expensive accepted sell offer
   ({func}`~mango_energy_environments.environments.feeder.clear_merit_order`).
3. **Pay.** Awards are paid in full: under `uniform` at the clearing price, under `pay-as-bid`
   at the seller's offer.
4. **Deliver.** A controllable device that bid runs at its net award in k, or at setpoint 0 if
   nothing matched; from k + 1 on it follows its setpoint or default behaviour again. An
   uncontrolled device's bids are financial: it produces or consumes as always.
5. **Settle deviations.** Power beyond the award, `power − award_kw` (all of it without an
   award), is settled with the grid at the grid price.

For example, `gen_a` offers 4 kW at 0.10 and `gen_b` 4 kW at 0.20; a house buys 5 kW at 0.40, a
heat pump 2 kW at 0.15. `gen_a` sells 4 kW and `gen_b` 1 kW to the house. The heat pump's 0.15
does not cover `gen_b`'s 0.20, so clearing stops at 0.20 EUR/kWh and the heat pump does not heat
in this interval. Both rules give the same allocation; they only move money between buyers and
sellers.

Bilateral trades need no exchange: two agents agree by messages and each regulates its own
device. Messages sent from `on_step` in k arrive in k + 1 (see
{doc}`../guide/interval-environments`), so
negotiate during k for k + 1.

## Binding agents

Agent ids are the device names; bind with `device=name`:

```python
world.register(agent, suggested_aid="heat_pump", device="heat_pump")
```

`entities()` lists every device with `bind={"device": name}`, so
{func}`~mango_energy_environments.contract.install_agents` binds one agent per device. An agent
registered without `device`, such as an aggregator, reads only the public observations:
`observe()` gives `{}`, and `act` raises `KeyError`. To act once per interval, compare the
public `interval` with the interval you last acted in, as the example below does.

## Observations and actions

```{env-card} mango_energy_environments.FeederBehavior
:part: entities
```

A setpoint or bid set during interval k counts for k. `regulate` and `schedule` replace a
device's default behaviour for good: an agent that takes over a heat pump is then responsible
for its comfort.

## Public observations

```{env-card} mango_energy_environments.FeederBehavior
:part: public
```

`residual` comes from the uncontrolled devices' forecasts only; controllable devices are not in
it, even in their default behaviour.

## Events

```{env-card} mango_energy_environments.FeederBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.FeederBehavior
:part: kpis
```

Welfare is what the feeder as a whole gains. Penalties in `cost_eur` make letting a store run
empty costly, and `storage_eur` makes emptying a store by the end of the run no gain. Without
prices, welfare is `-cost_eur`.

The run's record, on the feeder: `power[name]`, `net` and `cost` per interval;
`device_cost[name]`, `states[name]` and `grid_eur[name]` (payments from the grid, < 0 = paid)
per device and interval; `revenue[name]` from the exchange; and `trades` as
`(k, seller, buyer, kw, price)`. A device's profit is
`feeder.revenue[name] + sum(feeder.grid_eur[name]) - sum(feeder.device_cost[name])`.

## Scenarios

Each function returns a fresh feeder with an optional `market`. Devices carry state, so a
feeder runs once: putting it into a second world raises `RuntimeError`.

```{figure} figures/feeder-topology.svg
:alt: Devices of feeder_ring and flex_feeder, grouped by house, on one copper plate.

Devices of `feeder_ring()` and `flex_feeder()`. Devices with the same number belong to the same house; all of them share one balance with the upstream grid, without a grid model.
```

`flex_feeder(new_devices=True, market=None, dt_h=1.0)`
: Six houses, three PV plants, four home batteries and a car with vehicle-to-grid (V2G), over
  one day with grid prices. With `new_devices` also a heat pump with a hot-water tank, an
  electrolyser and a flexible load that needs its energy between 8:00 and 18:00. Change a device
  before the run through `feeder.models`, e.g. `feeder.models["heat_pump"].capacity_kwh = 30.0`.

`feeder_ring(market=None, dt_h=1.0)`
: Six houses, three PV plants and two batteries, over one day with grid prices.

`quadratic_five(market=None)`
: A two-interval dispatch problem without prices: five generators with quadratic costs start at
  outputs that cover a demand of 50 kW; in interval 1 the demand drops to 40 kW.

`dt_h` must divide one hour (1, 0.5, 0.25, ...); hourly loads and prices repeat within their
hour. For any other scenario, pass your own devices to
`FeederBehavior(devices, dt_h=1.0, steps=24, prices=None, market=None)`. Two helpers build
profiles: `pv_profile(peak, hours=24, dt_h=1.0)`, a sine from 6:00 to 18:00 with `peak` kW at
noon, and `LOAD_SHAPE`, 24 hourly household load factors to multiply by a load in kW (repeat
each value for shorter intervals).

## Example

A heat pump agent heats with the PV surplus and otherwise keeps only a small reserve in the
tank. Against the thermostat, the feeder exchanges less energy with the grid and gains more
welfare, with no unmet heat.

```{literalinclude} ../../../examples/feeder.py
:language: python
```

## API

{class}`~mango_energy_environments.FeederBehavior` in the
[API reference](../reference/environments.md#feeder).
