![lifecycle](https://img.shields.io/badge/lifecycle-experimental-blue.svg)
[![MIT License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Tests](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/actions/workflows/test.yml/badge.svg)](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/actions/workflows/test.yml)

# mango-energy-environments

Energy-system environments for multi-agent simulations with
[mango-agents](https://github.com/OFFIS-DAI/mango).

Agents bind to the components of an energy network (generators, loads, storage, EVs, lines,
pipes), observe them and act on them. The environment runs the network on mango's simulation
clock: it replays time series, injects failures, solves the physics where there is physics, and
reports how well the network is served. Moving a study from a fast copper-plate model to a
pandapower or monee network changes the environment, not the agents' plumbing.

- **Seven environments** from distributed dispatch without physics to AC power flow, coupled
  power, heat and gas, EV fleets and local markets.
- **One contract for all of them.** Every environment declares which components agents can bind
  to, what they observe and do (with units and ranges), its events and its KPIs. A shared test
  checks each environment against that declaration.
- **Agents see only their own component.** Every agent gets a port to its component and the
  public observations; everything else it learns from messages.
- **Real networks.** pandapower and SimBench grids, monee multi-energy networks, and PyPSA
  networks converted for the copper plate.

## Environments

| Environment | What it models | Time | Backend | Example |
|---|---|---|---|---|
| **Copper plate** `CopperPlateBehavior` | Distributed dispatch without grid physics; one balance pool per island and time step | Whole horizon at once | numpy | [copper_plate.py](examples/copper_plate.py) |
| **Power systems scheduling** `PowerSystemsBehavior` | Dispatch on a pandapower model; generator limits and demand follow time series | Time series replayed on the clock | pandapower | [scheduling.py](examples/scheduling.py) |
| **Multi-energy restoration** `RestorationEnvironmentBehavior` | Restoring coupled power, gas and heat networks after failures, with linepack and thermal dynamics | Event-driven physics solves | monee (Ipopt or Gurobi) | [restoration.py](examples/restoration.py) |
| **Power flow** `PowerFlowBehavior` | AC power flow on any pandapower or SimBench grid: voltages, line loading, losses, curtailment | Interval | pandapower | [power_flow.py](examples/power_flow.py) |
| **Multi-energy** `MultiEnergyBehavior` | Coupled power, heat and gas; failures as events, switching and dispatch of heat pumps and CHPs | Interval | monee (Ipopt) | [multi_energy.py](examples/multi_energy.py) |
| **EV fleet** `EVFleetBehavior` | EVs driving between charging sites in mango's 2-D space; scarce charging points, travel time and energy | Interval | – | [ev_mobility.py](examples/ev_mobility.py) |
| **Feeder** `FeederBehavior` | Device models (PV, batteries, heat pump, electrolyser, flexible loads) and an optional exchange (uniform price or pay-as-bid) | Interval | – | [feeder.py](examples/feeder.py) |

The four interval environments settle the world interval by interval and share one vocabulary
of observations and actions (`power`, `params`, `state`, `regulate`, `schedule`; public `net`,
`interval`, `dt_h`, and `residual` and `prices` except in the multi-energy environment), so an
agent written against it runs in each of them.

## Installation

```bash
pip install mango-energy-environments
```

This needs Python 3.11 or newer and brings mango-agents, pandapower, SimBench and monee. Two
things are optional:

- [Gurobi](https://www.gurobi.com/) (`gurobipy` with a licence; academic licences are free):
  the restoration environment's default solver, for mixed-integer monee formulations. Its
  benchmark worlds solve with Ipopt.
- **PyPSA** networks for the copper plate: `pip install "mango-energy-environments[pypsa]"`.

## Quick start

PV agents on pandapower's MV Oberrhein grid feed in half of what the sun gives; the environment
runs an AC power flow every hour and reports what that does to the grid.

```python
import asyncio

from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import PowerFlowBehavior, install_agents, load_oberrhein
from mango_energy_environments.network import RENEWABLE


class HalfFeedIn(Agent):
    """Bound to a PV unit: feeds in half of what the sun gives."""

    def on_step(self, env, clock, step_size_s):
        available_mw = self.port.observe("available_mw")[0]
        self.port.act("regulate", 0.5 * available_mw)


async def main():
    behavior = PowerFlowBehavior(*load_oberrhein(pv_scale=2.0))
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    install_agents(world, lambda e: HalfFeedIn() if e.kind == RENEWABLE else None)

    async with world:
        await world.step_until(behavior.steps * behavior.dt_s)

    print(behavior.kpis())  # max_loading_percent, voltage_violations, curtailed_mwh, ...


asyncio.run(main())
```

Each example in [`examples/`](examples) is short, asserts its result and runs in the test
suite.

## How it works

```mermaid
flowchart LR
    net[("Network<br/>pandapower · monee · ...")] --> env
    subgraph world ["mango SimulationWorld"]
        env["Environment<br/>(EnergyBehavior)"] -- "events" --> agents(["Agents"])
        agents -- "port.observe / port.act" --> env
        agents <-. "messages" .-> com["Communication<br/>simulation"]
    end
```

An environment is a mango `Behavior`, placed in the world with
`create_world(environment=DefaultEnvironment(behavior=...))`. Every environment implements the
contract `EnergyBehavior`:

- **`info`** declares the entity kinds with their observations and actions (unit, meaning,
  range), the events, the KPIs, the time model and the sign conventions.
- **`entities()`** lists what agents can bind to. `install_agents(world, make_agent)` registers
  one agent per entity; `world.register(agent, suggested_aid=..., **bind)` binds a single one.
- **Ports.** Every registered agent gets `agent.port` (in a role:
  `self.context.service_of_type(Port)`): `port.observe(name)`, `port.act(action, value)` and
  `port.has_action(action)` reach its own component and the public observations, nothing else.
- **Events** tell agents about changes: a failure as a global event, a new time-series value
  as an event to the bound agent.
- **`kpis()`** measures the outcome (unserved energy, voltage violations, imbalance, cost). KPIs
  are measurements, not rewards; how to weigh them is up to the experiment.
- **Errors are loud.** Unknown observations or actions raise `KeyError`; values outside the
  declared range, and values that are no finite number (NaN, ±inf, `None`, a string),
  `ValueError`.

Time series, failures and physics solves run on the environment's own agenda, whether or not an
agent listens, so every algorithm under test meets the same world.

## Networks

Each environment runs its backend's own model as it is: the power flow and scheduling
environments a pandapower net, the multi-energy environments a monee network. Ready-made ones:

| Function | Returns |
|---|---|
| `load_simbench(code)` | A SimBench grid as a pandapower net with hourly profiles |
| `load_oberrhein()` | pandapower's MV Oberrhein grid with a daily load and PV profile |
| `fetch_example_net()`, `fetch_cigre_net()` | monee multi-energy networks |
| `coupled_scenario()` | A small coupled power, heat and gas network with a failing line and a tie line |
| `EVFleetBehavior.street_grid()` | Three charging sites on a street grid with an EV fleet |

The copper plate runs a backend-neutral `Network` instead. It is converted from PyPSA or
pandapower (`from_pypsa`, `from_pandapower`), prepared with source-independent steps
(`drop_unusable_units`, `add_quadratic_cost`, `set_storage_defaults`) and stored as NetCDF
(`save_network`, `load_network`), so a network is prepared once and reused by every run.
[`examples/networks.py`](examples/networks.py) shows the whole path.

## Scope

This package simulates energy networks for agents. It contains no agent algorithms, rewards or
benchmark definitions:

- generic distributed algorithms live in **distributed-resource-optimization**;
- benchmark problems, datasets and comparisons live in **energy-scheduling-benchmark**.

Both build on this package; it imports neither.

## Documentation

The Sphinx documentation in [`docs/`](docs/source) has a quickstart, a user guide (how
environments, worlds and agents fit together; the contract; the interval environments;
networks), one page per environment with every observation, action, event and KPI, and the API
reference. Build it locally with:

```bash
pip install -e ".[docs]"
sphinx-build -W docs/source docs/build/html
```

## Development

```bash
git clone https://github.com/Digitalized-Energy-Systems/mango-energy-environments.git
cd mango-energy-environments
pip install -e ".[dev]"
pytest tests/
ruff check . && ruff format --check .
```

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Adding an environment is
described in [docs/source/contributing.md](docs/source/contributing.md).

## License

[MIT](LICENSE) — Copyright (c) 2024 Rico Schrage, Digitalized Energy Systems, Carl von Ossietzky
Universität Oldenburg.
