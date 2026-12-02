# The environment contract

A mango {class}`~mango.simulation.environment.Behavior` runs a simulation, but does not say
what an agent can see or do, in which units, or how it binds to a part of the network. Every
environment in this package therefore implements
{class}`~mango_energy_environments.contract.EnergyBehavior`: a declaration and a few methods
with fixed rules.

## What every environment provides

`info`
: A static {class}`~mango_energy_environments.contract.EnvInfo`: summary, backend, time model,
  conventions and assumptions; for each entity kind its observations and actions as
  {class}`~mango_energy_environments.contract.Quantity` (unit, meaning, range); the public
  observations, events and KPIs. Every environment page is generated from it; its *Range*
  column shows static bounds only, and bounds that depend on the component are in the meaning.

`entities()`
: Every *entity*, the contract's term for what an agent binds to, such as a generator, a load
  or a device. Each is an {class}`~mango_energy_environments.contract.Entity` (`aid`, `kind`,
  `bind`).

`observe(aid)` and `observe(aid, name)`
: All observations of the bound entity and the public ones as a dict, or the one called
  `name`.

`act(aid, action, value)` and `has_action(aid, action)`
: Apply an action, or check whether this entity offers it. An entity may offer only some of
  its kind's actions; a load has nothing to regulate, for example.

`kpis()`
: The KPIs declared in `info`, as floats. Environments with a physics solve count the failed
  solves as a KPI, and a KPI that a failed solve leaves unknown is NaN, so a failure never
  passes for a good result.

## Binding agents

An agent is bound to an entity when it is registered with the entity's `bind` keywords, which
mango's `world.register` passes on to the environment's `install`:

```python
for entity in behavior.entities():
    world.register(make_agent(entity), suggested_aid=entity.aid, **entity.bind)
```

{func}`~mango_energy_environments.contract.install_agents` is this loop, except that it
registers no agent for an entity when `make_agent` returns `None`.

An agent registered without `bind` keywords stays unbound: that is how coordinators and
aggregators join the world. Some environments offer more ways to bind than `entities()` lists,
such as one agent for all components at a bus of the copper plate; their pages document them.

`install` also gives every agent its {class}`~mango_energy_environments.contract.Port`, whose
methods are the ones above with the agent's own id. Agents use their port; the methods with an
explicit `aid` are for the experiment.

A bind that fails, such as a `KeyError` for an unknown component, leaves the agent registered
but unbound; `world.deregister(aid)` removes it, and a new agent object can then take its place.

An entity has one agent. Binding a second agent to it raises `ValueError` in the copper plate
and scheduling environments; the others accept it with a warning, and the last action of either
agent wins.

## Rules

Errors are loud
: `observe(aid, name)` and `act` raise `KeyError` for an unbound agent or an unknown
  observation or action, and `ValueError` for a value outside the declared range or one that is
  not a finite number (NaN, ±inf, `None`, a string). Only `observe(aid)` returns `{}` for an
  unbound agent. Public observations (`info.public`) need no binding.
  Inside a message handler, catch these errors: mango stops an agent's message loop when
  `handle_message` raises, and the simulated world then waits for that agent forever.

Setpoints are absolute
: An action sets a value rather than changing it, so a duplicated message changes nothing.
  Messages that arrive out of order still apply in arrival order: the last to arrive wins.
  (The restoration environment's `switch` without an argument still toggles.)

The environment owns time
: Time series, failures and other scheduled changes run on the environment's own agenda,
  whether or not an agent is bound to the component.

Runs are reproducible
: Randomness comes from an explicit `seed`; there is no global random state and no wall clock.
  (Exception: the scheduling environment given neither `start_datetime` nor a time series starts
  at the current time.)

KPIs measure, they do not reward
: A KPI describes the network, such as unserved energy, imbalance or failed solves, and says
  whether lower or higher is better. How to weigh KPIs is up to the experiment.

Units are explicit
: Every quantity in `info` has a unit from
  {data}`~mango_energy_environments.contract.UNITS`. Names carry a unit suffix where the unit is
  not obvious (`delay_s`, `p_mw`, `vm_pu`).

| Unit | Meaning |
|---|---|
| `MW`, `Mvar`, `MWh` | Active power, reactive power, energy (grid scale) |
| `kW`, `kWh` | Active power, energy (household scale) |
| `kg/s`, `kg` | Mass flow (gas and heat), mass (hydrogen) |
| `pu`, `%` | Per unit of a nominal value (voltage, pressure), percent (line loading) |
| `K`, `deg`, `kA` | Temperature, angle, current |
| `m`, `m/s` | Position and distance, velocity |
| `s`, `h` | Time, interval length |
| `EUR`, `EUR/MWh`, `EUR/kWh` | Money, price |
| `1` | Dimensionless number, such as a fraction or a count |
| `-` (shown as —) | Not a number: dict, list, identifier, flag |

## Checked, not just documented

`tests/test_contract.py` runs every environment against its own `info`: metadata, units,
bindings, observations, errors and KPIs must match the declaration. The documentation build
fails on a missing unit or description, so a declaration cannot drift from the code unnoticed.

The classes are documented in the {doc}`../reference/contract` reference.
