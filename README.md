![lifecycle](https://img.shields.io/badge/lifecycle-experimental-blue.svg)
[![MIT License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Tests](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/actions/workflows/test.yml/badge.svg)](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/actions/workflows/test.yml)

# mango-energy-environments

Energy system simulation environments for [mango-agents](https://github.com/OFFIS-DAI/mango), the Python multi-agent systems framework.

**Networks.** Every environment runs its backend's own network model: the pandapower
environments (power flow, scheduling) a pandapower net, the monee environments (multi-energy,
restoration) a monee network, as they are; `load_simbench(code)` and `load_oberrhein()` return
pandapower grids with profiles. Only the copper plate runs the backend-neutral `Network` of
`mango_energy_environments.network`:

```
source network (PyPSA, pandapower/SimBench, ...) → from_<source>() → prepare steps → Network → copper plate
```

- `Network` = time index + `Component`s (kind, bus, `p_min`/`p_max` arrays, cost c₁/c₂, `params`)
  + lines (bus pairs); `connection_graph(net)` gives the component graph (→ mango `graph_topology`).
- `from_pypsa(pypsa.Network(path))` converts a PyPSA network (install extra `[pypsa]`):
  renewable = generator with an hourly `p_max_pu` profile; lines and links both connect agents.
- `from_pandapower(pp_net, profiles)` converts a pandapower net + absolute MW profiles per table
  (`"load"`, `"sgen"`): gen → thermal 0…`max_p_mw` (no unit commitment), sgen → renewable
  (fuel-fired biomass sgen → thermal 0…profile, as in `from_pypsa`), costs
  from `poly_cost`; lines and trafos (unless an open switch cuts them) and closed bus–bus switches
  connect buses. NaN profiles raise. `load_simbench(code)` → `(pp_net, hourly profiles)` for a
  SimBench grid (local-time labels replaced by a regular 15-min index before averaging).
- Both converters drop buses without components; lines through them are bridged
  (`bridge_lines`), so dropping a transit bus does not split the grid.
- Source-independent preparation on the `Network` (`network.prepare`): `drop_unusable_units`,
  `add_quadratic_cost(net, k, band, band_kinds)` (c₂ = k·c₁/p_nom on thermal units with c₁ > 0;
  the other units of a kind in `band_kinds` — default renewables, storage and free thermal — get
  c₂ = band/(2·p_nom), the rest c₂ = 0; `k = band = 0` = linear),
  `set_storage_defaults(net, max_hours, soc_initial, marginal_cost)` (per-carrier storage c₁).
- PyPSA-only step for building dataset files (`network.pypsa`): `keep_buses(n, buses)` (cut out a
  region).
- `save_network(net, path, meta)` / `load_network(path)`: a prepared `Network` as NetCDF (`.nc`;
  arrays zlib-compressed, per-component params as JSON, `meta` e.g. the recipe as JSON attribute),
  so a network is prepared once and reused by every run.
- `to_pandapower(net)` → `(pp_net, timeseries, refs)` runs a prepared `Network` in the pandapower
  scheduling environment: `PowerSystemsBehavior(pp_net, timeseries)`, register each agent with
  `id=refs[component_id]`. No lines are converted (a `Network` has no impedances; the
  environment runs no power flow); storage bounds follow pandapower's sign (positive = charging).

Seven environments are available. Three work on mango's clock directly:

- **Multi-energy restoration** — based on [`monee`](https://pypi.org/project/monee/)
- **Power systems scheduling** — based on [`pandapower`](https://pandapower.readthedocs.io/)
- **Copper plate** — runs a prepared `Network` without physics: energy moves freely between all
  components (one balance pool per time step); lines only decide which agents are connected.
  Agents observe whole-horizon arrays (`statics`, `p_min`, `p_max`/`demand`) and act with
  `set_schedule`; `CopperPlateBehavior.balance()` gives the residual per step. An agent is bound
  to one component (`register(..., id=cid)`) or to all components at a bus (`bus=b`); a bus
  agent passes the component id (`observe(aid, name, cid)`, `act(aid, "set_schedule", s, cid)`)
  and lists its own with `observe(aid, "components")`.

Four **interval environments** (`IntervalBehavior`) settle the world interval by interval:
agents bind by device name (`register(agent, suggested_aid=name, device=name)`), observe and
act through their port (`self.port`), and share one vocabulary (`power`, `params`,
`state`; public `net`, `residual`, `prices`, `interval`, `dt_h`; actions `regulate`,
`schedule`; > 0 = feed-in), so an agent written against it runs in each of them:

- **Power flow** (`PowerFlowBehavior`) — AC power flow (pandapower) on any pandapower or
  SimBench grid with profiles; agents see `vm_pu` and `loading_percent`, curtail and set
  `set_q`; KPIs on line loading, voltage band, losses, curtailment. `load_oberrhein()` builds
  pandapower's MV Oberrhein grid under high load.
- **Multi-energy** (`MultiEnergyBehavior`) — coupled power, heat and gas (monee, default solver
  Ipopt, no Gurobi), one solve per interval; failures as events, `switch` for lines and the
  tie line, `regulate` for heat pumps, CHPs and loads; unserved energy per carrier.
  `coupled_scenario()` builds a small coupled network with a failing line and a tie line.
- **EV fleet** (`EVFleetBehavior`) — EVs drive between charging sites on mango's `Area2D`
  (`drive_to`, driving costs time and energy), sites with their own load, PV and charging
  points, owners' trips; `EVFleetBehavior.street_grid()` builds three sites on a street grid.
- **Feeder** (`FeederBehavior`) — device models on one copper-plate feeder (PV, households,
  generators, batteries, a heat pump with a hot-water tank, an electrolyser, a flexible load)
  and an optional exchange (`market="uniform"` or `"pay-as-bid"`, action `bid`).

---

## Concept

Each environment is a mango `Behavior` passed to
`create_world(environment=DefaultEnvironment(behavior=...))` and implements the shared
**environment contract** (`mango_energy_environments.contract.EnergyBehavior`):

- `info` declares the entity kinds with their observations and actions (unit, meaning, bounds),
  the events, KPIs, time model, sign conventions and requirements;
- `entities()` lists every component an agent can bind to; `install_agents(world, make_agent)`
  registers one agent per entity (`world.register(agent, suggested_aid=e.aid, **e.bind)`);
- `observe(aid)` returns all observations as a dict, `observe(aid, name)` one of them;
  `act(aid, action, value)` and `has_action(aid, action)`; `kpis()`;
- unknown agents, observations or actions raise `KeyError` (only `observe(aid)` returns `{}`
  for an unbound agent), values outside the declared bounds `ValueError`;
- every installed agent gets a `Port` (`agent.port`; in roles
  `self.context.service_of_type(Port)`): `port.observe(name)`, `port.act(action, value)` and
  `port.has_action(action)` reach only its own component and the public observations. Agents
  use their port; the methods with an `aid` are for the experiment.

`tests/test_contract.py` checks every environment against its `info`. The documentation in
`docs/` (Sphinx, built on Read the Docs via `.readthedocs.yaml`) renders each environment's
card from `info`; runnable examples are in `examples/`.

---

## Scope of this package

This package is one of three with separate responsibilities:

- **mango-energy-environments** — simulation and representation of energy networks for mango, in
  two modes: **physical** (runs on the real frameworks — pandapower, monee — incl. their physical
  calculations) and **copper-plate** (physics skipped; lines only decide which agents are connected,
  energy moves freely between any actors; used by the benchmark). Networks, components, time series,
  observe/act, binding agents to network elements (one component or a whole bus), network sources (e.g. PyPSA) converted into backend networks,
  generic preparation steps. Existing functionality (monee restoration, pandapower scheduling) is
  kept. No distributed-algorithm or benchmark logic.
- **distributed-resource-optimization** — only the logic of the distributed algorithms, as generic
  as possible (usable for non-energy problems too) and built on mango as far as possible, including
  the generic mango carrier/role. No PyPSA, network or benchmark logic.
- **energy-scheduling-benchmark** — builds the benchmark from the other two: the economic-dispatch
  problem formulation, storage model, central-dispatch optimum, benchmark roles (leader, bus agents),
  concrete datasets, runs and comparisons.

Dependencies point one way only: energy-scheduling-benchmark → the other two; mango-energy-environments
and distributed-resource-optimization never import each other.

## Installation

```bash
pip install mango-energy-environments
```

Or in development mode from the repository root:

```bash
pip install -e .
```

**Requirements:** Python ≥ 3.11, `mango-agents`, `monee`, `pandapower`, `networkx`, `pandas`, `numpy`.
The restoration environment solves with **Gurobi** (`base/monee.py`) and needs a Gurobi
installation + license; all other environments do not (the multi-energy environment uses
monee's default solver, Ipopt).

---

## Multi-Energy Restoration Environment

The restoration environment wraps a `monee` multi-energy network.  It:

- Advances the physics with a persistent `monee.Stepper` after agent actions (at most every
  `energy_flow_cooldown_s`), after failures and every `physics_interval_s`.
- Supports scheduled failures (branches, nodes, custom callables) that fire at user-defined simulation times.
- Agents bind to a node, child or branch (`install(agent, id=..., type=...)`); actions
  `regulate` (fraction 0…1), `set_q`, `set_pressure`, `switch(on)` (absolute; without argument it toggles).
- Provides helpers to build a mango `Topology` that mirrors the physical network graph.

Example: [`examples/restoration.py`](examples/restoration.py).

---

## Power Systems Scheduling Environment

The scheduling environment wraps a `pandapower` network and replays time-series data as the simulation progresses.  It provides:

- Time-series updates of `max_p_mw` at the right simulation times, for every component
  (also those without an agent); the bound agent receives `PowerUpdateInfo`.
- Per-agent observers: `"active_power"`, `"max_active_power"`, `"statics"`.
- Per-agent `regulate` action (MW setpoint) for thermal generators, renewables, and storage.

Example: [`examples/scheduling.py`](examples/scheduling.py) (copper plate:
[`examples/copper_plate.py`](examples/copper_plate.py)).

---

## Express API

High-level factory functions for common scenarios:

```python
from mango_energy_environments import (
    create_restoration_world,
    create_small_benchmark_restoration_world,
    create_cigre_benchmark_restoration_world,
    enable_poisson_com_for_monee,
    fetch_example_net,
    fetch_cigre_net,
    solve_load_shedding_optimization,
    calc_general_resilience_performance,
)

# One-liner world creation; message delays grow with the physical hop distance
world = create_small_benchmark_restoration_world(seed=0)
```

---

## Development

```bash
git clone <repo>
cd mango-energy-environments
pip install -e ".[dev]"
pytest tests/
```

---

## License

[MIT](LICENSE) — Copyright (c) 2024 Rico Schrage, Digitalized Energy Systems, Carl von Ossietzky Universität Oldenburg.
