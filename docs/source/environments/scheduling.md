# Power systems scheduling

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: overview
```

## When to use it

Dispatch and scheduling on a pandapower data model. Agents set active-power setpoints, while
generator limits and demand follow time series that the environment replays on mango's clock.
Each update reaches the bound agent as an event, so agents can react to change instead of
polling.

No power flow is run, so this environment says nothing about voltages or line loading.

## Input

`PowerSystemsBehavior(net, timeseries, start_datetime=...)` takes a pandapower net and a dict
from {class}`~mango_energy_environments.ComponentRef` (element table and row index) to a
{class}`pandas.Series` with a datetime index. Each value is written to the component's
`max_p_mw` at its time; for renewables it is per unit of the initial `max_p_mw`. Simulated time
0 corresponds to `start_datetime`, which defaults to the earliest time-series timestamp.

To run a {doc}`prepared network <../guide/networks>`, convert it with
{func}`~mango_energy_environments.network.to_pandapower`, which returns the net, the time series
and the ref of every component.

## Binding agents

`entities()` offers one entity per row of the `gen`, `sgen`, `load` and `storage` tables. The
agent id is `"<table>-<index>"`, such as `gen-0`, and `bind={"id": ComponentRef(...)}`.
`relevant_types` restricts which tables are managed.

## Observations and actions

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: entities
```

## Events

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: events
```

`PowerUpdateInfo` is an agent event: it goes only to the agent bound to the updated component
(handle it in {meth}`Role.on_agent_event <mango.Role.on_agent_event>`). It carries no payload;
read the new value with `port.observe("max_active_power")`.

## Example

The generator follows the load's demand time series. On every `PowerUpdateInfo`, the load's
agent sends the new demand to the generator's agent as a mango message, and that agent sets its
generator to it. Each agent observes and acts only on its own component.

```{literalinclude} ../../../examples/scheduling.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerSystemsBehavior`,
{class}`~mango_energy_environments.ComponentRef` and
{class}`~mango_energy_environments.PowerUpdateInfo` in the
[API reference](../reference/environments.md#power-systems-scheduling).
