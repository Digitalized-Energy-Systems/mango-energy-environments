# Networks

Each environment runs the network model of its backend. The physical environments take a
pandapower or monee network as it is. Only the copper plate runs this package's
backend-neutral {class}`~mango_energy_environments.network.Network`: components with power
bounds per time step, and which buses are connected.

| Environment | Runs | Where it comes from |
|---|---|---|
| [Power flow](../environments/power-flow.md), [scheduling](../environments/scheduling.md) | a pandapower net | pandapower, {func}`~mango_energy_environments.network.load_simbench`, {func}`~mango_energy_environments.network.load_oberrhein` |
| [Multi-energy](../environments/multi-energy.md), [restoration](../environments/restoration.md) | a monee network | monee, {func}`~mango_energy_environments.fetch_example_net`, {func}`~mango_energy_environments.fetch_cigre_net`, {func}`~mango_energy_environments.create_coupled_net` |
| [EV fleet](../environments/ev-mobility.md), [feeder](../environments/feeder.md) | sites, EVs and device models | the environment's own classes and scenario functions |
| [Copper plate](../environments/copper-plate.md) | a `Network` | converted from pandapower or PyPSA, then prepared |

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

The power-flow and scheduling environments take a pandapower net. Build one with pandapower,
or load a grid with profiles: {func}`~mango_energy_environments.network.load_simbench` (a
SimBench grid, a year of hourly profiles) or {func}`~mango_energy_environments.network.load_oberrhein`
(pandapower's MV Oberrhein grid over one day, with dispatchable generators and an import price).
Both return `(pp_net, profiles)`: `profiles` maps an element table (`"load"`, `"sgen"`, ...)
to a DataFrame of absolute power in MW, time × element. The power flow takes them as they are:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_simbench

pp_net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(pp_net, profiles, steps=24)  # the first day
```

The scheduling environment takes one time series per element instead;
{func}`~mango_energy_environments.timeseries_from_profiles` builds them from these profiles.

## monee networks

The multi-energy and restoration environments take a monee network: one you build with monee
(for example with `monee.express`), or one of the ready-made networks in the table above.

## The copper plate's Network

The copper plate solves no physics, so its network needs no impedances or solver data. Convert
a source into a `Network`, cut its horizon, prepare it, and save it to reuse in every run.

### The network model

A {class}`~mango_energy_environments.network.Network` has three fields:

- `time_index`: a {class}`pandas.DatetimeIndex`, evenly spaced, usually hourly.
- `components`: a dict from component id to
  {class}`~mango_energy_environments.network.Component`.
- `lines`: bus pairs joined by a line, transformer, link or closed switch. They carry no
  impedances: they say which buses are connected, not how power flows between them.

Each component has:

| Field | Meaning |
|---|---|
| `kind` | {data}`~mango_energy_environments.network.THERMAL` (`"gen"`), {data}`~mango_energy_environments.network.RENEWABLE` (`"sgen"`), {data}`~mango_energy_environments.network.STORAGE` (`"storage"`) or {data}`~mango_energy_environments.network.LOAD` (`"load"`) |
| `bus` | Bus id (a string) |
| `p_min`, `p_max` | Power bounds in MW, one value per time step. Positive is injection, so storage charges below 0; a load has `p_min = p_max =` its demand. |
| `cost` | `(c1, c2)` for a cost of c₁·p + c₂·p², c₁ in EUR/MWh, c₂ in EUR/MW²h |
| `params` | Everything else: `carrier`, rated power `p_nom`, storage `max_hours`, efficiencies, ... |

{func}`~mango_energy_environments.network.connection_graph` turns a network into a graph of
components: components at the same bus, or at two buses joined by a line, are neighbours. Use it
to build a mango topology in which agents talk to the agents next to them.

### Converting a source

::::{tab-set}

:::{tab-item} pandapower and SimBench

{func}`~mango_energy_environments.network.from_pandapower` takes a net and absolute profiles in
MW, as `load_simbench` and `load_oberrhein` return them. The first profile's index becomes the
time index; elements without a profile keep their static power.

```python
import pandapower as pp
from mango_energy_environments.network import from_pandapower, load_simbench

pp_net, profiles = load_simbench("1-LV-rural1--0-sw")
pp.create_poly_cost(pp_net, 0, "ext_grid", cp1_eur_per_mw=80.0)  # price the import
network = from_pandapower(pp_net, profiles)
```

| pandapower | Becomes |
|---|---|
| `gen` | thermal, 0 … `max_p_mw` |
| `sgen` | renewable, 0 … its profile (biomass: thermal) |
| `load` | load with its profile as demand |
| `storage` | storage, charging and discharging up to its rating |
| `ext_grid` | thermal import unit with carrier `"ext_grid"` |
| lines, transformers, closed bus–bus switches | lines |

Costs come from `poly_cost`; without one, a unit is free. The external grid imports up to its
`max_p_mw` or, if that is unset, its share of its island's peak demand. Price it, as above, to
rank the import against local units. Component ids are the element names, or
`"<table>-<index>"` for unnamed elements.
:::

:::{tab-item} PyPSA

{func}`~mango_energy_environments.network.from_pypsa` needs the `pypsa` extra. Generators with
a time-varying `p_max_pu` become renewables, the others thermal. Every snapshot becomes one
time step. {func}`~mango_energy_environments.network.keep_buses` cuts out a region first:

```python
import pypsa
from mango_energy_environments.network import from_pypsa, keep_buses

n = pypsa.Network("network.nc")
keep_buses(n, region_buses)  # optional
network = from_pypsa(n)
```
:::

::::

All converters keep the full time horizon and drop buses without components. Lines through a
dropped bus are bridged, so the grid does not split. The converters log a warning for anything
they ignore.

### Cutting the horizon

{meth}`Network.slice(start, stop) <mango_energy_environments.network.Network.slice>` returns a
copy with the time steps at positions `start` to `stop - 1`, as in Python slicing. To cut by
date, let pandas find the positions:

```python
week = network.slice(0, 7 * 24)  # the first week
day = network.slice(*network.time_index.slice_locs("2016-06-20", "2016-06-20 23:00"))
```

### Preparing and saving

The preparation steps work on any `Network`, change it in place and take every modelling
choice as a parameter. They read `p_nom` and storage `max_hours` from `params`, which the
converters set.

- {func}`~mango_energy_environments.network.drop_unusable_units` removes generators and storage
  units without a usable rating, and storage units of the given carriers.
- {func}`~mango_energy_environments.network.add_quadratic_cost` makes a thermal unit's marginal
  cost rise from c₁ at zero output to (1 + 2k)·c₁ at `p_nom`. Renewables, storage and free
  thermal units get a small price band, so price-responding algorithms find a unique answer.
- {func}`~mango_energy_environments.network.set_storage_defaults` sets `max_hours` per carrier
  and, optionally, the initial state of charge and a marginal cost per carrier.

{func}`~mango_energy_environments.network.save_network` writes a network and any metadata you
pass (such as the preparation recipe) to a NetCDF file;
{func}`~mango_energy_environments.network.load_network` reads it back. Prepare once, then load
the file in every run.

### Running it

- **Copper plate**: `CopperPlateBehavior(network)`. The agent ids are the component ids, the
  nodes of {func}`~mango_energy_environments.network.connection_graph`.
- **Power systems scheduling**: {func}`~mango_energy_environments.network.to_pandapower`
  returns `(pp_net, timeseries, refs)`. Create `PowerSystemsBehavior(pp_net, timeseries)` and
  register each agent with `world.register(agent, id=refs[component_id])`, or use
  {func}`~mango_energy_environments.contract.install_agents` (agent ids are then
  `"<kind>-<index>"`). Map the nodes of `connection_graph` through `refs` to build a topology.
  pandapower counts storage charging as positive.

### Complete example

From a SimBench grid code to two environments:

```{literalinclude} ../../../examples/networks.py
:language: python
:start-at: import tempfile
:end-before: if __name__
```
