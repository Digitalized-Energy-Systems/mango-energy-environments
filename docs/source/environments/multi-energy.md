# Multi-energy

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: overview
```

## When to use it

Use it for coupled power, gas and heat networks in which lines and pipes fail and agents
restore supply: they switch branches, shed load and dispatch the couplers (heat pump, CHP,
power-to-gas, gas-to-power). monee solves the multi-energy flow once per interval, so voltages,
pressures, temperatures and what a failure cuts off are physical results. The default solver
(Ipopt) needs no licence.

The {doc}`restoration environment <restoration>` uses the same monee networks and failures but
is event-driven: it solves after actions on mango's seconds clock. Use it when the timing of
single messages and actions matters more than an interval grid.

## How it works

The environment wraps a monee network. Every unit, coupler and switchable branch is a device of
one of five kinds: load, generator, grid (external grid), coupler, branch. At the end of
interval `k`:

1. The failures due in `k` take their branches and nodes out of service.
2. The setpoints and switch states in force are written to the network.
3. monee solves one step of `dt_h` hours.
4. The environment records power, unserved demand and node states, then emits the failure events.

Agents set units by fraction of their rating, not in MW: `regulate` writes monee's
`regulation`. For a load it is the share of its demand it may draw, so `regulate(0.5)` sheds
half. Branches are switched open or closed. Until an agent acts, every unit runs at the
`regulation` the network sets and every branch keeps its switch state.

Demand is unserved when it is cut off (its part of the network has no external grid) or shed.
A coupler with a port in a cut-off part stops on all its carriers and runs again once switching
reconnects it. Heat that couplers and heat sources fail to deliver is not unserved heat: the
heat network's reference (the water external grid) covers it, and `heat_deficit_mw` shows how
much it had to cover.

### Failures

A {class}`~mango_energy_environments.Failure` takes branches or nodes out of service, given by
name or monee id. It happens in the interval that contains `delay_s`, counted from the start of
the run:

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

A failed component stays out for the rest of the run; switching cannot repair it. A failed node
takes everything connected to it with it: its units, its branches and the couplers with a port
at it. `Failure.custom` changes the network with your own function and emits a
`CustomFailureEvent`. Draw random failures with your own seeded {class}`random.Random` before
the run, so runs can be repeated.

The environment changes the network in place (failures, switch states, `regulation`) and has no
reset. Build a new network for every run, as
{func}`~mango_energy_environments.coupled_scenario` does.

### Demand profiles and dynamics

Demand profiles are a monee `TimeseriesData` with one value per interval, passed as `profiles`
and applied in interval `k` with `ts_index=k`. Drive demand attributes (`p_mw`,
`mass_flow_kgs`, `q_mw_set`), not `regulation`, which belongs to the agents.

Each interval is a quasi-static energy flow: nothing carries over, and `dt_h` does not change
the solved state. For dynamics, add monee's temporal extensions before you create the
environment: `LumpedThermalCapacitance` (thermal inertia, so temperatures change over several
intervals) and `GasLinepack` (gas stored in the pipes). Their state then carries over from
interval to interval.

```python
from monee import GasLinepack, LumpedThermalCapacitance
from monee.simulation import TimeseriesData

from mango_energy_environments import MultiEnergyBehavior, create_coupled_net

net = create_coupled_net()
net.add_extension(LumpedThermalCapacitance(first_step_steady_state=True))
net.add_extension(GasLinepack())
ts = TimeseriesData()
ts.add_child_series_by_name("load_7", "p_mw", [0.2, 0.25, 0.3, 0.25])
behavior = MultiEnergyBehavior(net, dt_h=0.25, steps=4, profiles=ts)
```

## Binding agents

A device's name is both the agent id and the binding:

```python
world.register(agent, suggested_aid="tie_line", device="tie_line")
agent.port.observe("on_off")  # 0: normally open
agent.port.act("switch", 1)  # close it
```

Names are the monee component names (`load_5`, `heat_pump`); a component without a unique name
gets `<ModelClass>-<id>`, a branch `<ModelClass>-<from>-<to>`. `behavior.devices` lists every
device with its kind, and `entities()` binds them with `bind={"device": name}`, so
{func}`~mango_energy_environments.contract.install_agents` creates one agent per device.

An agent registered without `device` (a coordinator, say) reads the public observations;
device observations and actions raise `KeyError`. An agent whose id is a device name is bound
to that device. Experiment scripts can skip agents: `behavior.observe` and `behavior.act` take
a device name in place of an agent id.

```python
behavior.observe("load_5", "params")["node"]  # 'bus_5'
behavior.act("chp", "regulate", 1.0)
```

## Observations and actions

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: entities
```

