# Feeder

```{env-card} mango_energy_environments.FeederBehavior
:part: overview
```

## When to use it

The feeder puts household-scale device models on one copper plate and settles them interval by
interval. Use it when your question is about what devices can do, or about how agents trade,
and not about grid physics: voltages, line loading and losses do not exist on a copper plate.

It comes with models for PV plants, households, generators and batteries, a heat pump with a
hot-water tank, an electrolyser and a flexible industrial load; new models take a few lines. An
optional exchange clears bids by merit order, under a uniform price or pay-as-bid.

## Devices

A device is a plain Python object. The feeder calls `step(k, dt_h)` once per interval and
records the power it returns, > 0 = feed-in. A controllable device follows its `setpoint`
within its own limits; a setpoint of `None` means that no agent has set one yet, and the device
follows its default behaviour.

| Model | Constructor arguments | State | Default behaviour | Cost per interval |
|---|---|---|---|---|
| `PVPlant` | `profile` (kW per interval) | — | feeds in `profile[k]` | — |
| `Household` | `profile` (kW per interval, > 0) | — | consumes `profile[k]` | — |
| `Generator` | `p_min`, `p_max`, `a`, `b` | — | setpoint 0, so it runs at `p_min` | `(a P² + b P) dt_h` |
| `Battery` | `capacity`, `p_max`, `wear`; `soc` at the start | `soc` | setpoint 0: idle | `wear · abs(P) · dt_h` |
| `HeatPump` | `p_max`, `cop`, `capacity_kwh`, `heat_demand`, `loss`, `low`, `penalty`; `heat_kwh` at the start | `heat_kwh`, `unmet_heat_kwh` | thermostat | `penalty` per kWh of unmet heat |
| `Electrolyser` | `p_min`, `p_max`, `kwh_per_kg`, `storage_kg`, `h2_demand`, `penalty`; `h2_kg` at the start | `h2_kg`, `unmet_h2_kg` | follows the hydrogen demand | `penalty` per kg of unmet hydrogen |
| `FlexibleLoad` | `energy_kwh`, `p_max`, `start`, `deadline`, `penalty` | `remaining_kwh`, `unmet_flex_kwh` | as early as possible | `penalty` per kWh missing at the deadline |

An agent reads the arguments with `params`, except `low`, `penalty` and the initial state
(`soc`, `heat_kwh`, `h2_kg`), which `state` reports.

PV plants and households are *uncontrolled*: they ignore setpoints, and their forecast enters the
public `residual`. All other models are *controllable* and are not part of the `residual`, not
even with their default behaviour.

Heat pump with a hot-water tank
: Draws up to `p_max` kW (setpoint `-p` draws `p`) and puts `cop` times as much heat into the
  tank. The tank holds up to `capacity_kwh` of heat, loses the fraction `loss` of its content
  per hour, and serves `heat_demand[k]` kW of heat in interval k. The heat pump never fills the
  tank beyond its capacity. Heat that the empty tank cannot serve is unmet. The default is a
  thermostat: it heats at full power from the moment the tank falls below the fraction `low`
  of its capacity until the tank is full.

Electrolyser
: Is off or draws between `p_min` and `p_max` kW; a setpoint between 0 and `-p_min` runs it at
  `p_min`. One kg of hydrogen takes `kwh_per_kg` kWh. The storage holds up to `storage_kg` and
  serves `h2_demand[k]` kg/h; if it has no room for the minimum load, the electrolyser stays
  off. Hydrogen that the empty storage cannot serve is unmet. By default it makes in each
  interval what is used in it.

Flexible industrial load
: A job that needs `energy_kwh` between interval `start` and interval `deadline` (both
  included), at most `p_max` kW. Outside its window it draws nothing. Whatever is still missing
  after interval `deadline` is unmet. By default the job runs at full power from `start` on.

The penalties make welfare well defined: unserved heat, hydrogen or energy has a price, so an
agent that saves electricity by letting the tank run empty pays for it in `cost_eur`.

### Writing your own device

