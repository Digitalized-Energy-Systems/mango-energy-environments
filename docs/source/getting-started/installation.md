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

The `dev` extra adds pytest and PyPSA, so you can run the tests (`pytest tests/`) and the
examples in `examples/`.
:::

::::

This installs mango-agents, pandapower, monee, SimBench and the scientific Python stack. Every
environment works right away on its bundled networks; the two multi-energy environments
solve them with Ipopt, which comes with monee (the restoration environment with
`solver=None`, which its benchmark worlds set).

## Optional requirements

| You want to | You also need |
|---|---|
| Run the [multi-energy restoration](../environments/restoration.md) environment with its default `solver="gurobi"`, which mixed-integer monee formulations such as MISOCP need | [Gurobi](https://www.gurobi.com/): `gurobipy` with a valid licence (academic licences are free). |
| Convert PyPSA networks with {func}`~mango_energy_environments.network.from_pypsa` | PyPSA: `pip install "mango-energy-environments[pypsa]"` |
| Build this documentation | `pip install -e ".[docs]"` (see {doc}`../contributing`) |

## Check the installation

In a clone of the repository, run the copper-plate example. It needs no solver and finishes in
a few seconds, most of them spent importing the packages:

```bash
python examples/copper_plate.py
```

It prints `{'max_abs_imbalance_mw': 0.0, 'shortfall_mwh': 0.0, 'surplus_mwh': 0.0, 'cost_eur': 220.0}`. The {doc}`quickstart` walks through it line by line.