Observations show the last settled interval. An action takes effect at the end of the current
interval, with no extra solve. A message sent from `on_step` during interval `k` is handled in
`k + 1` (see
{doc}`../guide/interval-environments`), so what its receiver sets in reply counts for `k + 1`.

`switch` takes only 1 or 0, so a delayed or repeated message cannot flip the state by accident.
Out-of-range values raise `ValueError`, also inside a `schedule`. `params` names the nodes a
device connects to, so the experiment can tell agents who their neighbours are.

## Public observations

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: public
```

`failed`, `unserved` and `heat_deficit_mw` tell every agent what has failed and how much is
still missing. There are no prices or residual forecasts.

## Events

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: events
```

A failure in interval `k` is applied before the solve of `k`; its event reaches every agent once
interval `k` is recorded, so a handler observes `k` (and `interval` reads `k + 1`), and what it
does counts from `k + 1`. The event
carries the monee id; the names are in the public observation `failed`.

## KPIs

```{env-card} mango_energy_environments.MultiEnergyBehavior
:part: kpis
```

The KPIs integrate the record over the settled intervals. The record has one entry per
interval: `behavior.unserved[carrier]`, `heat_deficit`, `demand`, `power[name]` and `net` (all
MW), `node_state[quantity][node]` (`vm_pu`, `t_k`, `pressure_pu`; NaN where cut off) and
`warnings` (monee's `ResultWarning` objects of the solve). `behavior.cost` is always 0.

If a solve fails (for example when failures leave heat consumers without a pipe path to a heat
source), its interval is NaN in the record, the energy KPIs are NaN and `failed_solves` counts
it; the next solve integrates the missed time. `kpis(skip_failed=True)` computes the energy KPIs
over the solved intervals and adds `solved_share`. Solves tend to fail right after a failure,
when the most demand is cut off, so compare such runs only at the same `solved_share`.
`flagged_solves` counts solved intervals in which monee's validation found something the first
interval did not have, such as a water temperature out of range; check those before you trust
their numbers.

## Scenarios

{func}`~mango_energy_environments.coupled_scenario` builds the scenario in one call:

```python
from mango_energy_environments import coupled_scenario

behavior = coupled_scenario(fail_at=2, dt_h=0.25, steps=8)  # fail_at=None: no failure
```

The network of {func}`~mango_energy_environments.create_coupled_net` couples a 20 kV feeder, a
small gas network and a district heating ring through a heat pump and a CHP, which starts at
half output. When `line_4_5` fails in interval `fail_at`, `bus_5` is cut off with `load_5` and
the heat pump, and the heat reference covers the missing heat. Closing the normally open
`tie_line` reconnects both; raising the CHP reduces the heat deficit.

```{figure} figures/multi-energy-coupled-net.svg
:alt: The coupled power, gas and heat network with the CHP and the heat pump.

The network of `create_coupled_net()`. `line_4_5` fails; the normally open `tie_line` can reconnect `bus_5`. The CHP and the heat pump take water in at `return_0` and feed it out at `supply_0`.
```

### Other monee networks

Any monee network runs the same way, for example the benchmark networks
{func}`~mango_energy_environments.fetch_example_net` (with power-to-gas and gas-to-power) and
{func}`~mango_energy_environments.fetch_cigre_net`:

```python
behavior = MultiEnergyBehavior(fetch_example_net(), dt_h=0.25, steps=12)
```

In their open heat networks the heat reference is the regular heat supply, so `heat_deficit_mw`
is non-zero without any failure; compare it with a run without failures. Storage units and
other monee components that fit none of the kinds are not devices and keep their monee
setpoints.

## Example

Two runs of the scenario: without agents, and with an agent on `tie_line` that closes it when a
`BranchFailureEvent` arrives. With the agent, the load is back one interval after the failure,
and 0.10 instead of 0.60 MWh of electric demand go unserved. The example silences monee's
warnings, which report on every solve the part of the network the failure cut off.

```{literalinclude} ../../../examples/multi_energy.py
:language: python
```

## API

{class}`~mango_energy_environments.MultiEnergyBehavior`,
{func}`~mango_energy_environments.coupled_scenario` and
{func}`~mango_energy_environments.create_coupled_net` are in the
[API reference](../reference/environments.md#multi-energy).
