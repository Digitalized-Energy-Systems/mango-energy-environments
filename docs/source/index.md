---
hide-toc: true
---

# mango-energy-environments

:::{div} hero-tagline
Reusable energy-system environments for multi-agent simulations with
[mango](https://mango-agents.readthedocs.io/).
:::

Agents bind to the components of an energy network (generators, loads, storage, nodes, lines,
pipes), observe them and act on them. The environment runs the network on mango's simulation
clock: it replays time series, injects failures, solves the physics where there is physics, and
reports how well the network is served.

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

Browse the environments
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

Testing a multi-agent algorithm for an energy system takes more than the algorithm: a network
with realistic data, a simulation of what the agents' decisions do to it, a notion of time,
disturbances, and numbers to judge the outcome. Rebuilding this for every study makes results
hard to compare and code hard to reuse.

This package provides such environments as plug-ins for mango's simulation world. Every
environment follows one [contract](guide/contract.md):

{octicon}`checklist` **It declares its interface.**
: Which components agents can bind to, what they observe and do (with units and ranges), which
  events the environment emits and which KPIs it reports. The environment pages of this
  documentation are generated from that declaration.

{octicon}`clock` **It owns the physics and the time.**
: Time series, failures and physics solves run inside the environment, the same way for every
  algorithm under test, whether or not an agent is listening.

{octicon}`shield-check` **It is checked against its declaration.**
: A shared conformance test binds an agent to every entity and checks observations, actions,
  errors and KPIs against what the environment declares.

Because agents are wired up the same way everywhere (bind, observe, act, react to events, read
KPIs), moving a study from a fast copper-plate model to a physical pandapower or monee network
changes the environment, not the plumbing.

## Environments

::::{grid} 1 1 3 3
:gutter: 3

:::{grid-item-card} {octicon}`circle` Copper plate
:link: environments/copper-plate
:link-type: doc

Distributed dispatch without grid physics: one balance pool per island and time step. Lines
only decide which buses form an island and which agents are neighbours.
```{card-footer}
{bdg-secondary-line}`numpy` {bdg-success-line}`no extra requirements`
```
:::

:::{grid-item-card} {octicon}`graph` Power systems scheduling
:link: environments/scheduling
:link-type: doc

Dispatch on a pandapower network. Generator limits and demand follow time series that the
environment replays on the simulation clock.
```{card-footer}
{bdg-secondary-line}`pandapower` {bdg-success-line}`no extra requirements`
```
:::

:::{grid-item-card} {octicon}`zap` Multi-energy restoration
:link: environments/restoration
:link-type: doc

Restoration of coupled power, gas and heat networks after failures, with the multi-energy
flow solved by monee.
```{card-footer}
{bdg-secondary-line}`monee` {bdg-warning-line}`Gurobi for mixed-integer nets`
```
:::

:::{grid-item-card} {octicon}`pulse` Power flow
:link: environments/power-flow
:link-type: doc

An AC power flow on any pandapower or SimBench grid, interval by interval: every setpoint
moves voltages, line loadings and losses.
```{card-footer}
{bdg-secondary-line}`pandapower` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`flame` Multi-energy
:link: environments/multi-energy
:link-type: doc

Coupled power, heat and gas: a line fails, agents close a tie line and dispatch heat pumps
and CHPs. Interval by interval.
```{card-footer}
{bdg-secondary-line}`monee` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`location` EV fleet
:link: environments/ev-mobility
:link-type: doc

EVs drive between charging sites in mango's 2-D space. An EV helps only where it is, and
driving there costs time and energy.
```{card-footer}
{bdg-secondary-line}`mango Area2D` {bdg-info-line}`interval`
```
:::

:::{grid-item-card} {octicon}`home` Feeder
:link: environments/feeder
:link-type: doc

Device models on a copper-plate feeder (batteries, heat pumps, electrolysers, flexible loads)
and an optional exchange (uniform price or pay-as-bid).
```{card-footer}
{bdg-secondary-line}`plain Python` {bdg-info-line}`interval`
```
:::

::::

The four **interval environments** settle the world interval by interval and share one
vocabulary, so an agent written against it runs in each of them. See
{doc}`guide/interval-environments`.

## Where to go next

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} {octicon}`rocket` Quickstart
:link: getting-started/quickstart
:link-type: doc

Build a network, an environment and its agents, and evaluate a dispatch in a few lines.
:::

:::{grid-item-card} {octicon}`light-bulb` How it works
:link: guide/how-it-works
:link-type: doc

How networks, environments, mango worlds and agents fit together, and how time and events
work.
:::

:::{grid-item-card} {octicon}`database` Networks
:link: guide/networks
:link-type: doc

What each environment runs: pandapower and monee networks as they are, SimBench grids with
profiles, and the copper plate's backend-neutral network.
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
