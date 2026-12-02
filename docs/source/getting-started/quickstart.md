# Quickstart

This page builds a complete simulation in four steps: a small network, a copper-plate
environment, one agent per component, and a dispatch that the environment evaluates. It needs
no solver. The code is
[`examples/copper_plate.py`](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/blob/main/examples/copper_plate.py).

## 1. Describe the network

A {class}`~mango_energy_environments.network.Network` is a time index, a set of components and
the lines between their buses. Here: a thermal generator and a PV unit at bus `b0`, a load at
bus `b1`, three hourly time steps.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: import asyncio
:end-before: async def main
```

Each {class}`~mango_energy_environments.network.Component` has a kind, a bus and power bounds
`p_min` and `p_max` in MW per time step. Positive power is an injection; a load's `p_max` is
its demand. Real networks come from converters (see {doc}`../guide/networks`).

## 2. Create the environment and the world

An environment is a mango {class}`~mango.simulation.environment.Behavior`. Wrap it in a
{class}`~mango.simulation.environment.DefaultEnvironment` and pass that to
{func}`~mango.simulation.world.create_world`:

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: behavior = CopperPlateBehavior
:end-before: install_agents(world
:dedent: 4
```

{class}`~mango_energy_environments.CopperPlateBehavior` runs the network without grid physics:
per time step, the components of each island share one balance pool.

## 3. Bind one agent per component

`behavior.entities()` lists everything an agent can bind to; here `gen`, `pv` and `load`.
{func}`~mango_energy_environments.contract.install_agents` registers one agent per entity,
with the entity's `aid` as agent id:

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: install_agents(world
:end-at: install_agents(world
:dedent: 4
```

The function you pass gets each {class}`~mango_energy_environments.contract.Entity` and returns
its agent, or `None` to leave it without one. Registering needs a running asyncio event loop,
so call it inside an `async` function such as `main()`.

## 4. Observe, act, evaluate

Every registered agent gets a port, `agent.port`, through which it observes and acts on its
component. Inside `async with world`, the script acts through the ports itself: the PV unit
feeds in everything it can, and the generator covers the rest of the demand.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: pv, gen, load =
:end-before: if __name__
:dedent: 4
```

- `port.observe(name)` returns one observation, here an array over the horizon in MW.
- `port.act(action, value)` applies an action. The copper plate's only action is
  `set_schedule`: one power value per time step.
- `behavior.kpis()` evaluates the result. `max_abs_imbalance_mw` close to 0 means supply meets
  demand at every time step.

Each environment page lists its observations and actions with units and ranges (for this one:
[Copper plate › Observations and actions](../environments/copper-plate.md#observations-and-actions)).
An unknown name raises `KeyError`; a value out of range raises `ValueError`.

## Agents that decide for themselves

In a real study the agents decide. A mango {class}`~mango.Role` reaches its component through
the agent's port, `self.context.service_of_type(Port)`, and reacts to the environment's events.
In the [scheduling example](../environments/scheduling.md#example), the load's role forwards
every new demand ({class}`~mango_energy_environments.PowerUpdateInfo`) to the generator's
agent, whose role sets the generator to it:

```{literalinclude} ../../../examples/scheduling.py
:language: python
:start-at: class ReportDemand
:end-before: async def main
```

This pattern works in every environment: roles observe and act through the port, react to
events, and talk to each other with mango messages.

## Next steps

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} {octicon}`light-bulb` How it works
:link: ../guide/how-it-works
:link-type: doc

The lifecycle of a simulation, time, events, and how agents reach the environment.
:::

:::{grid-item-card} {octicon}`stack` Choose an environment
:link: ../environments/index
:link-type: doc

What each environment models, its time model and backend.
:::

:::{grid-item-card} {octicon}`database` Use real networks
:link: ../guide/networks
:link-type: doc

Load pandapower and SimBench grids, or convert networks for the copper plate.
:::

:::{grid-item-card} {octicon}`checklist` The contract
:link: ../guide/contract
:link-type: doc

What every environment guarantees, and how to read an environment page.
:::

::::
