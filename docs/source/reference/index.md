# API reference

Everything listed here is importable from `mango_energy_environments`. The network functions
are also available from `mango_energy_environments.network`, and the contract types from
`mango_energy_environments.contract`.

## Contract

What every environment implements. See {doc}`../guide/contract` for the rules.

```{eval-rst}
.. currentmodule:: mango_energy_environments.contract

.. autosummary::

   EnergyBehavior
   Port
   EnvInfo
   Kind
   Quantity
   Entity
   install_agents
   UNITS
```

## Environments

```{eval-rst}
.. currentmodule:: mango_energy_environments

.. autosummary::

   CopperPlateBehavior
   PowerSystemsBehavior
   ComponentRef
   PowerUpdateInfo
   timeseries_from_profiles
   RestorationEnvironmentBehavior
   Failure
   BranchFailureEvent
   NodeFailureEvent
   CustomFailureEvent
   create_branch_aid
   topology_based_on_grid
   topology_based_on_grid_groups
   topology_based_on_sector_grid
   IntervalBehavior
   PowerFlowBehavior
   MultiEnergyBehavior
   coupled_scenario
   EVFleetBehavior
   FeederBehavior
```

## Networks

```{eval-rst}
.. currentmodule:: mango_energy_environments.network

.. autosummary::

   Network
   Component
   connection_graph
   from_pypsa
   keep_buses
   load_simbench
   load_oberrhein
   from_pandapower
   drop_unusable_units
   add_quadratic_cost
   set_storage_defaults
   save_network
   load_network
   to_pandapower
```

## World factories and monee helpers

```{eval-rst}
.. currentmodule:: mango_energy_environments

.. autosummary::

   create_restoration_world
   create_small_benchmark_restoration_world
   create_cigre_benchmark_restoration_world
   enable_poisson_com_for_monee
   fetch_example_net
   fetch_cigre_net
   create_coupled_net
   calc_general_resilience_performance
   solve_load_shedding_optimization
   solve_load_shedding_optimization_relaxed
```