Subclass `Device` and override what your model needs: `step(k, dt_h)` (required), `cost`,
`params`, `state`, and `forecast(k)` for an uncontrolled device. Set `controllable = True` if it
follows setpoints. This one curtails a PV plant:

```python
from mango_energy_environments.environments.feeder import Device


class CurtailablePV(Device):
    """Feeds in profile[k] kW, or less if its setpoint says so."""

    controllable = True

    def __init__(self, name, profile):
        super().__init__(name)
        self.setpoint = None  # no setpoint yet: feed in everything
        self.profile = profile

    def step(self, k, dt_h):
        if self.setpoint is None:
            return self.profile[k]
        return max(0.0, min(self.profile[k], self.setpoint))

    def params(self):
        return {"profile": list(self.profile)}
```

Pass it to the feeder with the other devices, e.g.
`FeederBehavior([*devices, CurtailablePV("pv_9", pv_profile(5.0))], prices=prices)`. If your
device can leave a demand unserved, report the amount so far in `state()` under `unmet_heat_kwh`,
`unmet_h2_kg` or `unmet_flex_kwh`, and it is added to that KPI.

## Market

Create the feeder with `market="uniform"` or `market="pay-as-bid"` to open an exchange. The
exchange is a market institution, not an optimisation: it sorts bids and matches them, nothing
else.

Bids
: During interval k, an agent bound to a device places a bid with
  `self.port.act("bid", [(kw, price), ...])`: kw > 0 sells, kw < 0 buys, the price is in EUR/kWh.
  A new bid replaces the agent's earlier one. A bid is valid for the current interval only, so
  bid again in every interval in which you want to trade. Every bound device may bid, PV plants
  and households included. Sell prices must be finite (only a buy may be at `math.inf`), and a
  bid must not buy at or above its own sell price, which would trade with itself; both raise a
  `ValueError`.

Clearing
: At the end of interval k, the exchange sorts the sell offers from the cheapest and the buy
  bids from the dearest, and matches them while the buy price covers the sell price. Equal
  prices go to the smaller id first. The clearing price is the price of the most expensive
  accepted sell offer. A buy bid at `math.inf` is a fixed need, so a one-sided auction that
  covers a fixed demand is a special case. The function is
  {func}`~mango_energy_environments.environments.feeder.clear_merit_order`.

Settlement
: Under `uniform`, every matched kWh trades at the clearing price. Under `pay-as-bid`, every
  matched kWh trades at the price of the seller's offer. Buyers pay and sellers receive the same amount, so payments cancel out in `welfare_eur`.

Awards bind
: A controllable device that bid in interval k runs at its net award in k, or at setpoint 0 if
  none of its bids was matched (a generator then runs at `p_min`). Afterwards it returns to its
  setpoint or its default behaviour. An uncontrolled device cannot change its power, so its
  award is financial only. The exchange pays for the award, not for delivery: a device that
  sold more than it can deliver is paid in full, and the shortfall comes from the grid.

Peer-to-peer trading
: Bilateral trades stay an agent protocol. Two agents agree on a quantity and a price by
  messages (for example with a contract-net protocol), then each regulates its own device
  (the seller +kw, the buyer −kw) and books the payment itself. On a copper plate, the physics
  does not depend on who trades with whom, and `welfare_eur` does not depend on payments, so
  the environment needs nothing more for it. To compare peer-to-peer trading with the exchange,
  record your agents' agreements next to the exchange's `trades`.

After the interval, each bidder observes its `award_kw` and its `revenue_eur` (payments so far),
and everyone observes the public `clearing_price`. The run's record `trades` lists every match
as `(k, seller, buyer, kw, price)`.

**Worked example.** One interval of one hour. A heat pump with an empty tank would heat at
2 kW by default.

| Bidder | Bid | Kind |
|---|---|---|
| `gen_a` | sell 4 kW at 0.10 | controllable |
| `gen_b` | sell 4 kW at 0.20 | controllable |
| `house` | buy 5 kW at 0.40 | uncontrolled |
| `hp` (heat pump) | buy 2 kW at 0.15 | controllable |

