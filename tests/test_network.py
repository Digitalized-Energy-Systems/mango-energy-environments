import copy
import json

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from mango_energy_environments.network import (
    LOAD,
    RENEWABLE,
    STORAGE,
    THERMAL,
    add_quadratic_cost,
    drop_unusable_units,
    from_pandapower,
    from_pypsa,
    keep_buses,
    load_network,
    save_network,
    set_storage_defaults,
)

pypsa = pytest.importorskip("pypsa")

T = 3


def test_from_pypsa(caplog):
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2024-01-01", periods=T, freq="h"))
    for b in ("b0", "b1", "b2"):
        n.add("Bus", b)
    n.add("Line", "l01", bus0="b0", bus1="b1", x=0.1, s_nom=100)
    n.add("Link", "k12", bus0="b1", bus1="b2", p_nom=50)
    n.add(
        "Generator",
        "coal",
        bus="b0",
        p_nom=10,
        marginal_cost=20,
        marginal_cost_quadratic=0.1,
    )
    n.add("Generator", "bio", bus="b0", p_nom=4, marginal_cost=15, carrier="biomass")
    n.add(
        "Generator", "pv", bus="b1", p_nom=5, p_max_pu=[0.0, 0.5, 1.0], carrier="solar"
    )
    n.add("Load", "d", bus="b1", p_set=[1.0, 2.0, 3.0])
    n.add("StorageUnit", "bat", bus="b2", p_nom=2, max_hours=2, p_min_pu=-1)
    n.add("Store", "tank", bus="b2")
    n.generators_t.marginal_cost["coal"] = [20.0, 30.0, 40.0]
    n.snapshot_weightings.loc[:, :] = 2.0

    cp = from_pypsa(n)

    kinds = {cid: c.kind for cid, c in cp.components.items()}
    assert kinds == {
        "coal": THERMAL,
        "bio": THERMAL,
        "pv": RENEWABLE,
        "d": LOAD,
        "bat": STORAGE,
    }
    np.testing.assert_array_equal(cp.components["pv"].p_max, [0.0, 2.5, 5.0])
    np.testing.assert_array_equal(cp.components["coal"].p_max, np.full(T, 10.0))
    np.testing.assert_array_equal(cp.components["d"].p_max, [1.0, 2.0, 3.0])
    np.testing.assert_array_equal(cp.components["bat"].p_min, np.full(T, -2.0))
    assert cp.components["coal"].cost == (20.0, 0.1)
    assert cp.components["coal"].params["p_nom"] == 10.0
    assert cp.components["bat"].params["max_hours"] == 2.0
    assert cp.components["bat"].params["p_nom"] == 2.0
    assert cp.lines == [("b0", "b1"), ("b1", "b2")]
    assert len(cp.time_index) == T
    assert "1 Store ignored" in caplog.text
    assert "snapshot weightings ignored" in caplog.text
    assert "time-varying marginal_cost ignored" in caplog.text


def test_from_pypsa_transformers_connect_buses(caplog):
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2024-01-01", periods=T, freq="h"))
    for b in ("hv", "mv"):
        n.add("Bus", b)
    n.add("Transformer", "t", bus0="hv", bus1="mv", x=0.1, s_nom=100)
    n.add("Generator", "g", bus="hv", p_nom=10)
    n.add("Load", "d", bus="mv", p_set=1.0)

    cp = from_pypsa(n)

    assert cp.lines == [("hv", "mv")]
    assert "Transformer" not in caplog.text


def test_from_pypsa_drops_and_bridges_buses_without_components(caplog):
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2024-01-01", periods=T, freq="h"))
    for b in ("b0", "b1", "b2"):
        n.add("Bus", b)
    n.add("Line", "l01", bus0="b0", bus1="b1", x=0.1, s_nom=100)
    n.add("Line", "l12", bus0="b1", bus1="b2", x=0.1, s_nom=100)
    n.add("Generator", "g", bus="b0", p_nom=10)
    n.add("Load", "d", bus="b2", p_set=1.0)

    cp = from_pypsa(n)

    assert cp.lines == [("b0", "b2")]  # bridged through the dropped b1
    assert "1 buses without components dropped: ['b1']" in caplog.text


def test_bridge_lines():
    from mango_energy_environments.network.model import bridge_lines

    # a - x - y - b, x - c, d - e: x, y unused → a, b, c all reach each other
    pairs = [("a", "x"), ("x", "y"), ("y", "b"), ("x", "c"), ("d", "e"), ("a", "d")]
    lines = bridge_lines(pairs, {"a", "b", "c", "d", "e"})
    assert lines == [("d", "e"), ("a", "d"), ("a", "b"), ("a", "c"), ("b", "c")]


