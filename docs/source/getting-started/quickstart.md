# Quickstart

This page builds a complete simulation in four steps: a small network, a copper-plate
environment, one agent per component, and a dispatch whose result the environment evaluates.
It needs no solver; the simulation takes well under a second, importing the packages a few
seconds. The code is
[`examples/copper_plate.py`](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/blob/main/examples/copper_plate.py),
which the test suite runs.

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
its demand. Real networks come from converters instead (see {doc}`../guide/networks`).

## 2. Create the environment and the world

An environment is a mango {class}`~mango.simulation.environment.Behavior`. Wrap it in a
{class}`~mango.simulation.environment.DefaultEnvironment` and hand that to
{func}`~mango.simulation.world.create_world`:

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: behavior = CopperPlateBehavior
:end-before: install_agents(world
:dedent: 4
```

{class}`~mango_energy_environments.CopperPlateBehavior` runs the network without grid physics:
the components of each island (buses connected by lines) share one balance pool per time step.

## 3. Bind one agent per component

The environment lists everything an agent can bind to in `behavior.entities()`. For this network
that is:

| `aid` | `kind` | `bind` |
|---|---|---|
| `gen` | `gen` (thermal) | `{"id": "gen"}` |
| `pv` | `sgen` (renewable) | `{"id": "pv"}` |
| `load` | `load` | `{"id": "load"}` |

{func}`~mango_energy_environments.contract.install_agents` registers one agent per entity, using the
entity's `aid` as agent id and its `bind` keywords to bind it:

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: install_agents(world
:end-at: install_agents(world
:dedent: 4
```

`world.register`, and so `install_agents`, needs a running asyncio event loop: call it inside
an `async` function such as `main()`. Outside one it raises
`RuntimeError: no running event loop`.

The function you pass gets each {class}`~mango_energy_environments.contract.Entity` and returns
the agent for it, or `None` to leave the entity without an agent. Use it to give different
kinds different roles.

## 4. Observe, act, evaluate

Every registered agent gets a port, `agent.port`, through which it observes and acts on its
own component. Inside `async with world`, the environment is initialised and agents can observe
and act. Here the script takes the agents' decisions itself, through their ports: the PV unit
feeds in everything it can, and the generator covers the rest of the demand.

```{literalinclude} ../../../examples/copper_plate.py
:language: python
:start-at: pv, gen, load =
:end-before: if __name__
:dedent: 4
```

- `port.observe(name)` returns one observation, here arrays over the horizon in MW.
  `port.observe()` returns all of them as a dict.
- `port.act(action, value)` applies an action. The copper plate's only action is
  `set_schedule`: one power value per time step.
- `behavior.kpis()` evaluates the result. `max_abs_imbalance_mw` is the largest mismatch
  between supply and demand over the horizon, so a value of about 0 means the dispatch is
  balanced (float rounding leaves values like 1e-17 on real data);
  `shortfall_mwh`, `surplus_mwh` and `cost_eur` add up energy and cost over the horizon.

Which observations and actions exist, with which units and ranges, is listed on every
environment's page (for this one:
[Copper plate › Observations and actions](../environments/copper-plate.md#observations-and-actions)).
A typo does not pass silently: an unknown name raises `KeyError`, and a value outside the
declared range raises `ValueError`.

## Agents that decide for themselves

Above, the script acted on behalf of the agents. In a real study the agents decide: a mango
{class}`~mango.Role` reaches its component through the agent's port,
`self.context.service_of_type(Port)`, and reacts to what happens. These two roles come from
the [scheduling example](../environments/scheduling.md#example). Whenever the environment
replays a new demand value, it sends the load's agent a
{class}`~mango_energy_environments.PowerUpdateInfo` event; its role sends the new demand to the
generator's agent, whose role sets the generator to it:

```{literalinclude} ../../../examples/scheduling.py
:language: python
:start-at: class ReportDemand
:end-before: async def main
```

The same pattern carries over to every environment: roles observe and act through the port,
react to the events the environment emits, and talk to each other with mango messages.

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

Copper plate, pandapower scheduling or monee restoration: what each one models.
:::

:::{grid-item-card} {octicon}`database` Use real networks
:link: ../guide/networks
:link-type: doc

Convert a SimBench, pandapower or PyPSA network and run it.
:::

:::{grid-item-card} {octicon}`checklist` The contract
:link: ../guide/contract
:link-type: doc

What every environment guarantees, and how to read an environment page.
:::

::::
