# Multi-energy restoration

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: overview
```

## When to use it

Restoration of coupled power, gas and heat networks after failures. Agents shed and restore
load, set reactive power and pressure, and reconfigure branches. monee solves the multi-energy
flow, including the dynamics between steps: gas linepack, thermal capacitance and storage.

The physics makes this the slowest environment. The solver must fit the net's formulation:
the default, Gurobi (see {doc}`../getting-started/installation`), for mixed-integer
formulations such as monee's MISOCP; `solver=None` (Ipopt) for monee's default nonlinear
formulation. The benchmark worlds below use Ipopt. A net with an islanding configuration
always solves on Gurobi, whatever `solver` says. With a solver that does not fit, the
solves fail: a failed initial solve logs which solver fits which formulation, the curtailment KPIs
are NaN while the latest solve has failed, `solve_ok` is `False`, and observations show the
last successful solve (the unsolved net before the first). A later solve, after a failure or
an action changed the net, may still succeed, so a run can mix solved and failed states;
`physics_solves_failed` counts the failures.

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
world = create_restoration_world(my_monee_net, seed=0)  # your own monee network, Gurobi
behavior = world.environment.behavior
```

A message delay is drawn from an exponential distribution with mean
`0.02 s × hops`, where *hops* is the number of physical edges between the two agents' nodes,
at least 1 ({func}`~mango_energy_environments.enable_poisson_com_for_monee`). `seed` makes the
delays reproducible; `with_communication=False` uses a fixed delay (`static_delay_s`) instead.
The benchmark factories pass their keyword arguments on to `create_restoration_world`, with
`solver=None` as their default.

The physics settings of {class}`~mango_energy_environments.RestorationEnvironmentBehavior` set
how agent time maps to physical time. The factories take `physics_time_scale`,
`physics_interval_s` and `physics_solve_time_limit_s` (a wall-clock cap per Gurobi solve of a
net with islanding); `energy_flow_cooldown_s` (default 0.1 s) is set on the behavior only:

`physics_time_scale`
: Physical seconds per simulated second. A solve integrates
  `elapsed_s × physics_time_scale / 3600` hours, so seconds of agent communication can span
  hours of physics.

`physics_interval_s`
: Solve at least this often, even when nothing changed, so that dynamics such as linepack
  depletion keep integrating while agents are quiet. Without it, solves are event-driven.

`energy_flow_cooldown_s`
: Minimum simulated time between two solves triggered by actions. The environment wakes the
  clock to solve an action at the latest of its own time, the end of the running step and the
  last solve plus the cooldown. Stepping event by event (`step_until`), observations therefore
  lag an action by at most the cooldown. Fixed steps (`world.step(step_size_s=60)`) ignore
  wakeups: the solve waits for the first step start at or after that time, up to one step
  later.
  `flush_energy_flow()` solves at once.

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

`p_mw` of a load or generator is its rating (negative for generation); the power it draws or
supplies is `p_mw × regulation`, and `regulation` is 0 while the unit is cut off. External grids
and grid-forming generators report their solved `p_mw`.

Every agent, bound or not, can read whether the latest solve succeeded:

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: public
```

## Failures

A {class}`~mango_energy_environments.Failure` deactivates branches or nodes, or applies a
custom function to the net, `delay_s` seconds after it is scheduled (a negative `delay_s`
raises `ValueError`):

```python
from mango_energy_environments import Failure

async with world:
    behavior.schedule_failure(world, Failure(delay_s=2.0, branch_ids=[branch.id]))
    await world.step_until(10.0)
```

A failed node takes every branch at it out of service. A coupler such as a CHP is switched
off as a whole when a failure breaks it (one of its own nodes or branches, or a port node,
fails) or cuts a port node off: into an island without an external grid (with islanding, a
grid-forming unit also counts), or with neither a branch besides the coupler's own nor an
external grid at it. monee cannot solve a coupler that runs on nothing.

At a failure's trigger time, the environment applies it (with `physics_interval_s`, after
solving the pre-failure net up to that time), calls the failure callbacks
(`on_branch_failure` and the like), solves, and then broadcasts every failure to all agents
as a global event, so a handler observes the post-failure state:

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: events
```

A failure scheduled while a step runs, for example from an event handler to model a
cascade, fires at the start of the next step, 1 µs later at the earliest.

To start from a degraded network instead, apply failures before the simulation with
`behavior.apply_failures([...])`. This emits no events.

## Running and reading KPIs

mango steps from one registered event to the next: message deliveries, agent task wakeups, and
the wakeups the environment registers for failures, pending action solves and
`physics_interval_s`. Each environment wakeup adds a step of 1 µs that starts at the
wakeup time, and agents' `on_step` see it. `world.step_until(t)` runs the events of the next
`t` seconds and stops at the last of them; the clock ends `t` seconds later only if an event
falls exactly there. Otherwise it stays at the last event (2.000001 after a failure at 2 s,
say), and a failure scheduled afterwards counts its `delay_s` from there. A failure exactly at
the end of `step_until` is applied at the start of the next step. If the next event is more
than `t` seconds away, `step_until(t)` does not move the clock at all, so a loop around a short
`step_until` never ends.

To sample KPIs over time, advance in fixed steps. A fixed step applies and solves what fell due
inside it at the start of the next step, so the KPIs read after a step show the state as of
its start:

```python
samples = []
async with world:
    behavior.schedule_failure(world, Failure(delay_s=2.5, branch_ids=[branch.id]))
    for _ in range(10):
        await world.step(step_size_s=1.0)  # the failure, due at 2.5 s, fires at 3 s
        samples.append((world.clock.time, behavior.kpis()))  # first seen at 4 s
```

`kpis()` and the observations show the last solve; the curtailment KPIs are instantaneous,
unserved demand at that solve, not totals over the run. For the state at the end of a run, call
`behavior.flush_energy_flow()`, which solves at the current time: with `physics_interval_s=1`,
`step_until(5)` solves at 1, 2, 3 and 4 s, but not at 5 s.

## KPIs

```{env-card} mango_energy_environments.RestorationEnvironmentBehavior
:part: kpis
```

## Example

A branch fails after two seconds; an agent with a `FailureWatcher` role hears about it, and a
load is regulated down to half.

```{literalinclude} ../../../examples/restoration.py
:language: python
```

## API

{class}`~mango_energy_environments.RestorationEnvironmentBehavior`, the failure types and the
topology helpers are in the [API reference](../reference/environments.md#multi-energy-restoration).
The world factories and monee helpers are in {doc}`../reference/worlds`.
