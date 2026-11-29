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
    A->>E: port.act("regulate", p)  (counts for k)
    A-->>A: send messages
    Note over E: at (k+1)·dt_s: settle k with the setpoints in force
    E->>E: record power, net, cost of k
    Note over A,E: interval k+1 starts
    A-->>A: messages sent during k arrive, setpoints count for k+1
```

The interval boundaries are on the environment's agenda, so `world.step_until(duration_s)`
stops at every boundary on its way. Agents read the current interval from the public
observation `interval` (`None` after the last one) and its length from `dt_h`. The experiment
has `behavior.interval_at(t)`, the interval at time `t`; `behavior.k`, the current interval;
`behavior.steps`, their number; and `behavior.dt_h` / `behavior.dt_s`, their length. The power
flow also labels its intervals with `behavior.time_index`.

## Binding agents by device name

Every device has a name, which is its agent id in `entities()`, and the entity's `bind` is
`{"device": name}`:

```python
from mango_energy_environments import install_agents

# either: one agent on one device (here a PV unit of the power flow)
world.register(agent, suggested_aid="sgen-3", device="sgen-3")
# or: one agent per device
install_agents(world, lambda entity: MyAgent())
# or: one agent per device of one kind (here the EV fleet's batteries);
# None leaves the others to their default behaviour
install_agents(world, lambda entity: MyAgent() if entity.kind == "battery" else None)
```

`entity.kind` is one of the kinds on the environment page; `entity.aid` is the device name.

`behavior.has_device(name)` tells whether a name is a device. Every installed agent, bound to a
device or not, gets its port (`self.port`; in a role `self.context.service_of_type(Port)`), so
agent code reaches its device without extra wiring:

```python
self.port.observe("power")
self.port.act("regulate", 0.4)
```

Agents without a device (a coordinator, an aggregator, a grid operator) are registered without
`device` and read the public observations. The multi-energy environment is the exception: there
an agent whose id is a device name is bound to it either way, and the experiment can call
`behavior.observe` and `behavior.act` with a device name in place of an agent id.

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
real device would (exception: a multi-energy `regulate` or `schedule` value outside 0 … 1
raises a `ValueError`).
A setpoint that is not a finite number (NaN, ±inf, `None`, a string), in `regulate` or in any
value of `schedule`, raises a `ValueError` that names the action, and so does a `schedule` that
is not a list.
Until an agent sets a setpoint, a device follows its **default behaviour** (a PV plant feeds in
what the sun gives, an EV charges as soon as it is plugged in, a heat pump runs on its
thermostat). Each environment page states the defaults; a run without agents is the natural
baseline of an experiment.

Each environment adds its own observations and actions to this vocabulary: `vm_pu` and
`loading_percent` in the power flow, `switch` in the multi-energy environment, `drive_to` in
the EV fleet, `bid` and `award_kw` in the feeder's market. Most observations carry their unit in
the name.

## Public observations

Observations that belong to no device are **public**: every agent reads them with
`port.observe(name)`, bound or not. `port.observe()` of a bound agent returns its device's
observations and the public ones in one dict; for an agent without a device it returns `{}`.
A name that is no observation of the environment raises a `KeyError`, and so does a device
observation asked for by an agent without a device. Each environment page lists its public
observations in their own table.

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

Run the whole horizon with `await world.step_until(behavior.steps * behavior.dt_s)`; it stops
at every interval boundary.

### Messages arrive in the next interval

An action counts for the interval in which it is taken, the one `interval` shows at that moment.
Messages, however, leave only at the end of a simulation step: in every step mango first calls
the agents' `on_step`, then lets the environment settle the intervals that end in the step, and
only then delivers the messages. Unless another event falls inside the interval (a message
that arrives, a task that wakes up), the step that starts it runs to its end, so a message sent
from `on_step` in interval `k` is handled in `k + 1`: without delay at its very start, before
`k + 1` is settled. A setpoint its receiver sets then counts for `k + 1`, and so do the
setpoints set on the replies that arrive before the end of `k + 1`. Two patterns work:

- **Act directly in `on_step`**: what an agent sets there counts for the current interval.
- **Negotiate one interval ahead**: start the negotiation for `k + 1` during `k`. The receivers
  observe `interval == k + 1` when the messages arrive and set the agreed setpoints, which count
  for `k + 1`.

`tests/test_interval.py` pins this timing.

## The record of a run

After (or during) a run, the environment holds what happened:

- `behavior.power[name]`: the power of each device, one value per settled interval;
- `behavior.net` and `behavior.cost`: net power and operating cost per settled interval;
- `behavior.kpis()`: the key figures declared on the environment page, as floats.

In the power flow and the multi-energy environment, an interval whose power flow or solve failed
leaves NaN in the record and makes the affected KPIs NaN; `behavior.kpis(skip_failed=True)`
computes them over the successful intervals only (see the environment pages).

An environment runs once: its devices keep their state at the end of the run, so once it has
settled an interval, putting it into a second world raises a `RuntimeError`. Create a fresh one
for every run.

## Writing an interval environment

Subclass {class}`~mango_energy_environments.IntervalBehavior`: pass the devices (name → kind),
`dt_h`, `steps` and optional prices to its constructor, declare `info` with
{func}`~mango_energy_environments.environments.interval.interval_vocabulary` for the shared
part, and implement `_settle(environment, k)` (returns the power per device, the net power and
the cost of interval `k`) and `_observe(device, name)` (`device` is `None` for a public
observation). Actions beyond `regulate` and `schedule` go to `_act(device, action, value)`.
`tests/test_interval.py` has a complete small example.
