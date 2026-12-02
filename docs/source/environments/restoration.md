# Multi-energy restoration

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: overview
```

## When to use it

Use it for restoration of coupled power, gas and heat networks when the timing of single
messages and actions matters. Agents shed and restore load, set reactive power and pressure,
and switch branches; monee solves the multi-energy flow after each change and carries the
dynamics between solves (gas linepack, thermal capacitance, storage). The
{doc}`multi-energy environment <multi-energy>` uses the same networks and failures on an
interval grid. The physics makes this the slowest environment.

## How it works

The environment changes a monee network in place: actions set setpoints and switch states,
failures take components out of service. There are no intervals: mango's clock jumps from event
to event in simulated seconds, and the environment solves the network:

- **after actions.** An action changes the network at once; the solve follows no earlier than
  `energy_flow_cooldown_s` (default 0.1 s) after the previous one, so actions in quick
  succession share one solve.
- **at each failure** (see [Failures](#failures)).
- **every `physics_interval_s`**, if set, so that dynamics such as linepack depletion keep
  integrating while agents are quiet.
- **on `behavior.flush_energy_flow()`**, at once, for example at the end of a run.

Each solve is one monee step over the time since the previous solve, stretched by
`physics_time_scale` (physical seconds per simulated second), so seconds of agent communication
can span hours of physics. Observations show the last successful solve. Without agents, units
keep their monee setpoints and branches their switch states; only failures change the network.

### Advancing the clock

- `world.step_until(t)` runs event by event, so an action is solved at most
  `energy_flow_cooldown_s` later. It stops at the last event within the next `t` seconds; with
  none, the clock does not move, so a loop around a short `step_until` never ends.
- `world.step(step_size_s=...)` advances in fixed steps and ignores the environment's wakeups:
  what falls due inside a step (a pending solve, a failure) is handled at the start of the next
  step, up to one step later.

### Solver

The solver must fit the network's formulation, or every solve fails. The default
`solver="gurobi"` (needs a licence, see {doc}`../getting-started/installation`) fits
mixed-integer formulations such as monee's MISOCP; `solver=None` (Ipopt) fits monee's default
nonlinear formulation, which the benchmark networks use. A network with an islanding
configuration always solves on Gurobi.

### Failures

A {class}`~mango_energy_environments.Failure` deactivates branches or nodes (by monee id), or
applies your own function to the network (`custom`), `delay_s` seconds after it is scheduled:

```python
from mango_energy_environments import Failure

async with world:
    behavior.schedule_failure(world, Failure(delay_s=2.0, branch_ids=[branch.id]))
    await world.step_until(10.0)
```

When a failure triggers, the environment applies it, calls the failure callbacks
(`on_branch_failure` and the like), solves, and then broadcasts the failure events, so a
handler observes the post-failure state. A failure scheduled while a step runs, for example
from an event handler to model a cascade, fires at the start of the next step. A failed branch
keeps its `on_off` and only its flows read NaN, so `switch` on it is accepted but restores
nothing; watch the failure events instead. A failed node
takes every branch at it out of service; a coupler such as a CHP that a failure breaks or cuts
off is switched off as a whole.

To start from a degraded network, apply failures before the run with
`behavior.apply_failures([...])`; this emits no events.

## Binding agents

`entities()` offers every node, every unit at a node (a *child*) and every branch, with
`bind={"id": ..., "type": "node" | "child" | "branch"}`. The agent ids are `node.tid` (such as
`node-3`), `child.tid` and, for a branch,
{func}`create_branch_aid(branch.id) <mango_energy_environments.create_branch_aid>` (such as
`branch-7-3`). {func}`~mango_energy_environments.contract.install_agents` registers one agent
per entity, or none where `make_agent` returns `None`:

```python
install_agents(world, lambda e: None if e.kind == "branch" else MyAgent())
```

An agent registered without `id` and `type` is unbound: it reads `solve_ok`, while
`port.observe(name)` for any other name and `port.act` raise `KeyError`.
{func}`~mango_energy_environments.topology_based_on_grid`,
{func}`~mango_energy_environments.topology_based_on_grid_groups` and
{func}`~mango_energy_environments.topology_based_on_sector_grid` build a mango topology that
mirrors the physical network, so agents talk to their physical neighbours.

## Observations and actions

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: entities
```

An action changes the network at once, but observations show it only after the next solve (see
[How it works](#how-it-works)).

## Public observations

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: public
```

Every agent, bound or not, can read `solve_ok`. Before the first successful solve, the other
observations show the unsolved network.

## Events

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: kpis
```

The curtailment KPIs are instantaneous: unserved demand at the last solve, not totals over the
run. There is no record (`behavior.net_results.network` is the last solved monee network), so
sample the KPIs in fixed steps to follow them over time. They show the state as of the step's
start:

```python
samples = []
async with world:
    behavior.schedule_failure(world, Failure(delay_s=2.5, branch_ids=[branch.id]))
    for _ in range(10):
        await world.step(step_size_s=1.0)  # the failure, due at 2.5 s, fires at 3 s
        samples.append((world.clock.time, behavior.kpis()))  # first seen at 4 s
```

While the latest solve has failed, the curtailment KPIs are NaN; a later solve may succeed
again, and `physics_solves_failed` counts the failures.

## Scenarios

The world factories build a complete world: the environment on a monee network and a
communication simulation whose message delays grow with the physical distance between sender
and receiver.

```python
from mango_energy_environments import (
    create_cigre_benchmark_restoration_world,
    create_restoration_world,
    create_small_benchmark_restoration_world,
)

world = create_small_benchmark_restoration_world(seed=0)  # small monee benchmark
world = create_cigre_benchmark_restoration_world(seed=0)  # CIGRE MV network
world = create_restoration_world(my_monee_net, seed=0)  # your own monee network, Gurobi
behavior = world.environment.behavior
```

A message delay is exponential with mean 0.02 s per hop between the agents' nodes
({func}`~mango_energy_environments.enable_poisson_com_for_monee`); `seed` makes it
reproducible, `with_communication=False` uses a fixed `static_delay_s`. The benchmark factories
default to `solver=None` (Ipopt) and pass their keyword arguments on to
`create_restoration_world`, which also takes `physics_time_scale`, `physics_interval_s` and
`physics_solve_time_limit_s` (a wall-clock cap per solve of a network with islanding);
`energy_flow_cooldown_s` is set on the environment only.

## Example

A branch fails after two seconds; a `FailureWatcher` role on the agent of `node-0` receives the
failure event, and a load is regulated down to half. The script prints the KPIs at the end.

```{literalinclude} ../../../examples/restoration.py
:language: python
```

## API

{class}`~mango_energy_environments.RestorationEnvironmentBehavior`, the failure types and the
topology helpers are in the [API reference](../reference/environments.md#multi-energy-restoration).
The world factories and monee helpers are in {doc}`../reference/worlds`.
