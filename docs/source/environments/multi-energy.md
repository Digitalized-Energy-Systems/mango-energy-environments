# Multi-energy intervals

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: overview
```

## When to use it

Coupled power, gas and heat networks in which lines fail and agents restore supply: they
switch lines and pipes, shed load and dispatch the couplers (heat pump, CHP, power-to-gas,
gas-to-power). monee solves the multi-energy flow once per interval, so voltages, pressures,
temperatures and what a failure cuts off are physical results.

It runs on monee's default solver (Ipopt), so no licence is needed. A dozen intervals of the
scenario below take about a second.

The {doc}`restoration environment <restoration>` works on the same monee networks, failures and
events, but is event-driven: it solves after actions on mango's seconds clock and maps seconds
to physical hours. It also needs Gurobi. Use it when the timing of single messages and actions
matters more than an interval grid.

## Binding agents

Every unit, coupler and switchable branch of the monee network is a device. Its name is the
agent id and the binding:

```python
world.register(agent, suggested_aid="tie_line", device="tie_line")
agent.port.observe("on_off")  # 0: normally open
agent.port.act("switch", 1)  # close it
```

`entities()` lists every device with `bind={"device": name}`, so
{func}`~mango_energy_environments.contract.install_agents` binds one agent per device, and
`print(behavior.devices)` lists every device with its kind. Names are the monee component names
(`load_5`, `heat_pump`). Components without a unique name get `<ModelClass>-<id>`, such as
`PowerLoad-2`, `CHP-0` or, for a branch from node 4 to node 11, `PowerToGas-4-11`.

An agent registered without `device` is unbound: a coordinator, for example. It reads the
public observations, but `port.observe("power")` and `port.act` raise `KeyError`.

Every installed agent observes and acts through its port, `self.port`. To act once per
interval, an agent compares the public observation `interval` in its `on_step` with the
interval it last acted in; what it sets then is settled at the end of that interval.

## Observations and actions

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: entities
```

`regulate` is a fraction of the rating, not MW: monee scales every unit by its `regulation`.
For a load it is the share of its demand it may draw, so `regulate(0.5)` sheds half of it. A
CHP at `regulate(1.0)` burns its full gas setpoint and delivers its full electric and heat
output. `schedule` takes one such fraction per interval. Out-of-range values raise
`ValueError`, also inside a schedule.

`switch` takes 1 (close) or 0 (open) and nothing else, so a delayed or repeated message cannot
flip the state by accident. Switching cannot repair a failed branch: its `is_failed`
observation stays `True`.

`params` and `state` are the monee model values of the component (inputs, and the solved values
of the last interval) with the unit in the name suffix; the monee component reference explains
each. Of the vocabulary the interval environments share, `power`, `params`, `state`,
`regulate`, `schedule` and the public `net`, `interval` and `dt_h` are here; `residual` and
`prices` are not. Reactive power and pressure setpoints of the restoration environment are not
either.

Until an agent acts, every unit runs at the `regulation` the network sets (1.0; the CHP 0.5)
and every branch keeps its `on_off` (`tie_line` open). This is the baseline.

## Public observations

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: public
```

`net` is the electric exchange with the external power grid. There are no price or residual
forecasts (`prices`, `residual`): the environment has no prices, and demand follows the network
or your profiles. `failed` lets any agent see what has failed, and `unserved` and
`heat_deficit_mw` tell restoration agents how much is still missing.

## Events

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: events
```

