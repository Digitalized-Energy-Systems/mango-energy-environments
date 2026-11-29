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
| `gen` | keeps `p_mw * scaling`, or follows its profile | `p` within `[p_min, p_max]` |
| `sgen` | feeds in all that is available | `p` caps it, within `[0, available]`: curtailment |
| `load` | follows its profiles; without a `q_mvar` profile at a constant power factor | not controllable |
| `storage` | keeps `p_mw * scaling`, or follows its profile, within `[p_min, p_max]` and its state of charge | `p` within `[p_min, p_max]` and its state of charge |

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
measurement. A message sent during interval k is handled in k + 1, so a setpoint set on it
counts from k + 1 (see {doc}`../guide/interval-environments`). `available_mw` is a perfect
forecast: the profile from the current interval on.

`set_q` sets the reactive power of an `sgen`: a negative value absorbs reactive power and
lowers the voltage, > 0 feeds it in and raises the voltage. It is cut to ± the unit's rating
`sn_mva` (if given), regardless of its active power; the `params` observation of an `sgen`
gives that rating (`inf` if the net has none). At noon on the [sunny day](#mv-oberrhein),
the same `set_q` on all 153 PV units moves the highest voltage from 1.079 pu to 1.051 pu
(−0.05 Mvar) or 1.030 pu (−0.1 Mvar); +0.05 Mvar raises it to 1.106 pu. −0.5 Mvar, cut to
the ratings of the smaller units (0.04–0.86 MVA), pulls it down to 1.000 pu.

A setpoint must be a finite number: `regulate`, `schedule` and `set_q` reject NaN, ±inf,
`None` and strings with a `ValueError`.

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
| `time_index` | the label of each interval: the profiles' index cut to `steps` (a `RangeIndex` without profiles) |
| `power` | device name → power per interval (MW, > 0 = feed-in); `pd.DataFrame(behavior.power, index=behavior.time_index)` |
| `net`, `cost` | export to the upstream grid (MW) and cost (EUR) per interval |
| `vm_pu`, `loading_percent`, `trafo_loading_percent` | per interval a Series over buses / lines / transformers, named by its `time_index` label; `pd.DataFrame(behavior.vm_pu)` gives intervals × buses |
| `losses_mw`, `curtailed_mw` | per interval |
| `failed_intervals` | numbers k of the intervals whose power flow did not converge |
| `pp_net` | the environment's copy of the net; its `res_*` tables hold the last interval |

Read results from `behavior.pp_net`, not from the net you passed in: its `res_*` tables keep
whatever they held before the run (`pandapower.networks.mv_oberrhein()` ships with results).

The limits come from the net: each bus's `min_vm_pu` … `max_vm_pu` and each line's or
transformer's `max_loading_percent`; where the net has none, 0.95 … 1.05 pu and 100 %. In
[MV Oberrhein](#mv-oberrhein) with the generators idle, the two HV/MV transformers are the most
loaded elements (118 % and 145 % at 18:00, above 100 % in 22 (transformer, interval) pairs),
while the lines reach 97 %.

If a power flow (or the loop of the net's controllers) does not converge, its interval's grid
values are NaN, `failed_power_flows` counts it, and every KPI except `curtailed_mwh` and
`failed_power_flows` is NaN: a sum or a count that skipped the interval would look better than
the run was.
`behavior.kpis(skip_failed=True)` computes every KPI but `failed_power_flows` over the converged
intervals only and adds `converged_share` (converged / settled intervals). Those KPIs are
biased: power flows tend to fail in the hardest intervals, so sums such as `losses_mwh` and
`imported_mwh` miss them and the extremes and violation counts look better than the run was.
Compare runs with it only at the same `converged_share`.

## Scenarios

`PowerFlowBehavior(net, profiles, steps=..., dt_h=..., prices=...)` takes any pandapower net
with an in-service `ext_grid` and, optionally, profiles: the absolute `p_mw` per table
(`"load"`, `"sgen"`, `"gen"`, `"storage"`) and the loads' absolute `q_mvar` under
`("load", "q_mvar")`, each a DataFrame of time × element index. A profile replaces
`p_mw * scaling`: it is not multiplied by `scaling`. Rows without a `p_mw` profile keep
`p_mw * scaling`; loads without a `q_mvar` profile keep their power factor `q_mvar / p_mw`
(taken before scaling, so a load scaled to 0 keeps it too). `steps` and `dt_h` follow from the
profiles: their length and the step of their time index (pass `dt_h` if the index holds no
times); without profiles, one interval of one hour. `steps` counts from the profiles' first row.

The environment works on a copy of the net (`behavior.pp_net`), so the net you pass stays as it
is and can serve several runs. A net without an in-service `ext_grid`, or with a device that
has no connection to one (such as a device on an out-of-service bus), raises a `ValueError` at
once.
Controllers stored in the net (`net.controller`, such as pandapower's `DiscreteTapControl`) act
in every power flow, which runs through pandapower's `run_control`; if they do not converge,
the interval fails like a power flow that does not.

### MV Oberrhein

{func}`~mango_energy_environments.network.load_oberrhein` returns pandapower's MV Oberrhein
grid (20 kV, 179 buses, 181 lines, 147 loads, 153 PV units) over one day in hourly intervals:

```python
from mango_energy_environments import PowerFlowBehavior
from mango_energy_environments.network import load_oberrhein

behavior = PowerFlowBehavior(*load_oberrhein())  # load_scale=1.6, pv_scale=0.0
```

The loads follow a daily profile whose 18:00 peak is `load_scale` × the loads of
`pandapower.networks.mv_oberrhein()` (`p_mw * scaling`, with its scaling of 0.6). The PV units
follow a clear-sky profile whose noon peak is `pv_scale` × their rated power `sn_mva`;
`mv_oberrhein()` sets their `scaling` to 0, which the profile does not apply. With the
defaults, the 18:00 peak loads lines up to 97 % and pulls voltages down to 0.92 pu. The
scenario adds five generators (`gen-0` … `gen-4`: 0–20 MW, cost a P² + b P), idle at 0 MW
until an agent dispatches them.

`load_oberrhein(load_scale=0.5, pv_scale=2.0)` is a sunny day with little load: without
control, the voltage rises to 1.08 pu around noon.

Power from the upstream grid costs 25 EUR/MWh, and power fed back earns 25 EUR/MWh: the
`ext_grid`'s `poly_cost` applies to its power in both directions, so `cost_eur` holds the
generators' cost plus 25 EUR/MWh × the net import. On the sunny day without control, 171 MWh
imported and 168 MWh exported cost 75 EUR; with the curtailing agents of the
[example](#example), less is exported and the cost rises to 4295 EUR.

### SimBench grids

{func}`~mango_energy_environments.network.load_simbench` returns a SimBench grid with a year
of hourly profiles in the same format, including the loads' reactive power. SimBench nets bring
their own limits: voltage bands of 0.9 … 1.1 pu or 0.965 … 1.055 pu and 100 % loading. They
carry no `poly_cost`, so `cost_eur` is 0. `steps` cuts the horizon from 1 January; to start
elsewhere, slice the profiles by date:

```python
from mango_energy_environments.network import load_simbench

net, profiles = load_simbench("1-MV-rural--0-sw")
behavior = PowerFlowBehavior(net, profiles, steps=24)  # 1 January
day = {key: df.loc["2016-06-20"] for key, df in profiles.items()}
behavior = PowerFlowBehavior(net, day)  # 20 June, 24 intervals
```

The hourly values are means of SimBench's 15-minute values, which smooths the peaks: on 20 June
2016 in `1-LV-rural1--0-sw` the highest line loading is 6.47 % with hourly values and 7.63 %
with `load_simbench(code, freq="15min")`.

## Example

On the sunny day, each PV unit gets an agent that lowers its share of the available power when
the last interval's voltage at its bus was above 1.04 pu, and raises it again below. Compared
with no control, the voltage violations drop from 1245 to 184 (bus, interval) pairs and the
highest voltage from 1.079 pu to 1.056 pu, at the cost of 170 MWh curtailed.

```{literalinclude} ../../../examples/power_flow.py
:language: python
```

## API

{class}`~mango_energy_environments.PowerFlowBehavior`,
{func}`~mango_energy_environments.network.load_oberrhein` and
{func}`~mango_energy_environments.network.load_simbench` in the
[API reference](../reference/environments.md#power-flow).
