# Copper plate

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: overview
```

## When to use it

The copper plate is the benchmark mode for distributed dispatch algorithms. There is no grid
physics, so results depend only on the algorithm and the data. The lines of the
{doc}`prepared network <../guide/networks>` only decide which agents are neighbours and which
parts of the network can exchange energy (see
{func}`~mango_energy_environments.network.connection_graph`).

It is not meant for questions about voltages, line loading or losses. For those, use a
physical environment.

## Binding agents

`entities()` offers one entity per component, with the component id as agent id and
`bind={"id": cid}`. Alternatively, one agent can own all components at a bus:

```python
world.register(agent, suggested_aid="bus-b0", bus="b0")
agent.port.observe("components")  # ["gen", "pv"]
agent.port.observe("p_max", "pv")  # pass the component id
agent.port.act("set_schedule", schedule, "gen")
```

A bus agent passes the component id as the last argument of `observe` and `act`. A
one-component agent can leave it out. `observe()` without a name gives a bus agent one dict per
component id, even at a bus with one component. Each component binds to one agent: binding it
again, by id or by bus, raises `ValueError`.

mango registers an agent before the environment binds it. If binding fails (unknown id or bus,
or a component bound to another agent), `world.register` raises, but the agent stays in
`world.agents`, unbound. Remove it with `world.deregister(aid)` before registering it again.

## Observations and actions

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: entities
```

`observe` returns copies: changing an observed array does not change the network, and
`set_schedule` keeps its own copy of the schedule. A schedule must have one finite value per
time step within `[p_min, p_max]`. A storage schedule must also keep the stored energy between
empty and full, if the storage's `params` hold `p_nom` and `max_hours` (as the converters
set them). Anything else raises `ValueError`. The bounds allow 1e-6 MW of float rounding;
solver output can miss them by more, so clip it first:

```python
schedule = np.clip(schedule, port.observe("p_min"), port.observe("p_max"))
```

An agent without a component that calls `act` or `observe(name)` (except the public
observations) gets `KeyError`, and so does a name the component's kind does not have, for
example `observe("demand")` on a generator.

Schedules stay with the environment until they are replaced. A component without a schedule
injects nothing, even if its `p_min` is positive.

{meth}`~mango_energy_environments.CopperPlateBehavior.balance` returns the residual
(injections minus demand, MW) per island and time step. An island is a connected part of
{func}`~mango_energy_environments.network.connection_graph`; `behavior.islands` lists their
component ids, one row of `balance()` each. Energy moves freely within an island but not
between islands, so a generator cannot serve a load it has no line to.

## Public observations

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: public
```

Every agent, bound or not, reads them; a storage agent needs `dt_h` to turn MW into MWh.

## KPIs

```{env-card} mango_energy_environments.CopperPlateBehavior
:part: kpis
```

Energies and the cost are summed over all time steps, each step lasting `dt_h` hours. The cost
uses each generator's and storage unit's `(c1, c2)` on its scheduled power; demand its island
cannot cover shows up as `shortfall_mwh`.

## Example

One agent per component. The PV unit feeds in its availability, and the generator covers what
is left of the demand. The {doc}`../getting-started/quickstart` explains it step by step.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
```

## API

{class}`~mango_energy_environments.CopperPlateBehavior` in the
[API reference](../reference/environments.md#copper-plate).
