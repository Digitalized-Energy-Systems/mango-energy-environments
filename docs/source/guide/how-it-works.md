# How it works

A simulation brings four pieces together: a **network** that describes what is simulated, an
**environment** that runs it, a mango **world** that provides the clock and the communication,
and the **agents** under study.

```{mermaid}
flowchart LR
    net[("Network<br/>pandapower · monee · ...")] --> env
    subgraph world ["mango SimulationWorld"]
        env["Environment"] -- "events" --> agents(["Agents"])
        agents -- "observe / act" --> env
        agents <-. "messages" .-> com["Communication<br/>simulation"]
    end
    env <--> backend["Backend<br/>none · pandapower · monee"]
```

Network
: What is simulated, in the form the environment's backend needs: a pandapower net, a monee
  network, device models, or a backend-neutral {class}`~mango_energy_environments.network.Network`
  (see {doc}`networks`).

Environment
: An {class}`~mango_energy_environments.contract.EnergyBehavior`, a mango
  {class}`~mango.simulation.environment.Behavior` that runs the network on its backend, applies
  scheduled changes, emits events and computes KPIs.

World
: mango's {class}`~mango.simulation.world.SimulationWorld`: the clock, the agents, the
  environment and a communication simulation that delays messages.

Agents
: Your mango agents, usually a {class}`~mango.RoleAgent` with roles. An agent bound to an
  entity observes it and acts on it; unbound agents read public observations and communicate.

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

1. **Create the environment.** It holds the state of one run, so create a fresh one per world.
2. **Create the world.** Its communication simulation decides how long messages take.
3. **Bind agents** to the entities of the environment (see
   [Binding agents](contract.md#binding-agents)).
4. **Initialise.** `async with world` starts the agents and lets the environment put its own
   agenda, such as time-series points, on the clock.
5. **Run.** `world.step()` jumps to the next event: a message, a task wake-up or an entry of the
   environment's agenda. `world.step_until(t)` repeats that for `t` simulated seconds. On every
   step the environment applies what is due, solves the physics if needed and emits events.
6. **Evaluate** with `behavior.kpis()` or the backend state (such as `behavior.pp_net` of the power flow).

## Time

mango's clock counts simulated seconds from `start_time`. What that means depends on the
environment:

| Environment | What time means |
|---|---|
| [Copper plate](../environments/copper-plate.md) | No dynamics. Agents see and schedule the whole horizon at once; the clock only drives communication. |
| [Scheduling](../environments/scheduling.md) | Seconds since `start_datetime`. Each time-series point applies at its time. |
| [Restoration](../environments/restoration.md) | Seconds of agent time. A physics solve integrates the elapsed time, optionally scaled by `physics_time_scale`. |
| [Interval environments](interval-environments.md) | Fixed intervals, each settled at its end with the setpoints in force (power flow, multi-energy, EV fleet, feeder). |

## Events

Environments tell agents about changes with mango events. **Global events** reach every agent
({meth}`Role.on_global_event <mango.Role.on_global_event>`), such as a failure in the
restoration environment. **Agent events** reach the agent bound to one entity
({meth}`Role.on_agent_event <mango.Role.on_agent_event>`), such as
{class}`~mango_energy_environments.PowerUpdateInfo` in the scheduling environment. Every
environment page lists its events.

## How agents reach the environment

Every agent in the world gets a {class}`~mango_energy_environments.contract.Port`: `self.port` in the agent,
`self.context.service_of_type(Port)` in its roles. The port reaches the agent's own entity and
the public observations, nothing else:

```python
self.port.observe("vm_pu")  # one observation
self.port.observe()  # all of them, as a dict
self.port.act("regulate", 0.4)
self.port.has_action("regulate")
```

What an agent knows about the others, it learns from messages. The environment object belongs
to the experiment script, which reads KPIs and backend state from it; mango still passes it to
`on_step`, but agents use only their port.

Observations are read from the current backend state, and actions change it immediately. When
the physics is solved again is part of the environment's time model.

:::{note}
This package contains no agent algorithms, rewards or benchmark definitions. Generic distributed
algorithms are in *distributed-resource-optimization*; benchmark problems and datasets in
*energy-scheduling-benchmark*. Both build on this package; it never imports them.
:::
