# Networks

Every environment runs the network model of its own backend. The physical environments take a
pandapower or monee network as it is; only the copper plate uses this package's backend-neutral
{class}`~mango_energy_environments.network.Network`.

| Environment | Runs | Where it comes from |
|---|---|---|
| [Power flow](../environments/power-flow.md), [power systems scheduling](../environments/scheduling.md) | a pandapower net | pandapower itself, `pandapower.networks`, {func}`~mango_energy_environments.network.load_simbench`, {func}`~mango_energy_environments.network.load_oberrhein` |
| [Multi-energy](../environments/multi-energy.md), [multi-energy restoration](../environments/restoration.md) | a monee network | monee itself, {func}`~mango_energy_environments.fetch_example_net`, {func}`~mango_energy_environments.fetch_cigre_net`, {func}`~mango_energy_environments.create_coupled_net` |
| [EV fleet](../environments/ev-mobility.md), [feeder](../environments/feeder.md) | sites, EVs and device models | the environment's own classes and scenario functions |
| [Copper plate](../environments/copper-plate.md) | a `Network` | converted from PyPSA or pandapower, then prepared |

```{mermaid}
flowchart LR
    simbench["SimBench"] -- "load_simbench" --> pp["pandapower net"]
    pp --> pf["Power flow"]
    pp --> ps["Scheduling"]
    monee["monee network"] --> me["Multi-energy"]
    monee --> re["Restoration"]
    pypsa["PyPSA"] -- "from_pypsa" --> net[("Network")]
    pp -- "from_pandapower" --> net
    net -- "prepare" --> cp["Copper plate"]
    net -. "to_pandapower" .-> ps
```

## pandapower networks

The power-flow and scheduling environments take a pandapower net directly. Build one with
pandapower, take one from `pandapower.networks`, or load a grid with profiles:

{func}`~mango_energy_environments.network.load_simbench`
: A SimBench grid and its absolute profiles for a year, averaged to hourly values.

{func}`~mango_energy_environments.network.load_oberrhein`
: pandapower's MV Oberrhein grid with daily profiles, scaled for a high load.

Both return `(pp_net, profiles)`: `profiles` maps an element table (`"load"`, `"sgen"`, ...) to
a DataFrame of absolute `p_mw`, time × element index; `load_simbench` also returns the loads'
reactive power under `("load", "q_mvar")`. That is the input of the power flow:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_simbench

pp_net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(pp_net, profiles, steps=24)  # the first day
```

The scheduling environment takes its time series per element instead
(`PowerSystemsBehavior(pp_net, {ComponentRef("load", 0): series, ...})`); its renewable series
are per unit of the sgen's size; {func}`~mango_energy_environments.timeseries_from_profiles`
builds them from these profiles.

## monee networks

The multi-energy and restoration environments take a monee network directly: one you build with
monee (for example with `monee.express`), or one of the ready-made networks
{func}`~mango_energy_environments.fetch_example_net`,
{func}`~mango_energy_environments.fetch_cigre_net` and
{func}`~mango_energy_environments.create_coupled_net`.

## The copper plate's Network

The copper plate runs without physics, so it needs no impedances, pipes or solver data: a
{class}`~mango_energy_environments.network.Network` holds just the components, their power
bounds and costs, and which buses are connected. Any source with these data can be converted
into one, prepared with source-independent steps, stored and reused in every run.

### The network model

A {class}`~mango_energy_environments.network.Network` has three fields:

`time_index`
: A {class}`pandas.DatetimeIndex`, usually hourly. Every time-dependent array has one value
  per step; a `Network` with an array of another length raises `ValueError`. The copper plate
  also needs the steps evenly spaced, since it turns MW into MWh with the step length.

`components`
: A dict from component id to {class}`~mango_energy_environments.network.Component`. A
  component with `p_min > p_max` at some step raises `ValueError`, since no power value would
  be feasible there.

`lines`
: Bus pairs joined by a line, transformer, link or closed switch. Lines carry no impedances:
  they say which buses are connected, not how power flows between them.

Each component has a kind, a bus, power bounds per time step and a cost:

| Field | Meaning |
|---|---|
| `kind` | {data}`~mango_energy_environments.network.THERMAL`, {data}`~mango_energy_environments.network.RENEWABLE`, {data}`~mango_energy_environments.network.STORAGE` or {data}`~mango_energy_environments.network.LOAD` |
| `bus` | Bus id (a string) |
| `p_min`, `p_max` | Power bounds in MW, one value per time step. Positive is injection; a load's `p_max` is its demand. |
| `cost` | `(c1, c2)`: cost c₁·p + c₂·p² with c₁ in €/MWh and c₂ in €/MW²h |
| `params` | Everything else: `carrier`, rated power `p_nom` (MW), storage `max_hours`, efficiencies, ... |

| Kind | Value | Bounds |
|---|---|---|
| Thermal generator | `"gen"` | up to rated power; from 0 (pandapower, no unit commitment) or `p_min_pu · p_nom` (PyPSA) |
| Renewable generator | `"sgen"` | 0 … available power from the profile |
| Storage | `"storage"` | negative = charging, positive = discharging |
| Load | `"load"` | `p_min = p_max =` demand |

The kind values double as pandapower table names, which is how
{func}`~mango_energy_environments.network.to_pandapower` maps them.

{func}`~mango_energy_environments.network.connection_graph` turns a network into a graph of
components: components at the same bus, or at two buses joined by a line, are neighbours. Use it
to build a mango topology so that agents talk to the agents next to them.

### Converting a source

::::{tab-set}

:::{tab-item} SimBench

{func}`~mango_energy_environments.network.load_simbench` returns a pandapower net and its
absolute profiles (MW per element), averaged to hourly values:

```python
from mango_energy_environments.network import from_pandapower, load_simbench