@pytest.fixture
def net():
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2024-01-01", periods=2, freq="h"))
    n.add("Bus", "b")
    n.add("Generator", "coal", bus="b", p_nom=100, marginal_cost=20)
    n.add("Generator", "pv", bus="b", p_nom=50, p_max_pu=[0.2, 0.8], marginal_cost=0.01)
    n.add("Generator", "empty", bus="b", p_nom=0, marginal_cost=10)
    n.add("StorageUnit", "phs", bus="b", p_nom=10, carrier="PHS", max_hours=8)
    n.add("StorageUnit", "bat", bus="b", p_nom=4, carrier="battery", max_hours=1)
    n.add("StorageUnit", "dam", bus="b", p_nom=30, carrier="hydro", max_hours=100)
    return from_pypsa(n)


def prepare(net):
    drop_unusable_units(net, storage_carriers=("hydro",))
    add_quadratic_cost(net, k=0.11)
    set_storage_defaults(net, {"PHS": 6.0, "battery": 2.0}, soc_initial=0.5)


def test_prepare(net):
    prepare(net)
    c = net.components
    assert list(c) == ["coal", "pv", "phs", "bat"]
    assert c["coal"].cost == (20.0, pytest.approx(0.11 * 20 / 100))
    assert c["pv"].cost[1] == 0.0
    storage = [c["phs"].params, c["bat"].params]
    assert [p["max_hours"] for p in storage] == [6.0, 2.0]
    assert [p["state_of_charge_initial"] for p in storage] == [30.0, 4.0]
    # per-carrier c₁ (e.g. an ageing cost); other carriers and c₂ untouched
    c2 = c["bat"].cost[1]
    set_storage_defaults(net, {}, marginal_cost={"battery": 11.0})
    assert c["bat"].cost == (11.0, c2) and c["phs"].cost[0] == 0.0


def test_prepare_is_idempotent(net):
    prepare(net)
    before = copy.deepcopy(net.components)
    prepare(net)
    assert {k: (c.cost, c.params) for k, c in net.components.items()} == {
        k: (c.cost, c.params) for k, c in before.items()
    }


def test_linear_cost_model(net):
    add_quadratic_cost(net, k=0.0)
    assert all(c.cost[1] == 0 for c in net.components.values())


def test_curvature_band(net):
    prepare(net)
    c = net.components
    # a free thermal unit (e.g. geothermal) gets the band too
    c["coal"].cost = (0.0, 0.0)
    add_quadratic_cost(net, k=0.11, band=1.0)
    # full output reached at c₁ + band: c₂ = band / (2·p_nom)
    assert c["pv"].cost == (0.01, pytest.approx(1.0 / 100))
    assert c["bat"].cost[1] == pytest.approx(1.0 / 8)
    assert c["coal"].cost == (0.0, pytest.approx(1.0 / 200))
    # band only on storage (renewables + free thermal are pre-dispatched in ESB): others c₂ = 0
    add_quadratic_cost(net, k=0.11, band=1.0, band_kinds=(STORAGE,))
    assert c["bat"].cost[1] == pytest.approx(1.0 / 8)
    assert c["pv"].cost[1] == 0 and c["coal"].cost[1] == 0
    add_quadratic_cost(net, k=0.0, band=0.0)  # back to the linear model
    assert all(x.cost[1] == 0 for x in c.values())


def test_keep_buses():
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2024-01-01", periods=2, freq="h"))
    for b in ("in1", "in2", "out"):
        n.add("Bus", b)
    n.add("Line", "inner", bus0="in1", bus1="in2", x=0.1)
    n.add("Line", "tie", bus0="in2", bus1="out", x=0.1)
    n.add("Link", "dc", bus0="out", bus1="in1")
    n.add("Generator", "g_in", bus="in1", p_nom=1, p_max_pu=[0.5, 1.0])
    n.add("Generator", "g_out", bus="out", p_nom=1, p_max_pu=[0.5, 1.0])
    n.add("Load", "l_out", bus="out", p_set=[1.0, 1.0])
    keep_buses(n, ["in1", "in2"])
    assert list(n.buses.index) == ["in1", "in2"]
    assert list(n.lines.index) == ["inner"]
    assert n.links.empty and n.loads.empty
    assert list(n.generators.index) == ["g_in"]
    assert list(n.generators_t.p_max_pu.columns) == ["g_in"]


