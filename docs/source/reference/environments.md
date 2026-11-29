# Environment classes

The environment pages describe what each environment models. This page documents the classes
and functions themselves.

## Copper plate

```{eval-rst}
.. autoclass:: mango_energy_environments.CopperPlateBehavior
   :exclude-members: info
```

## Power systems scheduling

```{eval-rst}
.. autoclass:: mango_energy_environments.PowerSystemsBehavior
   :exclude-members: info

.. autoclass:: mango_energy_environments.ComponentRef

.. autoclass:: mango_energy_environments.PowerUpdateInfo

.. autofunction:: mango_energy_environments.timeseries_from_profiles

.. autofunction:: mango_energy_environments.calculate_initial_time

.. autofunction:: mango_energy_environments.get_possible_components

.. autofunction:: mango_energy_environments.get_components_by_type
```

## Multi-energy restoration

```{eval-rst}
.. autoclass:: mango_energy_environments.RestorationEnvironmentBehavior
   :exclude-members: info
```

### Failures

```{eval-rst}
.. autoclass:: mango_energy_environments.Failure

.. autoclass:: mango_energy_environments.BranchFailureEvent

.. autoclass:: mango_energy_environments.NodeFailureEvent

.. autoclass:: mango_energy_environments.CustomFailureEvent

.. autofunction:: mango_energy_environments.schedule_failure

.. autofunction:: mango_energy_environments.apply_failures

.. autofunction:: mango_energy_environments.on_branch_failure

.. autofunction:: mango_energy_environments.on_node_failure

.. autofunction:: mango_energy_environments.on_custom_failure
```

### Agent ids and topologies

```{eval-rst}
.. autofunction:: mango_energy_environments.create_branch_aid

.. autofunction:: mango_energy_environments.topology_based_on_grid

.. autofunction:: mango_energy_environments.topology_based_on_grid_groups

.. autofunction:: mango_energy_environments.topology_based_on_sector_grid
```

## Interval environments

The base class of the power-flow, multi-energy, EV fleet and feeder environments. See
{doc}`../guide/interval-environments`.

```{eval-rst}
.. autoclass:: mango_energy_environments.IntervalBehavior
   :exclude-members: info

.. autofunction:: mango_energy_environments.environments.interval.interval_vocabulary
```

## Power flow

```{eval-rst}
.. autoclass:: mango_energy_environments.PowerFlowBehavior
   :exclude-members: info
```

Grids with profiles come from {func}`~mango_energy_environments.network.load_oberrhein` and
{func}`~mango_energy_environments.network.load_simbench`.

## Multi-energy

```{eval-rst}
.. autoclass:: mango_energy_environments.MultiEnergyBehavior
   :exclude-members: info

.. autofunction:: mango_energy_environments.coupled_scenario

.. autofunction:: mango_energy_environments.create_coupled_net
```

## Feeder

```{eval-rst}
.. autoclass:: mango_energy_environments.FeederBehavior
   :exclude-members: info

.. autofunction:: mango_energy_environments.environments.feeder.clear_merit_order
```

### Device models

```{eval-rst}
.. automodule:: mango_energy_environments.environments.feeder.devices
   :members:
```

### Scenarios

```{eval-rst}
.. autofunction:: mango_energy_environments.environments.feeder.feeder_ring

.. autofunction:: mango_energy_environments.environments.feeder.flex_feeder

.. autofunction:: mango_energy_environments.environments.feeder.quadratic_five

.. autofunction:: mango_energy_environments.environments.feeder.pv_profile

.. autodata:: mango_energy_environments.environments.feeder.LOAD_SHAPE
   :no-value:
```

## EV mobility

```{eval-rst}
.. autoclass:: mango_energy_environments.EVFleetBehavior
   :exclude-members: info

.. autoclass:: mango_energy_environments.environments.ev_mobility.Site

.. autoclass:: mango_energy_environments.environments.ev_mobility.EV

.. autoclass:: mango_energy_environments.environments.ev_mobility.Trip

.. autoclass:: mango_energy_environments.environments.ev_mobility.StationaryBattery
```
