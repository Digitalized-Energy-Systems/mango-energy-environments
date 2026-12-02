# Contributing

Bug reports, questions and pull requests are welcome on
[GitHub](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/issues).
The general guidelines (issues, pull requests, style) are in
[`CONTRIBUTING.md`](https://github.com/Digitalized-Energy-Systems/mango-energy-environments/blob/main/CONTRIBUTING.md).
This page covers development setup and adding an environment.

## Development setup

```bash
git clone https://github.com/Digitalized-Energy-Systems/mango-energy-environments.git
cd mango-energy-environments
pip install -e ".[dev,docs]"
pytest tests/
ruff check . && ruff format --check .
```

Docstrings use NumPy style (`Parameters`, `Returns`, ...). Put units in names (`delay_s`,
`p_mw`) and types in annotations only.

## Adding an environment

An environment is a subclass of {class}`~mango_energy_environments.contract.EnergyBehavior`
that runs a backend (or none) on mango's clock. Before you start, read
{doc}`guide/contract`. Then:

1. **Declare `info`.** List every entity kind with its observations and actions. Each
   {class}`~mango_energy_environments.contract.Quantity` needs a unit from
   {data}`~mango_energy_environments.contract.UNITS`, a one-sentence meaning and its static
   bounds. Also declare the public observations, the events the environment emits, its KPIs
   with `better`, the time model, the sign conventions, the requirements (solver, licence) and
   the modelling assumptions.
2. **Implement the contract.** `entities()`, `install`, `observe(aid, name=None)`, `act`,
   `has_action` and `kpis()`. `install` first calls `super().install(agent)`, which gives the
   agent its port; a call without bind keywords binds nothing. Raise errors as the
   [rules](guide/contract.md#rules) require.
3. **Own your time.** Put scheduled changes on the environment's agenda (`initialize` and
   `on_step`), not on agent schedulers. Randomness takes a `seed`.
4. **Add the conformance test.** Add a factory to `FACTORIES` in `tests/test_contract.py`, and
   put environment-specific tests next to it.
5. **Write an example.** `examples/<name>.py` should be short, run in seconds and assert its
   result. `tests/test_examples.py` runs every example.
6. **Write the page.** `docs/source/environments/<name>.md`, following the template below.
   Add it to the *Environments* toctree and a card to the grid in `index.md`, to the
   comparison table in `environments/index.md`, and its classes to `reference/environments.md`
   and `reference/index.md`. Add a row to the *Environments* table in `README.md`.

### Environment page template

The `env-card` directive renders parts of `info`; everything else is prose:

`````md
# My environment

```{env-card} mango_energy_environments.MyBehavior
:part: overview
```

## When to use it

What it is for, and what it is not for.

## Binding agents

How entities map to agent ids, and any extra binding options.

## Observations and actions

```{env-card} mango_energy_environments.MyBehavior
:part: entities
```

## Public observations

```{env-card} mango_energy_environments.MyBehavior
:part: public
```

## Events

```{env-card} mango_energy_environments.MyBehavior
:part: events
```

## KPIs

```{env-card} mango_energy_environments.MyBehavior
:part: kpis
```

## Example

```{literalinclude} ../../../examples/my_environment.py
:language: python
```

## API

{class}`~mango_energy_environments.MyBehavior` in the
[API reference](../reference/environments.md#my-environment).
`````

The directive reports a unit outside `UNITS`, a missing description or a KPI without `better`
as a build warning, and the build treats warnings as errors.

## Building the documentation

```bash
sphinx-build -W --keep-going -b html docs/source docs/_build/html
```

Then open `docs/_build/html/index.html`. CI runs the same build, and Read the Docs builds
`main` with `.readthedocs.yaml`.

`python docs/plots.py` redraws the scenario figures in `docs/source/environments/figures`.
