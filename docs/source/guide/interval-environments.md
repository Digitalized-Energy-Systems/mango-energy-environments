# Interval environments

Four environments settle the world **interval by interval**:
[power flow](../environments/power-flow.md) (pandapower),
[multi-energy](../environments/multi-energy.md) (monee),
[EV fleet](../environments/ev-mobility.md) (mango's 2-D space) and
[feeder](../environments/feeder.md) (device models and a market). They share one time model,
one way to bind agents and one vocabulary of observations and actions, all provided by
{class}`~mango_energy_environments.IntervalBehavior`. An agent that uses only the shared
vocabulary runs in all of them.

## Time

Interval `k` covers the simulated seconds `[k * dt_s, (k + 1) * dt_s)`; mango's clock starts at
0. Agents observe and act whenever their code runs. When the clock reaches the end of the
interval, the environment **settles** it with the setpoints in force at that moment: it applies
its time series and scheduled events for `k`, computes what the devices do (and the physics, if
there is any), records the result and moves on to `k + 1`.

```{mermaid}
sequenceDiagram
    participant A as Agent
    participant E as Environment
    Note over A,E: interval k starts at k·dt_s
    A->>E: port.observe("power")  (result of interval k−1)
    A->>E: port.act("regulate", p)
    A-->>A: messages, negotiation, ...
    Note over E: at (k+1)·dt_s: settle k with the setpoints in force
    E->>E: record power, net, cost of k
    Note over A,E: interval k+1 starts
```

The interval boundaries are on the environment's agenda, so `world.step_until(duration_s)`
stops at every boundary on its way. Agents read the current interval from the public
observation `interval` (`None` after the last one) and its length from `dt_h`. The experiment
has `behavior.interval_at(t)`, the interval at time `t`; `behavior.k`, the current interval;
`behavior.steps`, their number; and `behavior.dt_h` / `behavior.dt_s`, their length.

## Binding agents by device name

Every device has a name, which is its agent id in `entities()`, and the entity's `bind` is
`{"device": name}`:

```python
from mango_energy_environments import install_agents

# either: one agent on one device (here a PV unit of the power flow)
world.register(agent, suggested_aid="sgen-3", device="sgen-3")
# or: one agent per device
install_agents(world, lambda entity: MyAgent())
```

`behavior.has_device(name)` tells whether a name is a device. Every installed agent, bound to a
device or not, gets its port (`self.port`; in a role `self.context.service_of_type(Port)`), so
agent code reaches its device without extra wiring:

```python
self.port.observe("power")
self.port.act("regulate", 0.4)
```

Agents without a device (a coordinator, an aggregator, a grid operator) are registered without
`device` and read the public observations.

## The shared vocabulary

Powers are in the environment's power unit (`MW` for the grid environments, `kW` for the
household-scale ones; the environment card says which). **Positive power feeds into the grid**:
generation and discharging are positive, consumption and charging negative.

| Name | For | Meaning |
|---|---|---|
| `power` | my device | power of my device in the last settled interval (`None` before the first) |
| `params` | my device | its private parameters, a dict (limits, capacity, cost coefficients) |
| `state` | my device | its state after the last settled interval, a dict (e.g. state of charge) |
| `net` | public | net power of the last settled interval, > 0 = surplus |
| `residual` | public | forecast from the current interval on: what the controllable devices must deliver, > 0 = deficit |
| `prices` | public | price forecast from the current interval on, or `None` |
| `interval` | public | the current interval `k` |
| `dt_h` | public | length of one interval in hours |

An environment leaves out what it cannot offer: the multi-energy environment, for example,
has no `residual` and no `prices`, and its `regulate` is a fraction of the unit's rating. The
environment page lists exactly what is there.

| Action | Argument |
|---|---|
| `regulate` | the setpoint from now on |
| `schedule` | a list of setpoints, one per interval starting with the current one; afterwards the last one stays |

A device keeps to its own limits: a setpoint beyond them is cut to what the device can do, as a
real device would (exception: a multi-energy `regulate` outside 0 … 1 raises a `ValueError`).
Until an agent sets a setpoint, a device follows its **default behaviour** (a PV plant feeds in
what the sun gives, an EV charges as soon as it is plugged in, a heat pump runs on its
thermostat). Each environment page states the defaults; a run without agents is the natural
baseline of an experiment.

Each environment adds its own observations and actions to this vocabulary: `vm_pu` and
`loading_percent` in the power flow, `switch` in the multi-energy environment, `drive_to` in
the EV fleet, `bid` and `award_kw` in the feeder's market. Observations carry their unit in the
name.

## Public observations

Observations that belong to no device are **public**: every agent reads them with
`port.observe(name)`, bound or not. `port.observe()` of a bound agent returns its device's
observations and the public ones in one dict; for an agent without a device it returns `{}`.
Each environment page lists its public observations in their own table.

## Writing an interval agent

mango calls `on_step` of every agent on every simulation step, which can be many per interval
(every message delivery is a step). To decide once per interval, compare the current interval
with the last one handled:

```python
from mango import Agent


class IntervalAgent(Agent):
    def __init__(self):
        super().__init__()
        self.interval = None

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is not None and k != self.interval:
            self.interval = k
            self.on_interval(k)

    def on_interval(self, k):
        """Called once at the start of interval k: observe, decide, act."""
        power = self.port.observe("power")  # interval k − 1
        self.port.act("regulate", 0.0 if power is None else power)
```

Messages that arrive before the end of an interval are processed before it is settled, so
agents can negotiate their setpoints for interval `k` within it; with message delays, a late
answer counts for the next interval. Run the whole horizon with
`await world.step_until(behavior.steps * behavior.dt_s)`; it stops at every interval boundary.

## The record of a run

After (or during) a run, the environment holds what happened:

- `behavior.power[name]`: the power of each device, one value per settled interval;
- `behavior.net` and `behavior.cost`: net power and operating cost per settled interval;
- `behavior.kpis()`: the key figures declared on the environment page, as floats.

## Writing an interval environment

Subclass {class}`~mango_energy_environments.IntervalBehavior`: pass the devices (name → kind),
`dt_h`, `steps` and optional prices to its constructor, declare `info` with
{func}`~mango_energy_environments.environments.interval.interval_vocabulary` for the shared
part, and implement `_settle(environment, k)` (returns the power per device, the net power and
the cost of interval `k`) and `_observe(device, name)` (`device` is `None` for a public
observation). Actions beyond `regulate` and `schedule` go to `_act(device, action, value)`.
`tests/test_interval.py` has a complete small example.
