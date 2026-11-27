# Power flow

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: overview
```

## When to use it

Questions about what a dispatch does to a real distribution grid: voltages, line loadings and
losses. Every interval, the environment writes the profile values and the agents' setpoints
into a pandapower net and runs one AC power flow, so every setpoint moves voltages, line
loadings and losses. A grid with about 180 buses takes some 30 ms per interval, so a day in
hourly intervals runs in about a second.

The other pandapower environment, {doc}`scheduling`, uses the same data model but runs no power
flow, so it says nothing about voltages or line loading. The {doc}`copper-plate` has no grid
limits at all. Use this one when the limits are the point of the question.

## Binding agents

`entities()` offers one entity per in-service row of the `gen`, `sgen`, `load` and `storage`
tables. The agent id is the device name `"<table>-<index>"`, such as `gen-0` or `sgen-12`, and
`bind={"device": name}`, so {func}`~mango_energy_environments.contract.install_agents` binds one
agent per device:

```python
from mango_energy_environments import install_agents

# either: one agent on one device
world.register(agent, suggested_aid="sgen-12", device="sgen-12")
# or: one agent per PV unit
install_agents(world, lambda e: PVAgent() if e.kind == "sgen" else None)
```

`print(behavior.devices)` lists every device with its kind, and
`behavior.pp_net.sgen.at[12, "bus"]` is the bus of `sgen-12`. An agent registered without
`device` stays unbound. It reads the [public observations](#public-observations), which is
enough for an operator or aggregator.

Each interval, a device does the following:

| Table | Without a setpoint | With a setpoint `p` (`regulate` or `schedule`) |
|---|---|---|
| `gen` | keeps its `p_mw`, or follows its profile | `p` within `[p_min, p_max]` |
| `sgen` | feeds in all that is available | `p` caps it, within `[0, available]`: curtailment |
| `load` | follows its profile at a constant power factor | not controllable |
| `storage` | keeps its `p_mw` | `p` within `[p_min, p_max]` and its state of charge |

A setpoint stays in force until the agent sets a new one. pandapower holds a generator's
voltage at its `vm_pu` (a voltage-controlled bus) and picks the reactive power for it. If
`min_q_mvar` equals `max_q_mvar`, the generator feeds in exactly that reactive power instead;
the generators of [MV Oberrhein](#mv-oberrhein) run at power factor 1 this way.

## Observations and actions

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: entities
```

The grid observations `vm_pu` (voltage in per unit of nominal, 1.0 = 20 kV at a 20 kV bus)
and `loading_percent` describe the last settled interval. An agent that acts at the start of
interval k therefore sees the result of interval k − 1, as a real controller sees its last
measurement. `available_mw` is a perfect forecast: the profile from the current interval on.

`set_q` sets the reactive power of an `sgen`: a negative value absorbs reactive power and
lowers the voltage, > 0 feeds it in and raises the voltage. Nothing limits it to the inverter
rating. At noon on the [sunny day](#mv-oberrhein), the same `set_q` on all 153 PV units moves
the highest voltage from 1.079 pu to 1.050 pu (−0.05 Mvar) or 1.025 pu (−0.1 Mvar);
+0.05 Mvar raises it to 1.107 pu, and −0.5 Mvar makes the power flow fail.

## Public observations

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: public
```

`net`, `residual`, `prices`, `interval` and `dt_h` are the public observations of every
{doc}`interval environment <../guide/interval-environments>`. `prices` is `None` unless you
pass `prices=`; the import price of [MV Oberrhein](#mv-oberrhein) is a `poly_cost`, not a
forecast. Powers are in MW and prices in EUR/MWh. The upstream grid (`net.ext_grid`) is the
slack: it covers what the devices leave open, so `net` need not be zero. The `grid_*` values
let an operator agent watch the whole grid.

## KPIs

```{env-card} mango_energy_environments.PowerFlowBehavior
:part: kpis
```

Besides the KPIs, the behavior keeps a record of the run for your own plots and key figures:

| Attribute | Content |
|---|---|
| `power` | device name → power per interval (MW, > 0 = feed-in) |
| `net`, `cost` | export to the upstream grid (MW) and cost (EUR) per interval |
| `vm_pu`, `loading_percent` | per interval a Series over buses / lines; `pd.DataFrame(behavior.vm_pu)` gives intervals × buses |
| `losses_mw`, `curtailed_mw` | per interval |
| `failed_intervals` | intervals whose power flow did not converge |
| `pp_net` | the pandapower net; its `res_*` tables hold the last interval |

The loading KPIs and `grid_max_loading_percent` cover lines only, though in
[MV Oberrhein](#mv-oberrhein) with the generators idle the two HV/MV transformers are the most
loaded elements (118 % and 145 % at 18:00). `pp_net.res_trafo` holds only the last interval; to
track it, step the world one interval at a time and read
`behavior.pp_net.res_trafo.loading_percent` in between.

## Scenarios

`PowerFlowBehavior(net, profiles, steps=..., dt_h=..., prices=...)` takes any pandapower net
with an `ext_grid` and, optionally, profiles: the absolute `p_mw` per table (`"load"`,
`"sgen"`, `"gen"`, `"storage"`) as a DataFrame of time × element index. Rows without a profile
keep `p_mw * scaling`. `steps` and `dt_h` follow from the profiles; give them when you have
none. The environment changes the net in place, so build a fresh net for every run.

### MV Oberrhein

{func}`~mango_energy_environments.network.load_oberrhein` returns pandapower's MV Oberrhein
grid (20 kV, 179 buses, 181 lines, 147 loads, 153 PV units) over one day in hourly intervals:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_oberrhein

behavior = PowerFlowBehavior(*load_oberrhein())  # load_scale=1.6, pv_scale=0.0
```

The loads follow a daily profile whose 18:00 peak is `load_scale` × the loads of
`pandapower.networks.mv_oberrhein()`. The PV units follow a clear-sky profile whose noon peak
is `pv_scale` × their rated power. With the defaults, the 18:00 peak loads lines up to 97 %
and pulls voltages down to 0.92 pu. The scenario adds five generators (`gen-0` … `gen-4`:
0–20 MW, cost a P² + b P), idle at 0 MW until an agent dispatches them. Power from the
upstream grid costs 25 EUR/MWh.

`load_oberrhein(load_scale=0.5, pv_scale=2.0)` is a sunny day with little load: without
control, the voltage rises to 1.08 pu around noon.

### SimBench grids

{func}`~mango_energy_environments.network.load_simbench` returns a SimBench grid with a year
of hourly profiles in the same format. `steps` cuts the horizon:

```python
from mango_energy_environments.network import load_simbench

net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(net, profiles, steps=24)  # its first day
```

## Example

On the sunny day, each PV unit gets an agent that lowers its share of the available power when
the last interval's voltage at its bus was above 1.04 pu, and raises it again below. Compared
with no control, the voltage violations drop from 1245 to 184 (bus, interval) pairs and the
highest voltage from 1.079 pu to 1.056 pu, at the cost of 170 MWh curtailed.

```{literalinclude} ../../../examples/power_flow.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerFlowBehavior` and
{func}`~mango_energy_environments.network.load_oberrhein` in the
[API reference](../reference/environments.md#power-flow).
