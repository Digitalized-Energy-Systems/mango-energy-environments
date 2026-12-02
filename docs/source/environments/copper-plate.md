# Copper plate

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: overview
```

## When to use it

Use it to benchmark distributed dispatch algorithms. Without grid physics, results depend only
on the algorithm and the data. For voltages, line loading or losses, use the
[power flow](power-flow.md); for device models settled interval by interval, the
[feeder](feeder.md).

## How it works

The copper plate runs a prepared {class}`~mango_energy_environments.network.Network`:
components (generators, renewables, storage, loads) with power bounds per time step and a cost,
and the lines between their buses (see {doc}`../guide/networks`). There are no dynamics. Agents
see the whole horizon at once, and each sets one schedule over the whole horizon for its
component. mango's clock only carries the agents' messages.

Lines decide two things: which agents are neighbours, and which components share a balance.
Components at the same bus or at buses joined by a line are connected in
{func}`~mango_energy_environments.network.connection_graph`; each connected part is an
*island*. Within an island, energy moves freely at every time step; between islands it does not,
so a generator cannot serve a load it has no line to.

Loads always draw their demand (`p_max`). A component without a schedule injects nothing, even
if its `p_min` is positive. {meth}`~mango_energy_environments.CopperPlateBehavior.balance`
returns the residual, injections minus demand in MW, per island and time step; `behavior.islands`
lists the component ids of each row. A dispatch balances when every residual is zero.

## Binding agents

`entities()` offers one entity per component, with the component id as agent id and
`bind={"id": cid}`, so {func}`~mango_energy_environments.contract.install_agents` binds one
agent per component. Alternatively, one agent owns all components at a bus and passes the
component id as the last argument:

```python
world.register(agent, suggested_aid="bus-b0", bus="b0")
agent.port.observe("components")  # ["gen", "pv"]
agent.port.observe("p_max", "pv")
agent.port.act("set_schedule", schedule, "gen")
```

Each component binds to one agent; binding it to a second, by id or by bus, raises
`ValueError`. If binding fails, `world.register` raises but the agent stays in `world.agents`,
unbound: remove it with `world.deregister(aid)` and register a new agent object (the same
object cannot be registered twice). An unbound agent
reads only the public observations; `observe()` gives `{}`, and `act` raises `KeyError`.

## Observations and actions

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: entities
```

A schedule is checked when it is set and stays in force until it is replaced. Solver output can
miss the bounds by more than the tolerance, so clip it first:

```python
schedule = np.clip(schedule, port.observe("p_min"), port.observe("p_max"))
```

Clipping covers the power limits only: a storage schedule that overfills or empties the store
still raises `ValueError`.

`observe` returns copies, and `set_schedule` keeps its own copy of the schedule.

## Public observations

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: public
```

Every agent, bound or not, reads them; a storage agent needs `dt_h` to turn MW into MWh.

## Events

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: kpis
```

The KPIs evaluate the schedules in force when `kpis()` is called. Islands balance separately, so
a surplus in one island does not cover a shortfall in another.

## Scenarios

The copper plate has no built-in scenarios. It runs any `Network`: build one by hand, as the
example does, or convert a SimBench, pandapower or PyPSA grid (see {doc}`../guide/networks`).
Converters keep the source's whole horizon; `network.slice(0, 24)` keeps the first 24 steps.

## Example

One agent per component: the PV unit feeds in its availability, and the generator covers the
rest of the demand. The {doc}`../getting-started/quickstart` explains it step by step.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
```

## API

{class}`~mango_energy_environments.CopperPlateBehavior` in the
[API reference](../reference/environments.md#copper-plate).
