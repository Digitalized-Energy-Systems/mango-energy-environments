# Power flow

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: overview
```

## When to use it

Use it when the question is what a dispatch does to a real distribution grid: voltages, line
and transformer loadings, losses. {doc}`scheduling` uses the same pandapower data model but runs
no power flow; the {doc}`copper plate environment <copper-plate>` has no grid limits at all.

## How it works

The environment works on a copy of the pandapower net, `behavior.pp_net`. Time advances in
intervals of `dt_h` hours (see {doc}`../guide/interval-environments`). For each interval k:

1. Agents observe the result of interval k − 1 and set setpoints. A setpoint stays in force
   until the agent replaces it.
2. When mango's clock reaches the end of k, the environment writes each device's power for k
   into `pp_net`: its profile value, or the agent's setpoint (table below).
3. It runs one AC power flow through pandapower's `run_control`, so controllers stored in the
   net (`net.controller`, such as a `DiscreteTapControl`) act as well.
4. It records voltages, loadings, losses and cost, and moves on to k + 1.

The upstream grid (`net.ext_grid`) is the slack: it covers whatever the devices leave open.
Each device does the following:

| Table | Without a setpoint | With a setpoint `p` (`regulate` or `schedule`) |
|---|---|---|
| `gen` | keeps `p_mw * scaling`, or follows its profile, within `[p_min, p_max]` | `p` within `[p_min, p_max]` |
| `sgen` | feeds in all that is available | `p` caps it, within `[0, available]`: curtailment |
| `load` | follows its profiles; without a `q_mvar` profile at a constant power factor | not controllable |
| `storage` | keeps `p_mw * scaling`, or follows its profile, within `[p_min, p_max]` and its state of charge | `p` within `[p_min, p_max]` and its state of charge |

pandapower holds a generator's voltage at its `vm_pu` and picks its reactive power; if
`min_q_mvar` equals `max_q_mvar`, the generator feeds in exactly that reactive power instead.

### Input data

`PowerFlowBehavior(net, profiles, steps=..., dt_h=..., prices=...)` takes any pandapower net
with an in-service `ext_grid` and optional profiles: DataFrames (time × element index) of
absolute `p_mw` per table (`"load"`, `"sgen"`, `"gen"`, `"storage"`) and of the loads' `q_mvar`
under `("load", "q_mvar")`. A profile replaces `p_mw * scaling`; rows without one keep it.
`steps` and `dt_h` default to the length and time step of the profiles.

The net you pass stays untouched and can serve several runs; a `PowerFlowBehavior` runs once.
Read results from `behavior.pp_net`, not from your net: its `res_*` tables keep whatever they
held before.

## Binding agents

`entities()` offers one entity per in-service row of the `gen`, `sgen`, `load` and `storage`
tables. The agent id is the device name `"<table>-<index>"`, such as `gen-0` or `sgen-12`, and
`bind={"device": name}`:

```python
from mango_energy_environments import install_agents

# either: one agent on one device
world.register(agent, suggested_aid="sgen-12", device="sgen-12")
# or: one agent per PV unit
install_agents(world, lambda e: PVAgent() if e.kind == "sgen" else None)
```

`behavior.devices` lists every device with its kind. An agent registered without `device` is
unbound and reads only the [public observations](#public-observations), which is enough for an
operator or aggregator.

## Observations and actions

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: entities
```

`power`, `vm_pu` and `loading_percent` describe the last settled interval: at the start of
interval k, an agent sees the result of k − 1. A setpoint set during k counts for k; one set in
reaction to a message sent from `on_step` during k counts from k + 1, unless the message is
delayed (see {doc}`../guide/interval-environments`). `available_mw` is a perfect forecast.
`set_q` < 0 absorbs reactive power and lowers the voltage; `set_q` > 0 raises it.

## Public observations

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: public
```

Because the `ext_grid` balances the grid, `net` need not be zero. The `grid_*` values let an
operator agent watch the whole grid; `prices` is `None` unless you pass `prices=`.

## Events

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: kpis
```

For your own plots, the behavior records per interval `power` (per device), `net`, `cost`,
`losses_mw`, `curtailed_mw`, and `vm_pu`, `loading_percent` and `trafo_loading_percent`
(`pd.DataFrame(behavior.vm_pu)` gives intervals × buses), labelled by `time_index`.

If a power flow does not converge, its interval's grid values are NaN, and so is every KPI
except `curtailed_mwh` and `failed_power_flows`. `behavior.kpis(skip_failed=True)` computes the
KPIs over the converged intervals and adds `converged_share`; power flows tend to fail in the
hardest intervals, so compare such runs only at the same `converged_share`.

## Scenarios

Any pandapower net works; two loaders provide ready-made grids with profiles.

### MV Oberrhein

{func}`~mango_energy_environments.network.load_oberrhein` returns pandapower's MV Oberrhein
grid, a 20 kV grid with about 180 buses and 150 PV units, over one day in hourly intervals:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_oberrhein

behavior = PowerFlowBehavior(*load_oberrhein())  # load_scale=1.6, pv_scale=0.0
```

```{figure} figures/power-flow-oberrhein.svg
:alt: Topology of the MV Oberrhein grid with the five added generators.

The grid of `load_oberrhein()`: two 110/20 kV transformers connect the upstream grid; `gen-0` … `gen-4` are the five generators the scenario adds.
```

The loads follow a daily profile that peaks at 18:00, scaled by `load_scale`; the PV units
follow a clear-sky profile that peaks at noon at `pv_scale` × their rated power. The defaults
give an evening peak without PV that pulls voltages low and overloads the transformers.
`load_oberrhein(load_scale=0.5, pv_scale=2.0)` is a sunny day with little load: without control,
the voltage rises above the band around noon.

The scenario adds five generators (`gen-0` … `gen-4`, cost a P² + b P) at power factor 1, idle
until an agent dispatches them. Power from the upstream grid costs 25 EUR/MWh through the
`ext_grid`'s `poly_cost`, which applies in both directions: export earns the same price.

### SimBench grids

{func}`~mango_energy_environments.network.load_simbench` returns a SimBench grid with a year of
hourly profiles, including the loads' reactive power. SimBench nets bring their own voltage and
loading limits but no `poly_cost`, so `cost_eur` is 0. `steps` cuts the horizon from 1 January;
to start elsewhere, slice the profiles by date:

```python
from mango_energy_environments.network import load_simbench

net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(net, profiles, steps=24)  # 1 January
day = {key: df.loc["2016-06-20"] for key, df in profiles.items()}
behavior = PowerFlowBehavior(net, day)  # 20 June, 24 intervals
```

The hourly values are means of SimBench's 15-minute values, which smooths the peaks;
`load_simbench(code, freq="15min")` keeps them.

## Example

On the sunny day, each PV unit gets an agent that lowers its share of the available power while
the last interval's voltage at its bus was above 1.04 pu, and raises it again below. Compared
with no control, voltage violations and the highest voltage drop, at the cost of curtailed PV
energy.

```{literalinclude} ../../../examples/power_flow.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerFlowBehavior`,
{func}`~mango_energy_environments.network.load_oberrhein` and
{func}`~mango_energy_environments.network.load_simbench` in the
[API reference](../reference/environments.md#power-flow).
