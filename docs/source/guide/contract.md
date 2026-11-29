# The environment contract

mango's environment API is deliberately general. An environment is a
{class}`~mango.simulation.environment.Behavior` with `initialize`, `on_step` and `install`
hooks that may emit events. That is enough to run a simulation, but it does not say what an
agent can see or do, in which units, or how agents are bound to an energy network. Every
environment in this package therefore implements
{class}`~mango_energy_environments.contract.EnergyBehavior`, which adds a declaration and a
small set of methods with fixed rules.

## What every environment provides

`info`
: A static {class}`~mango_energy_environments.contract.EnvInfo` that describes the
  environment: summary, backend, requirements, time model, sign conventions and assumptions.
  For each entity kind it lists the observations and actions as
  {class}`~mango_energy_environments.contract.Quantity` (unit, meaning, range). It also lists
  the events the environment emits and its KPIs. Every environment page is rendered from it.

`entities()`
: Every component an agent can bind to, as
  {class}`~mango_energy_environments.contract.Entity` (`aid`, `kind`, `bind`).

`observe(aid)` and `observe(aid, name)`
: All observations of the bound component and the public ones as a dict, or the one called
  `name`.

`act(aid, action, value)` and `has_action(aid, action)`
: Apply an action, or check whether this component offers it. A component offers a subset of
  its kind's actions; a load has nothing to regulate, for example.

`kpis()`
: The KPIs declared in `info`, as floats. Where a physics solve can fail (restoration, power
  flow, multi-energy), a KPI that a failed solve leaves unknown is NaN, so a failure never
  passes for a good result, and the failure count is always included. The power flow and
  multi-energy environments also offer `kpis(skip_failed=True)`: the KPIs over the solved
  intervals only, plus the solved share (`converged_share`, `solved_share`).

## Binding agents

An agent is bound to an entity when it is registered with the entity's `bind` keywords:

```python
for entity in behavior.entities():
    world.register(make_agent(entity), suggested_aid=entity.aid, **entity.bind)
```

mango's `world.register` passes the keywords on to the environment's `install`.
{func}`~mango_energy_environments.contract.install_agents` is exactly this loop; if `make_agent` returns
`None`, the entity is skipped. Afterwards the agent id is the entity's `aid`.

`install` also gives every agent, bound or not, its
{class}`~mango_energy_environments.contract.Port`: `agent.port` in the agent,
`self.context.service_of_type(Port)` in its roles. `port.observe(name)`,
`port.act(action, value)` and `port.has_action(action)` are the methods above with the agent's
own id, under the same rules. Agents use their port; the methods with an explicit `aid` are for
the experiment.

An agent registered without `bind` keywords stays unbound. That is how coordinators,
aggregators or any other agents without a physical component join the same world.

mango registers the agent before `install` binds it. A bind that fails (such as a `KeyError`
for a component that does not exist) leaves the agent registered but unbound;
`world.deregister(aid)` removes it.

Environments may offer more ways to bind than `entities()` lists. In the copper plate, one
agent can own all components at a bus (`bind={"bus": ...}`), for example. The environment page
documents such options.

## Rules

Errors are loud
: `observe(aid, name)` and `act` raise `KeyError` for an unbound agent or an unknown
  observation or action, and `ValueError` for a value outside the declared range or one that is
  no finite number (NaN, ±inf, `None`, a string). Only the dict form `observe(aid)` returns
  `{}` for an unbound agent, so a loop over all agents need not check bindings first. Public
  observations (`info.public`, such as a price forecast) belong to no component, so every
  agent reads them, bound or not.

Setpoints are absolute
: An action sets a value rather than changing it relative to the current state, so a delayed
  or duplicated message cannot undo an earlier one. (For compatibility, the restoration
  environment still toggles a branch when `switch` is called without an argument.)

The environment owns time
: Time series, failures and other scheduled changes run on the environment's own agenda,
  whether or not an agent is bound to the component.

Runs are reproducible
: Randomness comes from an explicit `seed`. Environments use no wall clock and no global
  random state.

KPIs measure, they do not reward
: A KPI describes the network: unserved energy, imbalance, failed solves. Each KPI says
  whether lower or higher is better; how to weigh KPIs is up to the experiment.

Units are explicit
: Every quantity in `info` has a unit from the closed vocabulary
  {data}`~mango_energy_environments.contract.UNITS`. Argument and observation names carry unit
  suffixes where the unit is not obvious (`delay_s`, `p_mw`, `vm_pu`, `mass_flow_kgs`). The
  shared vocabulary of the [interval environments](interval-environments.md) (`power`,
  `net`, `residual`, `prices`, ...) has short names without suffix; its unit is the
  environment's power unit, stated in `info`.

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
| `-` (shown as —) | Not a number: dict, list, identifier |

## Reading an environment page

Each environment page has the same parts, generated from `info`:

- **Overview**: a summary and a fact sheet with backend, requirements, time model, sign
  conventions and modelling assumptions.
- **Observations and actions**: one tab per entity kind. Each tab lists what an agent bound to
  such an entity observes and which actions it can take, with unit, range and meaning. *Range*
  shows static bounds only; bounds that depend on the component, such as a generator's
  `[min_p_mw, max_p_mw]`, are described in the meaning. When `observe` returns more backend
  values than the table lists, a line below the table says where they are documented.
- **Public observations**: what every agent can read, bound or not.
- **Events**: what the environment emits, and when.
- **KPIs**: what it measures, in which unit, and whether lower or higher is better.

The remaining sections (purpose, binding, example) are written by hand.

## Checked, not just documented

`tests/test_contract.py` runs every environment against its own `info`. It checks that the
metadata is complete, that units come from the vocabulary, that an agent can be bound to every
entity, and that observations match the declared ones. It also checks that out-of-range actions
raise `ValueError`, that unknown names raise `KeyError`, and that `kpis()` returns exactly the
declared KPIs. The documentation build fails on a missing unit or description. A declaration
that drifts from the code therefore fails the tests or the docs build.

The classes are documented in the {doc}`../reference/contract` reference.