pp_net, profiles = load_simbench("1-LV-rural1--0-sw")
network = from_pandapower(pp_net, profiles)
```
:::

:::{tab-item} pandapower

{func}`~mango_energy_environments.network.from_pandapower` takes any pandapower net and a dict
of absolute profiles per element table (`"load"`, `"sgen"`; time × element index, MW; a
`"gen"`, `"storage"` or `("load", "q_mvar")` entry is ignored, a NaN raises `ValueError`).
Elements without a profile keep their static `p_mw` × `scaling`; out-of-service elements are
skipped:

```python
network = from_pandapower(pp_net, {"load": load_mw, "sgen": sgen_mw})
```

`gen` becomes thermal, `sgen` renewable (biomass `sgen` thermal), and costs come from
`poly_cost`. Lines and transformers (unless an open switch cuts them) and closed bus–bus
switches connect buses. `sgen` profiles are clipped at 0: measured profiles can dip slightly
below zero (in SimBench by up to 2.4 kW), which would leave no feasible power.

`storage` becomes a storage unit that can charge and discharge up to `p_nom`, the largest of
`sn_mva`, `|max_p_mw|` and `|min_p_mw|`. Its energy capacity is `max_e_mwh`
(`max_hours = max_e_mwh / p_nom`), its initial energy `soc_percent` of that (0 if unset), and
its efficiencies come from `efficiency_store` and `efficiency_dispatch` columns if the net has
them, else 1. A storage profile is not used, since the agent decides the storage's power;
`min_e_mwh`, SimBench's `efficiency_percent` and self-discharge are ignored.

The external grid (`ext_grid`) becomes a thermal import unit with carrier `"ext_grid"`, so a
grid whose local units cannot cover its demand still balances. It imports up to its
`max_p_mw`. If that is unset, the peak total demand of its island (the part of the network
connected to it) is split evenly among the island's external grids without `max_p_mw`; an
external grid cut off from all loads gets 0. Export is not modelled. Its cost comes from its
`poly_cost` like any other unit's; without one, importing is free, so set one to rank the
import against local units:

```python
pp_net.ext_grid["max_p_mw"] = 0.4
pp.create_poly_cost(pp_net, 0, "ext_grid", cp1_eur_per_mw=80.0)
```

The element name is the component id; unnamed elements get `"<table>-<index>"`, for example
`"ext_grid-0"`. A name used twice raises `ValueError`.
:::

:::{tab-item} PyPSA

{func}`~mango_energy_environments.network.from_pypsa` needs the `pypsa` extra. Generators with
a time-varying `p_max_pu` become renewables, the other generators thermal. Lines,
transformers and links connect buses:

```python
import pypsa
from mango_energy_environments.network import from_pypsa, keep_buses

n = pypsa.Network("network.nc")
keep_buses(n, region_buses)  # optional: cut out a region first
network = from_pypsa(n)
```

Every snapshot becomes one time step: snapshot weightings are ignored, and so is a
time-varying `marginal_cost` (the static value is used). Multi-period snapshots are not
supported.
:::

::::

All converters keep the full time horizon, drop buses without components and bridge the lines
through them, so dropping a transit bus does not split the grid. They log what they ignore,
such as unmapped element tables.

### Cutting the horizon

A converted network covers its source's whole horizon, a year of hourly steps for SimBench.
{meth}`Network.slice(start, stop) <mango_energy_environments.network.Network.slice>` returns a
copy with the time steps at positions `start` to `stop - 1`, as in Python slicing; components
and lines stay the same. A slice without a time step raises `ValueError`. To cut by date, let
pandas find the positions:

```python
week = network.slice(0, 7 * 24)  # the first week
day = network.slice(*network.time_index.slice_locs("2016-06-20", "2016-06-20 23:00"))
```

### Preparing it

The preparation steps work on any converted
{class}`~mango_energy_environments.network.Network`, whatever its source, and change it in
place. They read `p_nom` (and, for storage, `max_hours`) from `params`, which every converter
sets; a hand-built network needs them too. Every modelling choice is a parameter:

{func}`~mango_energy_environments.network.drop_unusable_units`
: Removes generators and storage units without a usable rating, and storage units of the given
  carriers (for example hydro storage when natural inflow is not modelled).

{func}`~mango_energy_environments.network.add_quadratic_cost`
: Sets the quadratic cost coefficient c₂. On thermal units, the marginal cost rises from c₁ at
  zero output to (1 + 2k)·c₁ at rated power. Renewables, storage and free thermal units get a
  small price band instead, which gives price-responding algorithms a unique answer.
  `k = band = 0` keeps costs linear.

{func}`~mango_energy_environments.network.set_storage_defaults`
: Sets storage duration (`max_hours`) per carrier, the initial state of charge and,
  optionally, a marginal cost per carrier.

### Storing and reloading

{func}`~mango_energy_environments.network.save_network` writes a network to a compressed NetCDF
file, together with any metadata you pass (such as the preparation recipe).
{func}`~mango_energy_environments.network.load_network` reads it back. Prepare once, then load
the same file in every run.

### Running it

- **Copper plate**: pass the network directly, `CopperPlateBehavior(network)`.
- **Power systems scheduling**: {func}`~mango_energy_environments.network.to_pandapower`
  returns `(pp_net, timeseries, refs)`. Create `PowerSystemsBehavior(pp_net, timeseries)` and
  register each agent with `id=refs[component_id]`, or use
  {func}`~mango_energy_environments.contract.install_agents` (agent ids are then `"<kind>-<index>"`).
  Note that pandapower counts storage charging as positive.

### Complete example

From SimBench code to two environments. The test suite runs this example.

```{literalinclude} ../../../examples/networks.py
:language: python
:start-at: def main
:end-before: if __name__
```