def test_save_load_roundtrip(tmp_path, net):
    prepare(net)
    net.lines = [("b", "b")]
    path = tmp_path / "net.nc"
    save_network(net, path, meta={"k": 0.11})
    back = load_network(path)

    assert back.time_index.equals(net.time_index)
    assert back.lines == net.lines
    assert list(back.components) == list(net.components)
    for cid, c in net.components.items():
        b = back.components[cid]
        assert (b.kind, b.bus, b.cost, b.params) == (c.kind, c.bus, c.cost, c.params)
        np.testing.assert_array_equal(b.p_min, c.p_min)
        np.testing.assert_array_equal(b.p_max, c.p_max)
    with xr.open_dataset(path) as ds:
        assert json.loads(ds.attrs["meta"]) == {"k": 0.11}


def test_load_rejects_other_nc(tmp_path):
    xr.Dataset({"x": ("i", [1.0])}).to_netcdf(tmp_path / "other.nc")
    with pytest.raises(ValueError, match="not a saved Network"):
        load_network(tmp_path / "other.nc")


def test_from_pandapower(caplog):
    import pandapower as pp

    n = pp.create_empty_network()
    b = [pp.create_bus(n, 380.0) for _ in range(6)]
    pp.create_switch(n, b[0], b[1], et="b", closed=True)  # busbar coupler
    pp.create_switch(n, b[1], b[4], et="b", closed=False)  # open: no connection
    pp.create_transformer(n, b[1], b[2], "160 MVA 380/110 kV")
    pp.create_line(n, b[2], b[3], 1.0, "490-AL1/64-ST1A 380.0")
    cut = pp.create_line(n, b[0], b[3], 1.0, "490-AL1/64-ST1A 380.0")
    pp.create_switch(n, b[0], cut, et="l", closed=False)  # open: line does not connect
    g = pp.create_gen(
        n, b[0], 200.0, max_p_mw=300.0, min_p_mw=50.0, name="coal", type="hard coal"
    )
    pp.create_poly_cost(n, g, "gen", cp1_eur_per_mw=27.3)
    pp.create_sgen(n, b[2], 10.0, name="wind", type="wind onshore")
    pp.create_sgen(n, b[2], 6.0, name="bio", type="biomass")  # fuel-fired → thermal
    pp.create_load(n, b[3], 80.0, name="load")
    pp.create_load(n, b[1], 10.0, name="static", scaling=0.5)
    pp.create_ext_grid(n, b[4])
    idx = pd.date_range("2016-01-01", periods=T, freq="h")
    profiles = {
        "load": pd.DataFrame({0: [70.0, 80.0, 90.0]}, index=idx),
        "sgen": pd.DataFrame({0: [0.0, 5.0, 10.0]}, index=idx),
    }
    net = from_pandapower(n, profiles)
    c = net.components
    assert net.time_index.equals(idx)
    assert (c["coal"].kind, c["coal"].bus, c["coal"].cost) == (
        THERMAL,
        "0",
        (27.3, 0.0),
    )
    assert (
        c["coal"].p_min.tolist() == [0.0] * T
    )  # min_p_mw ignored (no unit commitment)
    assert c["coal"].p_max.tolist() == [300.0] * T
    assert c["wind"].kind == RENEWABLE and c["wind"].p_max.tolist() == [0.0, 5.0, 10.0]
    assert c["bio"].kind == THERMAL and c["bio"].p_max.tolist() == [6.0] * T
    assert c["load"].kind == LOAD and c["load"].p_max.tolist() == [70.0, 80.0, 90.0]
    assert c["static"].p_max.tolist() == [5.0] * T  # no profile column: p_mw × scaling
    assert sorted(net.lines) == [
        ("0", "1"),
        ("1", "2"),
        ("2", "3"),
    ]  # switch, trafo, line
    grid = c["ext_grid-0"]  # unnamed: table-index id
    assert (grid.kind, grid.bus, grid.params["carrier"]) == (THERMAL, "4", "ext_grid")
    assert grid.p_max.tolist() == [0.0] * T  # cut off by the open switch: no demand
    assert "ext_grid ignored" not in caplog.text
    assert "buses without components dropped: ['5']" in caplog.text
    profiles["sgen"].iloc[1, 0] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        from_pandapower(n, profiles)


