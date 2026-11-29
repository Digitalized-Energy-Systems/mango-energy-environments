# Power systems scheduling

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: overview
```

## When to use it

Dispatch and scheduling on a pandapower data model. Agents set active-power setpoints, while
generator limits and demand follow time series that the environment replays on mango's clock.
Each update reaches the bound agent as an event, so agents can react to change instead of
polling.

No power flow is run, so this environment says nothing about voltages or line loading. Its
KPIs measure the energy balance and the generation cost instead.

## Input

`PowerSystemsBehavior(net, timeseries, start_datetime=..., end_s=...)` takes a pandapower net
and a dict from {class}`~mango_energy_environments.ComponentRef` (element table and row index)
to a {class}`pandas.Series` with a datetime index. Each value is written to the component's
`max_p_mw` at its time, for a load also to `p_mw` (its demand). For renewables it is per unit of
the initial `max_p_mw`, or of `p_mw` if the sgen has no `max_p_mw` (as in many pandapower
grids); values above 1 are allowed, since that reference need not be the rating. Simulated time
0 corresponds to `start_datetime`, which defaults to the earliest time-series timestamp. Time
stamps must be all time-zone-aware or all naive, every ref must name an existing row, and every
value must be finite and not negative; otherwise the constructor raises.

The environment works on the net itself and prepares it at construction. A row without a time
series takes pandapower's effective power: `p_mw` (and `q_mvar`) times `scaling`, after which
its `scaling` is 1, so a unit with `scaling` 0 starts at 0 MW. Replayed values are absolute:
`scaling` does not apply to them. An sgen without `max_p_mw` gets its `p_mw` as `max_p_mw`,
which is then its availability. The environment changes the net it is given (this, and every
setpoint and replayed value), so build each environment on a fresh net.

{func}`~mango_energy_environments.timeseries_from_profiles` builds the
dict from the `(pp_net, profiles)` that {func}`~mango_energy_environments.network.load_simbench`
and {func}`~mango_energy_environments.network.load_oberrhein` return: every load gets its `p_mw`
profile, every sgen its profile per unit of its `max_p_mw` (or `p_mw`), with negative values (a
unit's own consumption, as SimBench has at night) set to 0. The gen and storage profiles and the
loads' `q_mvar` are not used.

```python
net, profiles = load_oberrhein(pv_scale=1.0)
behavior = PowerSystemsBehavior(net, timeseries_from_profiles(net, profiles), end_s=24 * 3600.0)
```

To run a {doc}`prepared network <../guide/networks>`, convert it with
{func}`~mango_energy_environments.network.to_pandapower`, which returns the net, the time series
and the ref of every component.

## Time

A value due at time *t* is applied, and announced, in the mango step that starts at *t*: the
environment wakes mango's clock at *t* and 1 µs later, so a step starts there and agents never
see a value before its time. Values due at or before the start are applied, and announced, when
the world starts. With fixed step sizes, a value is applied at the first step start at or after
its time; if a step passes several values of one component, its agent is announced once, with
the latest.

A discrete run, `world.step_until(t)`, stops at the last event up to *t*. Without further
events that is 1 µs after the last time-series point, so the last value counts for 1 µs only.
Pass `end_s` to wake the clock there: `world.step_until(end_s)` then ends at `end_s`, and the
last value counts until then. Alternatively, close a run with one fixed step,
`await world.step(step_size_s=t - world.clock.time)`. When a run ends at a point's time, that
point is not applied yet; the next step applies it.

A task scheduled for the exact time *t* of a value (a periodic task with the series' period, for
example) reads the previous value: tasks run when a step ends, values are applied when the next
one starts. React to `PowerUpdateInfo` instead, or poll later: with discrete steps any time after
*t* works, with fixed steps not before the end of the step that applies the value (the first one
starting at or after *t*).

## Binding agents

`entities()` offers one entity per row of the `gen`, `sgen`, `load` and `storage` tables. The
agent id is `"<table>-<index>"`, such as `gen-0`, and `bind={"id": ComponentRef(...)}`.
`relevant_types` limits the entities, and the time series replayed, to some of these tables; the
KPIs still count all four. One agent per component: binding a second raises {class}`ValueError`,
binding to a row that does not exist {class}`KeyError`. mango registers an agent before the
environment binds it, so after a failed bind the agent stays in `world.agents`, unbound;
`world.deregister(aid)` removes it.

The `ext_grid` is no entity: nothing models import or export, and its `poly_cost` (an import
price, for example) is not counted in `cost_eur`.

`regulate` accepts setpoints within the component's `[min_p_mw, max_p_mw]`; for a renewable
`max_p_mw` is its current availability. Without `min_p_mw` the floor is 0 for a gen or sgen and
there is none for storage (negative is discharging); a gen or storage without `max_p_mw` has no
ceiling. Anything else (NaN, inf, `None`, a string) raises {class}`ValueError`.

## Observations and actions

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: entities
```

