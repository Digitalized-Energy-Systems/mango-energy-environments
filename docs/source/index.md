---
hide-toc: true
---

# mango-energy-environments

:::{div} hero-tagline
Reusable energy-system environments for multi-agent simulations with
[mango](https://mango-agents.readthedocs.io/).
:::

Agents bind to the components of an energy network (generators, loads, storage, EVs, nodes,
lines, pipes), observe them and act on them. The environment runs the network on mango's
simulation clock: it replays time series, injects failures, solves the physics where there is
any, and reports KPIs.

::::{div} hero-buttons

```{button-ref} getting-started/quickstart
:ref-type: doc
:color: primary
:shadow:

Get started
```

```{button-ref} environments/index
:ref-type: doc
:color: primary
:outline:

Choose an environment
```

```{button-link} https://github.com/Digitalized-Energy-Systems/mango-energy-environments
:color: secondary
:outline:

GitHub
```

::::

```bash
pip install mango-energy-environments
```

## Why this package

Testing a multi-agent algorithm for an energy system needs a network with data, a simulation of
what the agents' decisions do, time, disturbances and KPIs. This package provides these as
environments for mango's simulation world, and every environment follows one
[contract](guide/contract.md):

{octicon}`checklist` **It declares its interface.**
: Bindable components, observations and actions with units and ranges, events and KPIs.

{octicon}`clock` **It owns the physics and the time.**
: Time series, failures and physics run inside the environment, the same for every algorithm.

{octicon}`shield-check` **It is checked against its declaration.**
: A shared conformance test checks every environment against what it declares.

Agents are wired up the same way everywhere, so moving a study from the copper plate to a
pandapower or monee network changes the environment, not the agents' plumbing.

## Environments

::::{grid} 1 1 3 3
:gutter: 3

:::{grid-item-card} {octicon}`circle` Copper plate
:link: environments/copper-plate
:link-type: doc

Distributed dispatch without grid physics: one balance pool per island and time step.
```{card-footer}
{bdg-secondary-line}`numpy` {bdg-success-line}`no extra requirements`
```
:::

:::{grid-item-card} {octicon}`graph` Power systems scheduling
:link: environments/scheduling
:link-type: doc

Dispatch on a pandapower network, following replayed demand and generation time series.
```{card-footer}
{bdg-secondary-line}`pandapower` {bdg-success-line}`no extra requirements`
```
:::

:::{grid-item-card} {octicon}`zap` Multi-energy restoration
:link: environments/restoration
:link-type: doc

Restoring coupled power, gas and heat networks after failures, solved by monee.
```{card-footer}
{bdg-secondary-line}`monee` {bdg-warning-line}`Gurobi by default`
```
:::

:::{grid-item-card} {octicon}`pulse` Power flow
:link: environments/power-flow
:link-type: doc

An AC power flow on a pandapower or SimBench grid: setpoints move voltages, loadings and losses.
```{card-footer}
{bdg-secondary-line}`pandapower` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`flame` Multi-energy
:link: environments/multi-energy
:link-type: doc

Coupled power, heat and gas: a line fails, agents close a tie line and dispatch heat pumps
and CHPs.
```{card-footer}
{bdg-secondary-line}`monee` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`location` EV fleet
:link: environments/ev-mobility
:link-type: doc

EVs drive between charging sites in mango's 2-D space and help only where they are.
```{card-footer}
{bdg-secondary-line}`mango Area2D` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`home` Feeder
:link: environments/feeder
:link-type: doc

Batteries, heat pumps, electrolysers and flexible loads on a copper-plate feeder, with an
optional exchange.
```{card-footer}
{bdg-secondary-line}`plain Python` {bdg-info-line}`interval`
```
:::

::::

[Choosing an environment](environments/index.md) compares them side by side.

## Where to go next

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} {octicon}`rocket` Quickstart
:link: getting-started/quickstart
:link-type: doc

A network, an environment and its agents, and an evaluated dispatch.
:::

:::{grid-item-card} {octicon}`light-bulb` How it works
:link: guide/how-it-works
:link-type: doc

How environments, mango worlds and agents fit together, and how time and events work.
:::

:::{grid-item-card} {octicon}`database` Networks
:link: guide/networks
:link-type: doc

Which network each environment runs, and how to load, convert and prepare one.
:::

:::{grid-item-card} {octicon}`code` API reference
:link: reference/index
:link-type: doc

Every class and function, with parameters, units and return values.
:::

::::

```{toctree}
:caption: Getting started
:hidden:

getting-started/installation
getting-started/quickstart
```

```{toctree}
:caption: User guide
:hidden:

guide/how-it-works
guide/contract
guide/interval-environments
guide/networks
```

```{toctree}
:caption: Environments
:hidden:

environments/index
environments/copper-plate
environments/scheduling
environments/restoration
environments/power-flow
environments/multi-energy
environments/ev-mobility
environments/feeder
```

```{toctree}
:caption: Reference
:hidden:

reference/index
reference/contract
reference/environments
reference/networks
reference/worlds
```

```{toctree}
:caption: Development
:hidden:

contributing
GitHub <https://github.com/Digitalized-Energy-Systems/mango-energy-environments>
```
