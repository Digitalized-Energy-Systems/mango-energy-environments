# Installation

mango-energy-environments needs Python 3.11 or newer.

::::{tab-set}

:::{tab-item} From PyPI

```bash
pip install mango-energy-environments
```
:::

:::{tab-item} From source

```bash
git clone https://github.com/Digitalized-Energy-Systems/mango-energy-environments.git
cd mango-energy-environments
pip install -e ".[dev]"
```

The `dev` extra adds the test and lint tools.
:::

::::

This installs mango-agents, pandapower, monee and SimBench. Most environments need no extra
solver. The restoration environment defaults to Gurobi; with `solver=None` it uses Ipopt, which
ships with monee. The benchmark factories
{func}`~mango_energy_environments.create_small_benchmark_restoration_world` and
{func}`~mango_energy_environments.create_cigre_benchmark_restoration_world` use Ipopt.

## Optional requirements

| You want to | You also need |
|---|---|
| Run the [restoration](../environments/restoration.md) environment with its default `solver="gurobi"` (needed for mixed-integer formulations) | [Gurobi](https://www.gurobi.com/): `gurobipy` with a valid licence |
| Convert PyPSA networks with {func}`~mango_energy_environments.network.from_pypsa` | `pip install "mango-energy-environments[pypsa]"` |
| Build this documentation | `pip install -e ".[docs]"` (see {doc}`../contributing`) |

## Check the installation

In a clone of the repository, run the copper-plate example. It needs no solver:

```bash
python examples/copper_plate.py
```

It prints `{'max_abs_imbalance_mw': 0.0, 'shortfall_mwh': 0.0, 'surplus_mwh': 0.0, 'cost_eur': 220.0}`.
The {doc}`quickstart` walks through it.
