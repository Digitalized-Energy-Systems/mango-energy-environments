# Network API

`mango_energy_environments.network`: loaders for pandapower grids with profiles, and the copper
plate's backend-neutral network with its converters and preparation steps. See
{doc}`../guide/networks` for the workflow.

```{eval-rst}
.. currentmodule:: mango_energy_environments.network
```

## Model

```{eval-rst}
.. autoclass:: Network

.. autoclass:: Component

.. data:: THERMAL
   :value: "gen"

   Component kind: thermal (synchronous) generator.

.. data:: RENEWABLE
   :value: "sgen"

   Component kind: renewable (static) generator such as wind, solar or run-of-river.

.. data:: STORAGE
   :value: "storage"

   Component kind: energy storage.

.. data:: LOAD
   :value: "load"

   Component kind: demand.

.. autofunction:: connection_graph
```

## Loaders

pandapower grids with profiles, for the pandapower environments as they are or for
{func}`~mango_energy_environments.network.from_pandapower`.

```{eval-rst}
.. autofunction:: load_simbench

.. autofunction:: load_oberrhein
```

## Converters

```{eval-rst}
.. autofunction:: from_pypsa

.. autofunction:: keep_buses

.. autofunction:: from_pandapower
```

## Preparation

```{eval-rst}
.. autofunction:: drop_unusable_units

.. autofunction:: add_quadratic_cost

.. autofunction:: set_storage_defaults
```

## Saving and loading

```{eval-rst}
.. autofunction:: save_network

.. autofunction:: load_network
```

## Backends

```{eval-rst}
.. autofunction:: to_pandapower
```