def test_from_pandapower_ext_grid_limit_and_cost():
    import pandapower as pp

    n = pp.create_empty_network()
    b = pp.create_bus(n, 0.4)
    pp.create_ext_grid(n, b, name="grid", max_p_mw=0.2)
    pp.create_poly_cost(n, 0, "ext_grid", cp1_eur_per_mw=25.0)
    pp.create_load(n, b, 0.1, name="load")
    idx = pd.date_range("2016-01-01", periods=T, freq="h")
    net = from_pandapower(n, {"load": pd.DataFrame({0: [0.1, 0.3, 0.2]}, index=idx)})
    grid = net.components["grid"]
    assert grid.p_max.tolist() == [0.2] * T and grid.cost == (25.0, 0.0)


def test_from_pandapower_clips_negative_sgen_profiles():
    import pandapower as pp

    n = pp.create_empty_network()
    b = pp.create_bus(n, 20.0)
    pp.create_sgen(n, b, 1.0, name="pv", type="PV")
    pp.create_load(n, b, 1.0, name="load")
    idx = pd.date_range("2016-01-01", periods=T, freq="h")
    profiles = {"sgen": pd.DataFrame({0: [-1.2e-6, 0.5, -0.0024]}, index=idx)}
    net = from_pandapower(n, profiles)
    assert net.components["pv"].p_max.tolist() == [0.0, 0.5, 0.0]
    assert net.components["pv"].params["p_nom"] == 0.5


def test_from_pandapower_maps_storage(caplog):
    import pandapower as pp

    n = pp.create_empty_network()
    b = pp.create_bus(n, 0.4)
    pp.create_storage(
        n, b, -0.1, max_e_mwh=2.0, sn_mva=0.5, soc_percent=50, name="bat", type="PV"
    )
    pp.create_storage(n, b, 0.0, max_e_mwh=1.0, min_p_mw=-0.25, max_p_mw=0.25)
    n.storage["efficiency_store"] = [0.9, np.nan]
    pp.create_poly_cost(n, 0, "storage", cp1_eur_per_mw=3.0)
    pp.create_load(n, b, 0.1, name="load")
    idx = pd.date_range("2016-01-01", periods=T, freq="h")
    net = from_pandapower(n, {"storage": pd.DataFrame({0: [-0.1] * T}, index=idx)})
    bat = net.components["bat"]
    assert (bat.kind, bat.bus, bat.cost) == (STORAGE, "0", (3.0, 0.0))
    assert bat.p_min.tolist() == [-0.5] * T and bat.p_max.tolist() == [0.5] * T
    assert bat.params == {
        "carrier": "PV",
        "p_nom": 0.5,
        "max_hours": 4.0,
        "state_of_charge_initial": 1.0,
        "efficiency_store": 0.9,
        "efficiency_dispatch": 1.0,
    }
    other = net.components["storage-1"].params  # no sn_mva: rated by its power limits
    assert (other["p_nom"], other["max_hours"], other["efficiency_store"]) == (
        0.25,
        4.0,
        1.0,
    )
    assert other["state_of_charge_initial"] == 0.0  # soc_percent unset (NaN)
    assert "storage ignored" not in caplog.text


def test_from_pandapower_splits_the_import_per_island():
    import pandapower as pp

    n = pp.create_empty_network()
    b = [pp.create_bus(n, 110.0) for _ in range(3)]
    pp.create_line(n, b[0], b[1], 1.0, "149-AL1/24-ST1A 110.0")
    pp.create_ext_grid(n, b[0], name="a")
    pp.create_ext_grid(n, b[1], name="b")
    pp.create_ext_grid(n, b[2], name="c")
    pp.create_ext_grid(n, b[2], name="fixed", max_p_mw=1.0)
    pp.create_load(n, b[1], 0.0, name="l1")
    pp.create_load(n, b[2], 0.0, name="l2")
    idx = pd.date_range("2016-01-01", periods=T, freq="h")
    load = pd.DataFrame({0: [60.0, 90.0, 30.0], 1: [5.0, 10.0, 2.0]}, index=idx)
    c = from_pandapower(n, {"load": load}).components
    assert c["a"].p_max.tolist() == c["b"].p_max.tolist() == [45.0] * T
    assert c["a"].params["p_nom"] == 45.0
    assert c["c"].p_max.tolist() == [10.0] * T  # max_p_mw of "fixed" is not deducted
    assert c["fixed"].p_max.tolist() == [1.0] * T
