# Choosing an environment

All seven environments follow the same [contract](../guide/contract.md): agents bind, observe, act
and receive events the same way in each. They differ in what they model and how they treat time.
The four interval environments also share one vocabulary of observations and actions (see
{doc}`../guide/interval-environments`), so an agent written against it runs in each of them.

```{list-table}
:header-rows: 1
:stub-columns: 1
:widths: 2 4 3 3 4

* - Environment
  - Models
  - Time
  - Backend
  - Agents control
* - [Copper plate](copper-plate.md)
  - One energy balance per island and time step; lines only decide who is connected
  - Whole horizon at once
  - None (numpy)
  - Generators, renewables and storage: `set_schedule` (MW per step)
* - [Power systems scheduling](scheduling.md)
  - Dispatch on a pandapower model whose demand and generator limits follow time series
  - Time series replayed on mango's clock
  - pandapower data model, no power flow
  - Generators and storage: `regulate` (MW)
* - [Multi-energy restoration](restoration.md)
  - Coupled power, gas and heat networks after failures, with linepack and thermal storage
  - A solve whenever actions or failures make one due
  - monee; Gurobi by default, Ipopt with `solver=None`
  - Units: `regulate`, `set_q`, `set_pressure`; branches: `switch`
* - [Power flow](power-flow.md)
  - Voltages, line loadings and losses on any pandapower or SimBench grid
  - Intervals
  - pandapower AC power flow
  - Generators and storage: `regulate`, `schedule` (MW), `set_q` (Mvar)
* - [Multi-energy](multi-energy.md)
  - Coupled power, gas and heat after failures, with sector coupling
  - Intervals
  - monee, one step per interval (Ipopt)
  - Units and couplers: `regulate`, `schedule` (0…1); branches: `switch`
* - [EV fleet](ev-mobility.md)
  - EVs that drive between charging sites with scarce points; no grid
  - Intervals
  - Pure Python on mango's `Area2D`
  - EVs and stationary batteries: `regulate`, `schedule` (kW); EVs also `drive_to`
* - [Feeder](feeder.md)
  - Flexible device models and market rules on one power balance; no grid
  - Intervals
  - Plain Python device models
  - Devices: `regulate`, `schedule` (kW); `bid` with a market
```

## Which one fits?

- **Copper plate**: you develop or compare distributed dispatch algorithms and want results that
  depend only on the algorithm and the data. Fast, deterministic, and runs networks from PyPSA,
  SimBench or pandapower.
- **Power systems scheduling**: agents work on a pandapower data model and react to changing
  demand and limits over time, without a power flow.
- **Multi-energy restoration**: you need physics of coupled power, gas and heat networks after
  failures, on mango's clock. Runs are slower.
- **Power flow**: agents dispatch or curtail on a real grid, and you want to see overloads,
  voltage-band violations and losses.
- **Multi-energy**: like restoration, but interval by interval: failures are events, agents
  switch lines and dispatch heat pumps and CHPs.
- **EV fleet**: location matters: an EV helps only where it is, driving costs time and energy,
  and charging points are scarce.
- **Feeder**: you study flexible devices (batteries, heat pumps, electrolysers, flexible loads)
  or market rules without grid physics, or want to add a device model of your own.

## Page structure

Every environment page has the same sections: *When to use it*, *How it works*, *Binding
agents*, *Observations and actions*, *Public observations*, *Events*, *KPIs*, *Scenarios*,
*Example* and *API*. The reference details, such as every observation and action with its unit
and range, come from the environment's code.
