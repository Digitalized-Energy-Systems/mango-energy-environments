"""Networks: convert a SimBench grid once, prepare and store it, then run it in two environments."""

import tempfile
from pathlib import Path

from mango_energy_environments import CopperPlateBehavior, PowerSystemsBehavior
from mango_energy_environments.network import (
    LOAD,
    add_quadratic_cost,
    connection_graph,
    drop_unusable_units,
    from_pandapower,
    load_network,
    load_simbench,
    save_network,
    to_pandapower,
)


def main():
    pp_net, profiles = load_simbench("1-LV-rural1--0-sw")  # pandapower net + hourly MW
    network = from_pandapower(pp_net, profiles).slice(0, 7 * 24)  # the first week

    drop_unusable_units(network)
    add_quadratic_cost(network, k=0.1, band=1.0)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lv-rural1.nc"
        save_network(network, path, meta={"source": "SimBench 1-LV-rural1--0-sw"})
        network = load_network(path)

    neighbours = connection_graph(network)  # e.g. for a mango graph topology
    copper_plate = CopperPlateBehavior(network)
    pp_net, timeseries, refs = to_pandapower(network)
    scheduling = PowerSystemsBehavior(pp_net, timeseries)

    print(
        f"{len(network.components)} components, {len(network.lines)} lines, "
        f"{len(network.time_index)} hours from {network.time_index[0]:%Y-%m-%d}"
    )
    assert {e.aid for e in copper_plate.entities()} == set(neighbours) == set(refs)
    assert len(scheduling.entities()) == len(refs)
    # the external grid (an import unit) covers what the local units cannot
    supply = sum(c.p_max for c in network.components.values() if c.kind != LOAD)
    demand = sum(c.p_max for c in network.components.values() if c.kind == LOAD)
    assert (supply >= demand).all()


if __name__ == "__main__":
    main()
