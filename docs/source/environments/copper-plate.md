# Copper plate

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: overview
```

## When to use it

The copper plate is the benchmark mode for distributed dispatch algorithms. There is no grid
physics, so results depend only on the algorithm and the data. The lines of the
{doc}`prepared network <../guide/networks>` only decide which agents are neighbours (see
{func}`~mango_energy_environments.network.connection_graph`).

It is not meant for questions about voltages, line loading or losses. For those, use a
physical environment.

## Binding agents

`entities()` offers one entity per component, with the component id as agent id and
`bind={"id": cid}`. Alternatively, one agent can own all components at a bus:

```python
world.register(agent, suggested_aid="bus-b0", bus="b0")
behavior.observe("bus-b0", "components")  # ["gen", "pv"]
behavior.observe("bus-b0", "p_max", "pv")  # pass the component id
behavior.act("bus-b0", "set_schedule", schedule, "gen")
```

A bus agent passes the component id as the last argument of `observe` and `act`. A
one-component agent can leave it out.

## Observations and actions

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: entities
```

Schedules stay with the environment until they are replaced.
{meth}`~mango_energy_environments.CopperPlateBehavior.balance` returns the residual per time
step (injections minus demand, MW). Components without a schedule inject nothing.

## KPIs

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: kpis
```

## Example

One agent per component. The PV unit feeds in its availability, and the generator covers what
is left of the demand. The {doc}`../getting-started/quickstart` explains it step by step.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
```

## API

{class}`~mango_energy_environments.CopperPlateBehavior` in the
[API reference](../reference/environments.md#copper-plate).
