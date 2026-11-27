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
a DataFrame of absolute `p_mw`, time × element index. That is the input of the power flow:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_simbench

pp_net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(pp_net, profiles, steps=24)  # the first day
```

The scheduling environment takes its time series per element instead
(`PowerSystemsBehavior(pp_net, {ComponentRef("load", 0): series, ...})`).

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
  per step.

`components`
: A dict from component id to {class}`~mango_energy_environments.network.Component`.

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
| Thermal generator | `"gen"` | 0 … rated power (no unit commitment) |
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
of absolute profiles per element table (`"load"`, `"sgen"`; time × element index, MW).
Elements without a profile keep their static `p_mw`:

```python
network = from_pandapower(pp_net, {"load": load_mw, "sgen": sgen_mw})
```

`gen` becomes thermal, `sgen` renewable (biomass `sgen` thermal), and costs come from
`poly_cost`. Lines, transformers and closed bus–bus switches connect buses.
:::

:::{tab-item} PyPSA

{func}`~mango_energy_environments.network.from_pypsa` needs the `pypsa` extra. Generators with
an hourly `p_max_pu` profile become renewables, the other generators thermal. Lines and links
both connect buses:

```python
import pypsa
from mango_energy_environments.network import from_pypsa, keep_buses

n = pypsa.Network("network.nc")
keep_buses(n, region_buses)  # optional: cut out a region first
network = from_pypsa(n)
```
:::

::::

All converters keep the full time horizon, drop buses without components and bridge the lines
through them, so dropping a transit bus does not split the grid. They log what they ignore,
such as external grids.

### Preparing it

The preparation steps work on any {class}`~mango_energy_environments.network.Network`,
whatever its source, and change it in place. Every modelling choice is a parameter:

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