## Public observations

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: public
```

Every agent, bound or not, reads them, so a generator's agent sees the system without a time
series of its own: `demand_mw - generation_mw` is what is still missing, and
`demand_mw - renewable_mw` the residual demand. They have no event: only the agent bound to a
replayed component gets `PowerUpdateInfo`. Other agents poll after each point (see
[Time](#time)) or are told by a bound agent.

## Events

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: events
```

`PowerUpdateInfo` is an agent event: it goes only to the agent bound to the updated component
(handle it in {meth}`Role.on_agent_event <mango.Role.on_agent_event>`). It carries no payload;
read the new value with `port.observe("max_active_power")`.

## KPIs

```{env-card} mango_energy_environments.PowerSystemsBehavior
:part: kpis
```

Both KPIs integrate over the simulated time, step by step: what holds at the start of a mango
step counts for the whole step. A reaction counts from the step in which it takes effect. An
agent that regulates directly in its `on_agent_event` acts within the step that applies the
value. A reaction that travels by message or a scheduled task takes effect when that step ends:
with discrete steps 1 µs later (plus any message delay), with fixed steps one full step later,
so every such reaction counts one step late. KPIs from runs with different step sizes are
therefore not comparable.

Besides the KPIs, `behavior.record` keeps one row per step:

| Key | Content |
|---|---|
| `t_s`, `dt_s` | start and length of the step (s) |
| `generation_mw`, `demand_mw` | gen + sgen - storage charging, and the loads, as counted in `imbalance_mwh` |
| `renewable_mw` | available renewable power (`max_p_mw` of the in-service sgens) |
| `cost_eur_per_h` | `poly_cost` at these powers |
| `gen-0`, `sgen-3`, ... | power of every gen, sgen and storage (`p_mw` capped at `max_p_mw`, NaN out of service) |

The 1 µs step that starts at a time-series point, while agents react to it, is folded into the
next row: that row starts at the point and shows the state after the reaction. Rows still differ
in length, so weight them by `dt_s` as the KPIs do. `pd.DataFrame(behavior.record)` gives a
table; `(record.demand_mw * record.dt_s).sum() / 3600` is the demand in MWh.

## Example

The generator follows the load's demand time series. On every `PowerUpdateInfo`, the load's
agent sends the new demand to the generator's agent as a mango message, and that agent sets its
generator to it. Each agent observes and acts only on its own component. The message arrives
1 µs after each change (after the first, at time 0, in a step of length 0), and the record folds
that 1 µs step into the next row, so the imbalance is zero.
`end_s` makes the run last the full three hours.

```{literalinclude} ../../../examples/scheduling.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerSystemsBehavior`,
{class}`~mango_energy_environments.ComponentRef`,
{class}`~mango_energy_environments.PowerUpdateInfo` and
{func}`~mango_energy_environments.timeseries_from_profiles` in the
[API reference](../reference/environments.md#power-systems-scheduling).
