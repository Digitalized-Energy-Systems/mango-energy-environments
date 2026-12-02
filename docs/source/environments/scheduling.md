# Power systems scheduling

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: overview
```

## When to use it

Event-driven dispatch on a pandapower data model: demand and availability change at the times
of their time series, the affected agents are told at once, and they react with active-power
setpoints. Unlike the {doc}`copper plate environment <copper-plate>`, which takes whole
schedules over a horizon, it runs on mango's continuous clock. It runs no power flow; for
voltages and line loading use {doc}`power-flow`.

## How it works

The environment holds a pandapower net and changes it in place. Only two things change it:

- **Time series.** Each point is written into its component at its time: to `max_p_mw` (a
  generator's limit, a renewable's availability), for a load also to `p_mw` (its demand).
- **Agents.** `regulate` sets the `p_mw` of a gen, sgen or storage unit.

Nothing balances generation and demand; `imbalance_mwh` measures the gap. Each unit counts with
its `p_mw` capped at `max_p_mw`, so a unit without an agent keeps its `p_mw`, and a renewable
feeds in its `p_mw` or its availability, whichever is lower.

When a point is due at time *t*:

1. The environment has woken mango's clock at *t*, so a step starts there. At its start, the
   value is written into the net and `PowerUpdateInfo` goes to the agent bound to the
   component.
2. A `regulate` called directly in the agent's event handler takes effect in that step. A
   reaction by message or scheduled task takes effect when the step ends, 1 µs later in a
   discrete run.
3. The environment records generation, demand and cost at the start of every step; the KPIs
   hold that state for the whole step.

### Time series

`PowerSystemsBehavior(net, timeseries, start_datetime=..., end_s=...)` takes a pandapower net
and a dict from {class}`~mango_energy_environments.ComponentRef` (table and row index) to a
{class}`pandas.Series` with a datetime index. Values are in MW, except for renewables: per unit
of the sgen's initial `max_p_mw` (of `p_mw` if it has none). Replayed values are absolute;
`scaling` only applies to rows without a time series, at construction. Because the net is
changed in place, build each environment on a fresh net.

### Time

Simulated time 0 is `start_datetime`, by default the earliest timestamp. With fixed step sizes,
a point is applied at the first step start at or after its time, and each agent is told once
per step.

- **End of the run.** A discrete run stops at its last event, 1 µs after the last point, so the
  last value hardly counts. Pass `end_s` to make `world.step_until(end_s)` run until then.
- **Polling.** A task scheduled for exactly *t* still reads the previous value, since points are
  applied when the next step starts. React to `PowerUpdateInfo` or poll later.
- **Step size.** With fixed steps, a reaction by message or task counts one full step late, so
  KPIs from runs with different step sizes are not comparable.

## Binding agents

`entities()` offers one entity per row of the `gen`, `sgen`, `load` and `storage` tables. The
agent id is `"<table>-<index>"`, such as `gen-0`, and `bind={"id": ComponentRef(...)}`:

```python
from mango_energy_environments import ComponentRef, install_agents

# either: one agent on one component
world.register(agent, suggested_aid="gen-0", id=ComponentRef("gen", 0))
# or: one agent per component
install_agents(world, lambda e: MyAgent())
```

Each component takes one agent. `relevant_types` limits the entities, and the time series
replayed, to some tables. An agent registered without `id` reads only the public observations.

## Observations and actions

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: entities
```

Observations read the net as it is now, and `regulate` writes into it at once. Signs follow
pandapower: a positive storage setpoint charges.

## Public observations

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: public
```

Every agent reads them; `demand_mw - generation_mw` is what is still missing. They come
without an event, so an agent without a replayed component polls (see [Time](#time)) or is told
by a bound agent.

## Events

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: events
```

`PowerUpdateInfo` goes only to the agent bound to the updated component; handle it in
{meth}`Role.on_agent_event <mango.Role.on_agent_event>`. It carries no payload: read the new
value with `port.observe("max_active_power")`.

## KPIs

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: kpis
```

`behavior.record` holds one row per mango step: start `t_s`, length `dt_s`, the public totals,
`cost_eur_per_h` and the power of every gen, sgen and storage unit. The 1 µs step in which
agents react to a point is folded into the next row, so a prompt reaction leaves no imbalance.
Weight rows by `dt_s`, as the KPIs do.

## Scenarios

{func}`~mango_energy_environments.timeseries_from_profiles` turns the `(pp_net, profiles)` of
{func}`~mango_energy_environments.network.load_oberrhein` or
{func}`~mango_energy_environments.network.load_simbench` (see {doc}`power-flow`) into time
series: every load replays its demand, every sgen its availability.

```python
net, profiles = load_oberrhein(pv_scale=1.0)
behavior = PowerSystemsBehavior(
    net, timeseries_from_profiles(net, profiles), end_s=24 * 3600.0
)
```

To run a {doc}`prepared network <../guide/networks>`, convert it with
{func}`~mango_energy_environments.network.to_pandapower`, which returns the net, the time series
and the ref of every component.

## Example

A generator follows a load's demand. On every `PowerUpdateInfo`, the load's agent sends the new
demand to the generator's agent, which sets its generator to it. The reaction falls into the
folded 1 µs step, so the imbalance is zero; `end_s` makes the run last the full three hours.

```{literalinclude} ../../../examples/scheduling.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerSystemsBehavior`,
{class}`~mango_energy_environments.ComponentRef`,
{class}`~mango_energy_environments.PowerUpdateInfo` and
{func}`~mango_energy_environments.timeseries_from_profiles` in the
[API reference](../reference/environments.md#power-systems-scheduling).
