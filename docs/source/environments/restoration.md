# Multi-energy restoration

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: overview
```

## When to use it

Restoration of coupled power, gas and heat networks after failures. Agents shed and restore
load, set reactive power and pressure, and reconfigure branches. monee solves the multi-energy
flow, including the dynamics between steps: gas linepack, thermal capacitance and storage.

The physics makes this the slowest environment, and it needs a Gurobi licence (see
{doc}`../getting-started/installation`).

## Creating a world

The express factories build a complete world with the environment and a communication
simulation whose message delays grow with the physical distance between sender and receiver:

```python
from mango_energy_environments import (
    create_cigre_benchmark_restoration_world,
    create_restoration_world,
    create_small_benchmark_restoration_world,
)

world = create_small_benchmark_restoration_world(seed=0)  # small monee benchmark
world = create_cigre_benchmark_restoration_world(seed=0)  # CIGRE MV network
world = create_restoration_world(my_monee_net, seed=0)  # your own monee network
behavior = world.environment.behavior
```

A message delay is drawn from an exponential distribution with mean
`0.02 s × hops`, where *hops* is the number of physical edges between the two agents
({func}`~mango_energy_environments.enable_poisson_com_for_monee`). `seed` makes the delays
reproducible; `with_communication=False` uses a fixed delay instead.

The physics settings of {class}`~mango_energy_environments.RestorationEnvironmentBehavior` set
how agent time maps to physical time:

`physics_time_scale`
: Physical seconds per simulated second. A solve integrates
  `elapsed_s × physics_time_scale / 3600` hours, so seconds of agent communication can span
  hours of physics.

`physics_interval_s`
: Solve at least this often, even when nothing changed, so that dynamics such as linepack
  depletion keep integrating while agents are quiet. Without it, solves are event-driven.

`energy_flow_cooldown_s`
: Minimum simulated time between two solves triggered by actions. Observations can be this
  stale; `flush_energy_flow()` forces a solve.

## Binding agents

`entities()` offers every node (agent id `node.tid`), every unit at a node, called a *child*
(`child.tid`), and every branch
({func}`create_branch_aid(branch.id) <mango_energy_environments.create_branch_aid>`, such as
`branch-7-3`). Each entity has `bind={"id": ..., "type": "node" | "child" | "branch"}`.

{func}`~mango_energy_environments.topology_based_on_grid`,
{func}`~mango_energy_environments.topology_based_on_grid_groups` and
{func}`~mango_energy_environments.topology_based_on_sector_grid` build a mango topology that
mirrors the physical network, so that agents talk to their physical neighbours.

## Observations and actions

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: entities
```

## Failures

A {class}`~mango_energy_environments.Failure` deactivates branches or nodes, or applies a
custom function to the net, `delay_s` seconds after it is scheduled:

```python
from mango_energy_environments import Failure

async with world:
    behavior.schedule_failure(world, Failure(delay_s=2.0, branch_ids=[branch.id]))
    await world.step_until(10.0)
```

Every failure is broadcast to all agents as a global event:

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: events
```

To start from a degraded network instead, apply failures before the simulation with
`behavior.apply_failures([...])`. This emits no events.

## KPIs

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: kpis
```

## Example

A branch fails after two seconds; an agent with a `FailureWatcher` role hears about it, and a
load is regulated down to half. The test suite runs this example when a Gurobi licence is
available.

```{literalinclude} ../../../examples/restoration.py
:language: python
```

## API

{class}`~mango_energy_environments.RestorationEnvironmentBehavior`, the failure types and the
topology helpers are in the [API reference](../reference/environments.md#multi-energy-restoration).
The world factories and monee helpers are in {doc}`../reference/worlds`.
