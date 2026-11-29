# How it works

A simulation brings four pieces together: a **network** that describes what is simulated, an
**environment** that runs it, a mango **world** that provides the clock and the communication,
and the **agents** under study.

```{mermaid}
flowchart LR
    net[("Network<br/>pandapower · monee · ...")] --> env
    subgraph world ["mango SimulationWorld"]
        env["Environment<br/>(EnergyBehavior)"] -- "events" --> agents(["Agents"])
        agents -- "observe / act" --> env
        agents <-. "messages" .-> com["Communication<br/>simulation"]
    end
    env <--> backend["Backend<br/>numpy · pandapower · monee"]
```

Network
: What is simulated, in the model of the environment's backend: a pandapower net for the power
  flow and scheduling, a monee network for the multi-energy and restoration environments, sites
  and device models for the EV fleet and the feeder. The copper plate runs a backend-neutral
  {class}`~mango_energy_environments.network.Network`, converted from PyPSA or pandapower and
  prepared once (see {doc}`networks`).

Environment
: A subclass of {class}`~mango_energy_environments.contract.EnergyBehavior`, which is a mango
  {class}`~mango.simulation.environment.Behavior`. It holds the network, runs it on its backend
  (none, pandapower or monee), applies scheduled changes, emits events and computes KPIs.
  It enters the world as `DefaultEnvironment(behavior=...)`.

World
: mango's {class}`~mango.simulation.world.SimulationWorld`: the simulation clock, the agents, a
  communication simulation that delays messages, and the environment.

Agents
: Your mango agents, usually a {class}`~mango.RoleAgent` with roles. An agent bound to an
  entity of the environment observes it and acts on it through its port. Agents without a
  binding read the public observations and take part in communication.

## The lifecycle of a simulation

```python
behavior = CopperPlateBehavior(network)  # 1
environment = DefaultEnvironment(behavior=behavior)
world = create_world(start_time=0.0, environment=environment)  # 2
install_agents(world, make_agent)  # 3
async with world:  # 4
    await world.step_until(3600.0)  # 5
print(behavior.kpis())  # 6
```

1. **Create the environment** from its network and environment-specific settings. An
   environment and its network hold the state of one run, so create fresh ones for every
   world; an interval environment that has settled an interval raises `RuntimeError` in a
   second one.
2. **Create the world.** The communication simulation decides how long messages take; the
   restoration factories, for example, make delays grow with the physical distance between
   two agents.
3. **Bind agents.** `world.register(agent, suggested_aid=..., **bind)` calls the environment's
   `install` with the `bind` keywords of an entity, which binds the agent and gives it its
   port; {func}`~mango_energy_environments.contract.install_agents` does this for every
   entity. See [Binding agents](contract.md#binding-agents).
4. **Initialise.** Entering `async with world` starts the agents and calls the environment's
   `initialize`. The environment then puts its own agenda on the clock, such as the
   time-series points; failures you schedule later join it.
5. **Run.** `world.step()` advances to the next scheduled event (a message, a task, a
   time-series point or a failure); `world.step_until(t)` repeats that up to `t` seconds. On
   every step the environment applies what is due, solves the physics if needed and emits
   events. Agents observe and act whenever their code runs.
6. **Evaluate** with `behavior.kpis()`, or read the backend state directly
   (`behavior.balance()` of the copper plate, `behavior.pp_net` of the power flow, ...).

## Time

mango's clock counts simulated seconds from `start_time`. Each environment states its time
model on its page; in short:

| Environment | What time means |
|---|---|
| [Copper plate](../environments/copper-plate.md) | No dynamics. Agents see the whole horizon at once and set whole-horizon schedules; the clock only drives communication. |
| [Scheduling](../environments/scheduling.md) | Seconds since `start_datetime`. Each time-series point is applied at its time. |
| [Restoration](../environments/restoration.md) | Seconds of agent time. A physics solve integrates the elapsed time, optionally scaled by `physics_time_scale`, so seconds of communication can cover hours of physics. |
| [Interval environments](interval-environments.md) | Interval `k` covers `[k · dt_s, (k + 1) · dt_s)` and is settled at its end with the setpoints in force (power flow, multi-energy, EV fleet, feeder). A message sent from `on_step` in `k` is usually handled in `k + 1`. |

Scheduled changes belong to the environment, not to an agent. A time-series point or a failure
takes effect at its time even when no agent is bound to the component, and discrete-event
stepping lands exactly on those times.

## Events

Environments tell agents about changes with mango events:

- **Global events** go to every agent: {meth}`Role.on_global_event <mango.Role.on_global_event>`.
  The restoration and multi-energy environments announce failures this way.
- **Agent events** go to the agent bound to one component:
  {meth}`Role.on_agent_event <mango.Role.on_agent_event>`. The scheduling environment sends
  {class}`~mango_energy_environments.PowerUpdateInfo` when a component's time series changes.

Every environment page lists the events it emits.

## How agents reach the environment

Every agent registered in the world gets a {class}`~mango_energy_environments.Port` from the
environment: `self.port` in the agent, `self.context.service_of_type(Port)` in its roles. The
port holds the agent's sensors and actuators. It reaches the component the agent is bound to and
the public observations, and nothing else:

```python
self.port.observe("vm_pu")  # one observation of my component
self.port.observe()  # all of them, as a dict
self.port.act("regulate", 0.4)  # an action on my component
self.port.has_action("regulate")
```

So an agent cannot read or steer another agent's component; what it learns about the others, it
learns from messages. The environment object itself belongs to the experiment: the script that
builds the world reads the KPIs and the backend state from it, and its `observe(aid, ...)` and
`act(aid, ...)` take any agent id (the multi-energy environment's also take a device name, so
a script can read or set a device without binding an agent to it). mango still passes its
environment to every `on_step(env, clock, step_size_s)`; agents written for this package use
only their port.

Observations are computed at call time from the backend state, and actions change that state
immediately. When the environment recomputes derived values (such as a physics solve) is part of
its time model.

## What this package does not contain

:::{note}
This package simulates energy networks for agents. It does not contain agent algorithms,
rewards or benchmark definitions.

- **KPIs are measurements, not rewards.** They describe the network (unserved demand,
  imbalance, failed solves). What counts as a good result is decided by your experiment.
- **Algorithms live elsewhere.** Generic distributed algorithms are in
  *distributed-resource-optimization*. Benchmark problems, datasets and comparisons are in
  *energy-scheduling-benchmark*. Both build on this package; it never imports them.
:::
