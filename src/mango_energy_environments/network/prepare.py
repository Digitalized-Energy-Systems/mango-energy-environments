"""Source-independent preparation steps on a :class:`Network`, applied in memory after converting.

Generic: every benchmark value (cost factor, storage hours, carriers to drop) is a parameter.
Converters put ``carrier`` and the rated power ``p_nom`` (MW) into ``params`` of every
generator and storage unit; storage also carries ``max_hours``; generators of an emitting carrier
also carry ``co2_emissions`` (t CO₂ per MWh fuel) and ``efficiency`` (``from_pypsa``).
"""

from __future__ import annotations

import numpy as np

from .model import LOAD, RENEWABLE, STORAGE, THERMAL, Network, bridge_lines

__all__ = [
    "drop_unusable_units",
    "add_quadratic_cost",
    "add_co2_price",
    "set_storage_defaults",
]


def drop_unusable_units(net: Network, storage_carriers: tuple[str, ...] = ()) -> None:
    """Remove generators/storage units with zero or non-finite ``p_nom``, and storage units of
    the given carriers (e.g. ``("hydro",)`` when natural inflow is not modelled). A bus left
    without components loses its lines; lines through it are bridged (``bridge_lines``)."""
    for cid, c in list(net.components.items()):
        if c.kind == LOAD:
            continue
        p_nom = c.params["p_nom"]
        bad_carrier = c.kind == STORAGE and c.params.get("carrier") in storage_carriers
        if bad_carrier or not (np.isfinite(p_nom) and p_nom > 0):
            del net.components[cid]
    # 2026-12-02 D-344: the converters' rule again, for buses emptied here
    net.lines = bridge_lines(net.lines, {c.bus for c in net.components.values()})


def add_quadratic_cost(
    net: Network,
    k: float,
    band: float = 0.0,
    band_kinds: tuple[str, ...] = (RENEWABLE, STORAGE, THERMAL),
) -> None:
    """Set the quadratic cost coefficient c₂ (c₁ is kept). Overwrites existing values (idempotent).

    - thermal units with c₁ > 0: c₂ = k·c₁/p_nom — the marginal cost c₁ + 2·c₂·p rises from c₁
      at zero output to (1 + 2k)·c₁ at p_nom;
    - all other units whose kind is in *band_kinds* (default: renewables, storage and thermal
      units with c₁ ≤ 0): c₂ = band/(2·p_nom) — the marginal cost rises by *band* (€/MWh) from
      zero to full output (storage: on its net power). This gives price-responding algorithms a
      unique answer to a price; it is a modelling device, not a physical cost. Keep *band* below
      the cheapest thermal c₁ so merit order is unchanged;
    - the rest: c₂ = 0.

    ``k = 0`` and ``band = 0`` give the linear cost model.
    """
    for c in net.components.values():
        if c.kind == LOAD:
            continue
        c1, p_nom = c.cost[0], c.params["p_nom"]
        if p_nom <= 0:  # zero-capacity units get c₂ = 0, not NaN
            c2 = 0.0
        elif c.kind == THERMAL and c1 > 0:
            c2 = k * c1 / p_nom
        elif c.kind in band_kinds:
            c2 = band / (2 * p_nom)
        else:
            c2 = 0.0
        c.cost = (c1, c2)


def add_co2_price(net: Network, price: float) -> None:
    """Add a CO₂ price (€/t) to the linear cost c₁ of every thermal unit with ``co2_emissions``
    (t CO₂ per MWh fuel) in its params: c₁ += price · co2_emissions / efficiency (PyPSA-Eur's
    ``emission_prices``). c₂ is left as is; rerun :func:`add_quadratic_cost` to scale it."""
    # 2026-12-01 D-307: the generic step; the price and its source belong to the caller
    for c in net.components.values():
        co2 = c.params.get("co2_emissions", 0.0)
        if c.kind == THERMAL and co2 > 0:
            c.cost = (c.cost[0] + price * co2 / c.params["efficiency"], c.cost[1])


def set_storage_defaults(
    net: Network,
    max_hours: dict[str, float],
    soc_initial: float | None = None,
    marginal_cost: dict[str, float] | None = None,
) -> None:
    """Set ``max_hours`` per storage carrier (others keep theirs), if given the initial state of
    charge as a fraction of the energy capacity (p_nom · max_hours), and the linear cost c₁ per
    carrier from *marginal_cost* (others keep theirs; c₂ is left as is)."""
    for c in net.components.values():
        if c.kind != STORAGE:
            continue
        p = c.params
        p["max_hours"] = max_hours.get(p.get("carrier"), p["max_hours"])
        if soc_initial is not None:
            p["state_of_charge_initial"] = soc_initial * p["p_nom"] * p["max_hours"]
        if marginal_cost and p.get("carrier") in marginal_cost:
            c.cost = (marginal_cost[p["carrier"]], c.cost[1])