A failure that happens in interval `k` is applied before the solve of `k`, so its consequences
show in the record of `k`. The event reaches every agent (in
{meth}`Agent.on_global_event <mango.Agent.on_global_event>` or a role's) right after that solve.
Whatever an agent does then counts from interval `k + 1`. The event carries the monee id
(`branch_id`, `node_id`); the names are in the public observation `failed`.

## KPIs

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: kpis
```

The KPIs integrate the record over all settled intervals. For your own key figures, the record
has one entry per interval: `behavior.unserved[carrier]` (MW), `behavior.heat_deficit` (MW),
`behavior.demand` (MW, all carriers), `behavior.power[name]` (MW) and `behavior.net` (MW).
`behavior.cost` is always 0 here: the environment has no prices. The unserved electric energy
in the first hour after a failure in interval `k0`, for example:

```python
per_hour = round(1 / behavior.dt_h)
unserved_mwh = sum(behavior.unserved["power"][k0 : k0 + per_hour]) * behavior.dt_h
```

The run has to cover that hour: with `dt_h=1/60`, the default 8 steps last 8 minutes, so use
`coupled_scenario(fail_at=2, dt_h=1/60, steps=62)`.

Demand counts as unserved when it is cut off (its part of the network has no external grid) or
shed by `regulate`. A heat network's reference, the water external grid, covers any heat that
the couplers and heat sources do not deliver. This is why unserved heat stays at zero when a
heat pump fails; `heat_deficit_mw` shows how much the reference had to cover instead.

If a solve fails, the interval repeats the last solved state in the observations and the record,
and `failed_solves` counts it. The next solve integrates the missed time as well.

## Scenarios

{func}`~mango_energy_environments.coupled_scenario` builds the scenario in one call:

```python
from mango_energy_environments import coupled_scenario

behavior = coupled_scenario(fail_at=2, dt_h=0.25, steps=8)  # fail_at=None: no failure
```

The network comes from {func}`~mango_energy_environments.create_coupled_net`:

Power (20 kV)
: A feeder `bus_0` … `bus_5` with the external grid `power_grid` at `bus_0`, and a branch
  `bus_1`-`bus_6`-`bus_7`. Loads `load_2`, `load_3`, `load_4` (0.3 MW each), `load_5` (0.4 MW)
  and `load_7` (0.2 MW). `line_4_5` fails; the normally open `tie_line` from `bus_7` to `bus_5`
  can reconnect `bus_5`.

Gas
: Junctions `gas_0` … `gas_3` with `gas_grid` at `gas_0` and `gas_load_1`, `gas_load_2`
  (0.01 kg/s each, about 0.42 MW).

Heat
: A district heating network with supply `supply_0` … `supply_2` and return `return_0` …
  `return_2`, consumers `heat_load_0` (0.2 MW), `heat_load_1` and `heat_load_2` (0.15 MW each),
  and `heat_grid` at `return_0`, the backup that covers any heat deficit.

Couplers
: `heat_pump` at `bus_5` (0.3 MW heat from 0.1 MW electric, COP 3) and `chp` at `bus_3` and
  `gas_3` (1 MW gas at full output, giving 0.35 MW electric and 0.45 MW heat). The CHP starts at
  half output, so heat pump and CHP together cover the 0.5 MW heat demand.

When `line_4_5` fails, 0.4 MW of electric load is cut off and the heat pump stops. With the
CHP's 0.225 MW at half output, the heat deficit is 0.275 MW and the supply temperature at
`heat_load_0` falls from 360 K to about 344 K. Closing the tie line ends the deficit; the CHP at
full output (0.45 MW) cuts it to 0.05 MW.

Other monee networks run the same way, for example the benchmark networks
{func}`~mango_energy_environments.fetch_example_net` (with power-to-gas and gas-to-power units)
and {func}`~mango_energy_environments.fetch_cigre_net`. In `fetch_example_net` and the CIGRE
network the heat reference supplies heat in normal operation (0.31 MW in the example net), so
compare `heat_deficit_mw` with a run without failures. Storage units and other monee components
without a kind above are not devices; they keep their monee setpoints.

```python
behavior = MultiEnergyBehavior(fetch_example_net(), dt_h=0.25, steps=12)
```

Demand profiles are a monee `TimeseriesData` with one value per interval, passed as `profiles`
and applied with `ts_index=k` in interval `k`. Drive demand attributes (`p_mw`,
`mass_flow_kgs`, `q_mw_set`), not `regulation`, which belongs to the agents. For thermal
inertia, add monee's `LumpedThermalCapacitance` to the network before you create the behavior:
the supply temperature then falls over several intervals instead of at once
(`first_step_steady_state=True` starts from the steady state).

```python
from monee import LumpedThermalCapacitance
from monee.simulation import TimeseriesData

from mango_energy_environments import MultiEnergyBehavior, create_coupled_net

net = create_coupled_net()
net.add_extension(LumpedThermalCapacitance(first_step_steady_state=True))
ts = TimeseriesData()
ts.add_child_series_by_name("load_7", "p_mw", [0.2, 0.25, 0.3, 0.25])
behavior = MultiEnergyBehavior(net, dt_h=0.25, steps=4, profiles=ts)
```

## Failures

A {class}`~mango_energy_environments.Failure` takes branches or nodes out of service. It happens
in the interval that contains `delay_s`, counted from the start of the run. Branches and nodes
are given by name or by monee id:

```python
from mango_energy_environments import Failure, MultiEnergyBehavior, create_coupled_net

failures = [
    Failure(delay_s=2 * 900, branch_ids=["line_4_5"]),  # interval 2 at dt_h = 0.25
    Failure(delay_s=5 * 900, branch_ids=["gas_pipe_2_3"]),
]
behavior = MultiEnergyBehavior(
    create_coupled_net(), dt_h=0.25, steps=12, failures=failures
)
```

A failed component stays out for the rest of the run. Everything that loses its connection to an
external grid is cut off: loads there are unserved, and a coupler with a port there stops. In
the scenario, the failed `line_4_5` cuts off `bus_5`, which disconnects `load_5` and the heat
pump; the failed `gas_pipe_2_3` cuts off `gas_3` and with it the CHP.

:::{note}
A coupler stops when a *branch* failure cuts off its port. A *node* failure at the port itself
(e.g. `node_ids=["bus_5"]`) does not stop it: monee drops the coupler's internal node equation
instead of excluding the coupler, so the heat pump keeps running. Fail the branches into the node
to model its loss.
:::

`Failure.custom` changes the network with your own function, which receives the monee network
(`behavior.monee_net`), and emits a `CustomFailureEvent`. Draw random failures with your own
seeded {class}`random.Random` before the run, so that runs can be repeated.

## Example

Two runs of the scenario: without agents, and with an agent on `tie_line` that closes it when a
`BranchFailureEvent` arrives. The line fails in interval 2; with the agent, the load is back in
interval 3, and 0.10 MWh of electric demand go unserved instead of 0.60 MWh. The example
silences monee's warnings (`warnings.filterwarnings("ignore", module="monee")`), which report
on every solve the part of the network the failure cut off.

```{literalinclude} ../../../examples/multi_energy.py
:language: python
```

## API

{class}`~mango_energy_environments.MultiEnergyBehavior`,
{func}`~mango_energy_environments.coupled_scenario` and
{func}`~mango_energy_environments.create_coupled_net` are in the
[API reference](../reference/environments.md#multi-energy).