The cheapest offer meets the dearest bid: `gen_a` sells 4 kW to `house`. The house still needs
1 kW, which `gen_b` sells at 0.20. Then the next buyer, `hp`, offers 0.15, which does not cover
`gen_b`'s 0.20, so clearing stops. The clearing price is 0.20 EUR/kWh.

| | Award | Power | Revenue, uniform | Revenue, pay-as-bid |
|---|---|---|---|---|
| `gen_a` | +4 kW | 4 kW | 0.80 EUR | 0.40 EUR |
| `gen_b` | +1 kW | 1 kW | 0.20 EUR | 0.20 EUR |
| `house` | −5 kW | −5 kW | −1.00 EUR | −0.60 EUR |
| `hp` | 0 kW | 0 kW | 0 | 0 |

The heat pump bid and won nothing, so it does not heat in this interval. Its thermostat takes
over again in the next one. Both rules give the same allocation and the same welfare; they only
move money between buyers and sellers. `tests/test_feeder.py` checks this example.

## Binding agents

Agent ids are the device names. Bind an agent to a device with `device=name`:

```python
world.register(agent, suggested_aid="heat_pump", device="heat_pump")
```

`entities()` lists every device with `bind={"device": name}`, so
{func}`~mango_energy_environments.contract.install_agents` binds one agent per device. Agents
without a device, such as an aggregator, register without `device` and read the public
observations. Every registered agent observes and acts through its port, `self.port`. To act
once per interval, an agent compares the public observation `interval` in its `on_step` with
the interval it last acted in, as the example below does; see
{doc}`../guide/interval-environments`.

## Observations and actions

```{env-card} mango_energy_environments.FeederBehavior
:part: entities
```

`regulate` and `schedule` replace a device's default behaviour for good: an agent that takes
over a heat pump is then responsible for its comfort.

## Public observations

```{env-card} mango_energy_environments.FeederBehavior
:part: public
```

## KPIs

```{env-card} mango_energy_environments.FeederBehavior
:part: kpis
```

Welfare is what the feeder as a whole gains: the value of its grid exchange at the grid prices,
minus the operating cost of all devices and the penalties for unmet demand.
Without prices the grid exchange is free, and welfare is `-cost_eur`. Payments on the exchange
are transfers between devices and do not change it.

For plots, the run's record holds more than the KPIs: `feeder.power[name]`, `feeder.net` and
`feeder.cost` per interval, `feeder.states[name]` (each device's `state()` per interval, e.g.
the tank's `heat_kwh`), `feeder.revenue` (EUR per device) and `feeder.trades`.

## Scenarios

Each function returns a fresh feeder (devices carry state), all of them with an optional
`market`:

`flex_feeder(new_devices=True, market=None)`
: Six houses, three PV plants, four home batteries and a car with V2G, plus a heat pump with a
  20 kWh tank, an electrolyser and a flexible load of 20 kWh (at most 5 kW) in intervals 8 to
  17, i.e. 8:00 to 18:00. One day in hours, with grid prices. With `new_devices=False` it has
  only the houses, PV plants, batteries and the car. To change a device, set its attributes
  before the run, e.g. `feeder.models["heat_pump"].capacity_kwh = 30.0`.

`feeder_ring(market=None)`
: Six houses, three PV plants and two batteries. One day in hours, with grid prices.

`quadratic_five(market=None)`
: A dispatch problem: five generators with quadratic costs and a demand of 50 kW, then 40 kW.
  Interval 0 runs at the generators' initial outputs, which cover the first demand; no prices.

For any other scenario, build the device list yourself:
`FeederBehavior(devices, dt_h=1.0, steps=24, prices=None, market=None)`; the profiles must
cover `steps` intervals.

## Example

A heat pump agent heats with the PV surplus and otherwise keeps only a small reserve in the
tank. Compared with the thermostat, the feeder exchanges less energy with the grid, its evening
peak is lower and its welfare is higher, with no unmet heat.

```{literalinclude} ../../../examples/feeder.py
:language: python
```

## API

{class}`~mango_energy_environments.FeederBehavior` in the
[API reference](../reference/environments.md#feeder).
