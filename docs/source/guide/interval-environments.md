# Interval environments

The [power flow](../environments/power-flow.md), [multi-energy](../environments/multi-energy.md),
[EV fleet](../environments/ev-mobility.md) and [feeder](../environments/feeder.md) environments
advance in fixed intervals. They share the base class
{class}`~mango_energy_environments.IntervalBehavior`: one time model, one way to bind agents and
one vocabulary. An agent that uses only the shared vocabulary runs in all four.

## Time

Interval `k` covers the simulated seconds `[k * dt_s, (k + 1) * dt_s)`, so the world must start
at `start_time=0` (the default). Agents observe and act whenever their code runs. At the end of
the interval the environment **settles** it: it applies its time series and scheduled events
for `k`, computes what the devices do with the setpoints in force, records the result and moves
on to `k + 1`.

```{mermaid}
sequenceDiagram
    participant A as Agent
    participant E as Environment
    Note over A,E: interval k starts at k·dt_s
    A->>E: port.observe("power")  (result of k−1)
    A->>E: port.act("regulate", p)  (counts for k)
    A-->>A: send messages
    Note over E: at (k+1)·dt_s: settle k
    Note over A,E: interval k+1 starts
    A-->>A: messages sent during k arrive
```

**Messages arrive in the next interval.** In each simulation step mango first calls the agents'
`on_step`, then lets the environment settle the intervals that end in the step, and only then
delivers messages. Unless another event falls inside an interval, one simulation step spans it.
So a message sent from `on_step` in interval `k` is handled in `k + 1`, and what its receiver
sets counts for `k + 1`. `tests/test_interval.py` pins this timing. It holds for messages
without a communication delay: a reply sent while handling a message arrives in the same
simulation step, and a delayed message arrives when its delay ends, possibly still in `k`.

The interval boundaries are on the environment's agenda, so `world.step_until(...)` stops at
each of them. Agents read the current interval from the public observation `interval` (`None`
after the last). The experiment has `behavior.k`, `behavior.steps`, `behavior.dt_h`,
`behavior.dt_s` and `behavior.interval_at(t)`.

## Binding agents by device name

Here an entity is called a *device*. Its name is its agent id, and its `bind` is
`{"device": name}`:

```python
world.register(agent, suggested_aid="sgen-3", device="sgen-3")
install_agents(world, lambda entity: MyAgent() if entity.kind == "battery" else None)
```

`behavior.has_device(name)` tells whether a name is a device. Agents registered without
`device`, such as a coordinator, read only the public observations. The multi-energy
environment binds every device name from the start, so an agent whose id is a device name is
bound to it either way, and the experiment can call `behavior.observe` and `behavior.act` with a
device name.

## The shared vocabulary

Powers are in the environment's power unit (`MW` or `kW`). **Positive power feeds into the
grid**: generation and discharging are positive, consumption and charging negative.

| Name | For | Meaning |
|---|---|---|
| `power` | my device | its power in the last settled interval (`None` before the first) |
| `params` | my device | its private parameters, a dict (limits, capacity, cost coefficients) |
| `state` | my device | its state after the last settled interval, a dict (e.g. state of charge) |
| `net` | public | net power of the last settled interval, > 0 = surplus |
| `residual` | public | forecast from the current interval on: what the controllable devices must deliver, > 0 = deficit |
| `prices` | public | price forecast from the current interval on, or `None` |
| `interval` | public | the current interval `k` |
| `dt_h` | public | length of one interval in hours |

| Action | Argument |
|---|---|
| `regulate` | the setpoint from now on; replaces a schedule |
| `schedule` | a list of setpoints, one per interval starting with the current one; afterwards the last one stays |

Until an agent sets a setpoint, a device follows its **default behaviour**: a PV plant feeds in
what the sun gives, an EV charges as soon as it is plugged in. A run without agents is therefore
the natural baseline. A setpoint beyond the device's limits is cut to what the device can do; a
value outside the declared range or not a finite number raises `ValueError`.

Each environment leaves out what it cannot offer (the multi-energy environment has no
`residual` or `prices`, and its `regulate` is a fraction of the unit's rating) and adds its own
observations and actions, such as `vm_pu` in the power flow or `drive_to` in the EV fleet. Its
page lists exactly what is there.

## Writing an interval agent

mango calls `on_step` on every simulation step, which can be many per interval. To decide once
per interval, compare the current interval with the last one handled:

```python
class IntervalAgent(Agent):
    def __init__(self):
        super().__init__()
        self.interval = None

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is not None and k != self.interval:
            self.interval = k
            power = self.port.observe("power")  # interval k − 1
            self.port.act("regulate", 0.0 if power is None else power)
```

Because messages arrive one interval late, two patterns work:

- **Act directly in `on_step`**: what an agent sets there counts for the current interval.
- **Negotiate one interval ahead**: during `k`, start the negotiation for `k + 1`. The receivers
  see `interval == k + 1` when the messages arrive and set the agreed setpoints.

## The record of a run

The environment records `behavior.power[name]` per device and `behavior.net` and
`behavior.cost`, one value per settled interval; `behavior.kpis()` summarises them. In the power
flow and multi-energy environments a failed solve leaves NaN in the record and the affected
KPIs; `behavior.kpis(skip_failed=True)` covers the solved intervals only.

An environment runs once: its devices keep their state, so putting it into a second world after
it has settled an interval raises `RuntimeError`.

## Writing an interval environment

Subclass {class}`~mango_energy_environments.IntervalBehavior` and pass the devices
(name → kind), `dt_h`, `steps` and optional `prices` to its constructor. Then:

- Declare `info`;
  {func}`~mango_energy_environments.environments.interval.interval_vocabulary` returns the
  shared observations, actions and public observations.
- Implement `_settle(environment, k)`: read each device's setpoint from `self.setpoints[name]`
  (`None` means default behaviour) and return the power per device, the net power and the cost
  of interval `k`.
- Implement `_observe(device, name)` for every observation except `power`, `net`, `interval`,
  `dt_h` and `prices`, which the base class answers. `device` is `None` for a public one.
- Handle further actions in `_act(device, action, value)`.

`tests/test_interval.py` has a complete small example.
