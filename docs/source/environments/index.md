# Choosing an environment

All seven environments follow the same [contract](../guide/contract.md), so agents are bound,
observe, act and receive events the same way in each. They differ in what they model and in
how they treat time.

## Horizon and event-driven environments

These work on mango's clock directly: the whole horizon at once, time-series points at their
times, or physics solves whenever actions and failures make them due.

```{list-table}
:header-rows: 1
:stub-columns: 1
:widths: 2 3 3 3 3 3 2

* - Environment
  - Question
  - Physics
  - Time
  - Agents bind to
  - Actions
  - Needs
* - [Copper plate](copper-plate.md)
  - Distributed dispatch: who produces how much, at what cost?
  - None; one balance pool per island and time step
  - Whole horizon at once
  - A component, or all components at a bus
  - `set_schedule` (MW per step)
  - Nothing extra
* - [Power systems scheduling](scheduling.md)
  - Dispatch on a pandapower model, following demand and generation profiles over time
  - None; generator limits and demand only
  - Time series replayed on the clock
  - A generator, renewable, load or storage row
  - `regulate` (MW)
  - Nothing extra
* - [Multi-energy restoration](restoration.md)
  - Restoring supply in coupled power, gas and heat networks after failures
  - Multi-energy flow with inter-step dynamics (linepack, thermal storage)
  - Physics solves over elapsed time
  - A node, a unit at a node, or a branch
  - `regulate`, `set_q`, `set_pressure`, `switch`
  - Ipopt for the benchmark nets; Gurobi for mixed-integer formulations
```

## Interval environments

These settle the world interval by interval and share one vocabulary of observations and
actions (see {doc}`../guide/interval-environments`), so an agent written against it runs in
each of them.

```{list-table}
:header-rows: 1
:stub-columns: 1
:widths: 2 3 3 3 3 3 2

* - Environment
  - Question
  - Physics
  - Network input
  - Agents bind to
  - Actions
  - Needs
* - [Power flow](power-flow.md)
  - What do setpoints do to voltages, line loadings and losses?
  - AC power flow (pandapower), one per interval
  - pandapower net with optional profiles (`load_oberrhein`, `load_simbench`)
  - A generator, renewable, load or storage row
  - `regulate`, `schedule` (MW); `set_q` (Mvar)
  - Nothing extra
* - [Multi-energy](multi-energy.md)
  - Restoring coupled power, gas and heat after failures; sector coupling
  - Multi-energy flow (monee), one solve per interval; linepack and thermal state carried over
    where the network models them
  - monee network (`coupled_scenario`, `fetch_example_net`, ...)
  - A unit, coupler or switchable branch
  - `regulate`, `schedule` (fraction 0…1), `switch`
  - Nothing extra (Ipopt)
* - [EV fleet](ev-mobility.md)
  - Where energy is: EVs as mobile storage, scarce charging points, travel time
  - None; the feeder is the sum of the site balances; straight-line driving in mango's `Area2D`
  - Sites, EVs, trips, batteries (`EVFleetBehavior.street_grid`)
  - An EV, a site or a stationary battery
  - `regulate`, `schedule` (kW), `drive_to`, `release`
  - Nothing extra
* - [Feeder](feeder.md)
  - Flexible devices and market rules on a feeder: who balances, at what cost and welfare?
  - None; one copper-plate balance per interval; device models with storage
  - Device models (`flex_feeder`, `feeder_ring`, `quadratic_five`)
  - A device
  - `regulate`, `schedule` (kW); `bid` with a market
  - Nothing extra
```

Events and KPIs differ more than fit into a table; each environment page lists them.

## Which one fits?

Copper plate
: You develop or compare distributed dispatch algorithms and want results to depend only on
  the algorithm and the data. It is fast, deterministic and works with networks converted from
  PyPSA, SimBench or pandapower.

Power systems scheduling
: You want agents to work on a pandapower data model and react to changes over time, such as a
  new demand value every hour. No power flow is run.

Multi-energy restoration
: You need physics: voltages, pressures, temperatures and what failures do to coupled power,
  gas and heat networks. Actions and failures trigger monee solves, so runs are slower.

Power flow
: Your agents dispatch or curtail on a real grid and you want to know what that does to
  voltages and line loadings: overloads, voltage-band violations, losses. Any pandapower or
  SimBench grid, with real profiles.

Multi-energy
: Like the restoration environment, but interval by interval, with readable device names. A
  failure is an event; agents switch lines and dispatch heat pumps and CHPs.

EV fleet
: Location matters: an EV can only help where it is, driving costs time and energy, and
  charging points are scarce. Compare mobile with stationary storage, or coordinate charging
  slots with travel times.

Feeder
: You study flexible devices (batteries, a heat pump with a hot-water tank, an electrolyser, a
  flexible load) or market rules (uniform price, pay-as-bid) on a simple feeder without grid
  physics, or you want to add a device model of your own.

Each environment page has the same structure: an overview, what it is for, how agents bind,
every observation and action with units and ranges, its events and KPIs, and a runnable
example.
