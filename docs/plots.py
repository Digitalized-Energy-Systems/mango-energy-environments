"""Draw the scenario figures of the environment pages into docs/source/environments/figures.

Run ``python docs/plots.py`` after changing a scenario and commit the SVGs.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

OUT = Path(__file__).parent / "source" / "environments" / "figures"

INK = "#191919"
MUTED = "#666666"
FAINT = "#d9d9d9"
POWER = "#257de0"
HEAT = "#f47230"
GAS = "#00b894"
PV = "#f2a600"
FAILURE = "#ec4647"

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.size": 9,
        "text.color": INK,
        "axes.labelcolor": MUTED,
        "axes.edgecolor": FAINT,
        "axes.titlesize": 10,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "legend.frameon": False,
        "svg.fonttype": "none",
        "svg.hashsalt": "mango-energy-environments",
    }
)


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        OUT / name, bbox_inches="tight", facecolor="white", metadata={"Date": None}
    )
    plt.close(fig)


def edge(ax, a, b, color, rad=0.0, **style):
    ax.annotate(
        "",
        xy=b,
        xytext=a,
        arrowprops=dict(
            arrowstyle="-",
            color=color,
            connectionstyle=f"arc3,rad={rad}",
            shrinkA=0,
            shrinkB=0,
            **style,
        ),
        zorder=1,
    )


def ev_street_grid():
    from mango_energy_environments import EVFleetBehavior

    behavior = EVFleetBehavior.street_grid()
    sites = list(behavior.sites.values())
    evs = list(behavior.evs.values())
    dt_h = behavior.dt_h
    hours = [k * dt_h for k in range(behavior.steps + 1)]

    fig = plt.figure(figsize=(10, 7.2))
    grid = fig.add_gridspec(
        5,
        2,
        width_ratios=[1.25, 1],
        height_ratios=[1, 1, 1, 0.8, 2.6],
        hspace=0.55,
        wspace=0.18,
    )

    ax = fig.add_subplot(grid[0:4, 0])
    ax.set_title("Street grid (5 km × 2.3 km)")
    speed_m_s = evs[0].speed_m_s
    for i, a in enumerate(sites):
        for b in sites[i + 1 :]:
            d = math.dist((a.x_m, a.y_m), (b.x_m, b.y_m))
            ax.plot([a.x_m, b.x_m], [a.y_m, b.y_m], color=FAINT, lw=1.5, zorder=1)
            ax.text(
                (a.x_m + b.x_m) / 2,
                (a.y_m + b.y_m) / 2,
                f"{d / 1000:.1f} km\n{d / speed_m_s / 60:.0f} min",
                ha="center",
                va="center",
                fontsize=8,
                color=MUTED,
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none"),
            )
    for site in sites:
        home = ", ".join(e.name for e in evs if e.home == site.name)
        ax.plot(
            site.x_m, site.y_m, "s", ms=11, color=POWER, mec="white", mew=2, zorder=3
        )
        label = f"{site.name}\n{site.points} × {site.point_kw:g} kW points\n{max(site.pv_kw):.0f} kW PV\nhome of {home}"
        if site.y_m < 500:
            ax.text(
                site.x_m + 150,
                site.y_m - 180,
                label,
                ha="right",
                va="top",
                fontsize=8,
                linespacing=1.4,
            )
        else:
            ax.text(
                site.x_m + 150,
                site.y_m,
                label,
                ha="left",
                va="center",
                fontsize=8,
                linespacing=1.4,
            )
    ax.set_xlim(-300, 5400)
    ax.set_ylim(-1150, 2750)
    ax.set_aspect("equal")
    ax.set_anchor("N")
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")

    profile_axes = []
    for row, site in enumerate(sites):
        pax = fig.add_subplot(
            grid[row, 1], sharex=profile_axes[0] if profile_axes else None
        )
        pax.fill_between(
            hours[:-1], site.pv_kw, step="post", color=PV, alpha=0.35, lw=0
        )
        pax.step(hours[:-1], site.load_kw, where="post", color=POWER, lw=1.5)
        pax.set_title(site.name, fontsize=9)
        pax.set_ylim(0, 32)
        pax.set_yticks([0, 15, 30])
        pax.set_ylabel("kW")
        pax.tick_params(labelbottom=False)
        profile_axes.append(pax)
    profile_axes[0].legend(
        [
            Line2D([], [], color=POWER, lw=1.5),
            plt.Rectangle((0, 0), 1, 1, color=PV, alpha=0.35),
        ],
        ["load", "PV"],
        loc="upper left",
        ncol=2,
        fontsize=8,
    )
    price_ax = fig.add_subplot(grid[3, 1], sharex=profile_axes[0])
    price_ax.step(
        hours[:-1], [p * 100 for p in behavior.prices], where="post", color=INK, lw=1.5
    )
    price_ax.set_title("price", fontsize=9)
    price_ax.set_ylabel("ct/kWh")
    price_ax.set_ylim(15, 45)

    trips_ax = fig.add_subplot(grid[4, :])
    trips_ax.set_title("Trips of the six EVs (seed 0)")
    for row, ev in enumerate(evs):
        for trip in ev.trips:
            if trip.km == 0:
                continue
            start, end = trip.depart * dt_h, trip.back * dt_h
            evening = trip.need_kwh is not None
            trips_ax.barh(
                row,
                end - start,
                left=start,
                height=0.6,
                color=HEAT if evening else POWER,
            )
            trips_ax.text(
                end + 0.15, row, f"{trip.km:g} km", va="center", fontsize=8, color=MUTED
            )
    trips_ax.set_yticks(range(len(evs)), [f"{ev.name} ({ev.home})" for ev in evs])
    trips_ax.invert_yaxis()
    trips_ax.set_xlim(0, 24)
    trips_ax.set_xticks(range(0, 25, 3))
    trips_ax.set_xlabel("hour of the day")
    trips_ax.legend(
        [
            plt.Rectangle((0, 0), 1, 1, color=POWER),
            plt.Rectangle((0, 0), 1, 1, color=HEAT),
        ],
        ["commute or errand", "evening trip, 24 kWh needed"],
        loc="lower left",
        fontsize=8,
    )
    for pax in [*profile_axes, price_ax]:
        pax.set_xlim(0, 24)
        pax.set_xticks(range(0, 25, 6))
    price_ax.set_xlabel("hour of the day")
    save(fig, "ev-street-grid.svg")


def oberrhein():
    import pandapower.plotting as pplot

    from mango_energy_environments.network import load_oberrhein

    net, _ = load_oberrhein()
    fig, ax = plt.subplots(figsize=(8, 8.4))
    collections = [
        pplot.create_line_collection(net, color="#a6a6a6", linewidths=1.4, zorder=1),
        pplot.create_bus_collection(net, size=0.0012, color=MUTED, zorder=2),
        pplot.create_trafo_collection(net, size=0.0025, color=INK, zorder=4),
        pplot.create_ext_grid_collection(
            net, size=0.004, orientation=0, color=INK, zorder=4
        ),
        pplot.create_bus_collection(
            net,
            buses=net.gen.bus,
            size=0.0035,
            patch_type="rect",
            color=POWER,
            zorder=5,
        ),
    ]
    pplot.draw_collections(collections, ax=ax)
    # gen-0/gen-1 and gen-2/gen-3 sit at neighbouring buses
    offsets = {0: (10, -14), 1: (-10, 8), 2: (10, 6), 3: (-10, -14), 4: (10, 6)}
    for idx, bus in net.gen.bus.items():
        x, y = json.loads(net.bus.geo.at[bus])["coordinates"]
        dx, dy = offsets[idx]
        ax.annotate(
            f"gen-{idx}",
            (x, y),
            xytext=(dx, dy),
            textcoords="offset points",
            ha="left" if dx > 0 else "right",
            fontsize=9,
            weight="bold",
        )
    hv_kv = net.bus.vn_kv.max()
    ax.legend(
        [
            Line2D([], [], color="#a6a6a6", lw=1.4),
            Line2D([], [], ls="", marker="o", color=MUTED, ms=4),
            Line2D([], [], ls="", marker="s", color=POWER, ms=7),
            Line2D([], [], ls="", marker="s", color=INK, ms=7, mfc="white"),
        ],
        [
            "line (20 kV)",
            "bus",
            "generator gen-0 … gen-4 (0 … 20 MW)",
            f"upstream grid ({hv_kv:g} kV) and transformer",
        ],
        loc="lower left",
    )
    ax.set_title(
        f"MV Oberrhein: {len(net.bus)} buses, {len(net.line)} lines, "
        f"{len(net.trafo)} transformers {hv_kv:g}/20 kV"
    )
    ax.set_axis_off()
    save(fig, "power-flow-oberrhein.svg")


def coupled_net():
    from mango_energy_environments import create_coupled_net

    net = create_coupled_net()
    pos = {f"bus_{i}": (1.2 * i, 4.2) for i in range(6)}
    pos |= {"bus_6": (2.4, 5.3), "bus_7": (4.8, 5.3)}
    pos |= {f"gas_{i}": (1.2 * i, 1.4) for i in range(4)}
    pos |= {f"supply_{i}": (5.4 + 2.0 * i, 1.6) for i in range(3)}
    pos |= {f"return_{i}": (5.4 + 2.0 * i, 0.2) for i in range(3)}
    pos |= {"chp": (3.0, 2.8), "heat_pump": (6.6, 2.8)}
    carrier = {"PowerGrid": POWER, "GasGrid": GAS, "WaterGrid": HEAT}
    names = {node.id: node.name for node in net.nodes}

    fig, ax = plt.subplots(figsize=(10, 6.4))
    rads = {
        "supply_pipe_0_2": -0.3,
        "return_pipe_2_0": 0.3,
        "bypass": 0.4,
        "bypass_2": -0.4,
    }
    labels = {
        "tie_line": ("tie_line (normally open)", (0.95, 0.15), "center", MUTED),
        "line_4_5": ("line_4_5 fails", (0, -0.3), "center", FAILURE),
        "bypass": ("bypass", (-0.62, 0), "right", MUTED),
        "bypass_2": ("bypass_2", (0.62, 0), "left", MUTED),
    }
    for branch in net.branches:
        if not branch.independent:
            continue
        a, b = names[branch.from_node_id], names[branch.to_node_id]
        model = branch.model
        color = carrier[type(net.node_by_id(branch.from_node_id).grid).__name__]
        style = {"lw": 2.2}
        if branch.name == "tie_line":
            style = {"lw": 1.5, "ls": (0, (4, 3))}
        if type(model).__name__ == "HeatExchangerLoad":
            style = {"lw": 1.2, "ls": (0, (1, 2))}
            ax.text(
                pos[a][0],
                (pos[a][1] + pos[b][1]) / 2,
                f"{branch.name}\n{model.q_mw_set:g} MW",
                ha="center",
                va="center",
                fontsize=7.5,
                color=MUTED,
                zorder=4,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none"),
            )
        edge(
            ax,
            pos[a],
            pos[b],
            FAILURE if branch.name == "line_4_5" else color,
            rads.get(branch.name, 0.0),
            **style,
        )
        if branch.name in labels:
            text, (dx, dy), ha, ink = labels[branch.name]
            (xa, ya), (xb, yb) = pos[a], pos[b]
            ax.text(
                (xa + xb) / 2 + dx,
                (ya + yb) / 2 + dy,
                text,
                ha=ha,
                va="center",
                fontsize=8,
                color=ink,
            )

    for compound in net.compounds:
        connected = compound.connected_to
        targets = [names[connected["power_node_id"]], "supply_0", "return_0"]
        if "gas_node_id" in connected:
            targets.append(names[connected["gas_node_id"]])
        for target in targets:
            edge(ax, pos[compound.name], pos[target], MUTED, lw=1, ls=(0, (2, 2)))
        x, y = pos[compound.name]
        ax.add_patch(
            FancyBboxPatch(
                (x - 0.45, y - 0.2),
                0.9,
                0.4,
                boxstyle="round,pad=0.02",
                fc="white",
                ec=INK,
                lw=1.2,
                zorder=3,
            )
        )
        ax.text(
            x,
            y,
            compound.name,
            ha="center",
            va="center",
            fontsize=9,
            weight="bold",
            zorder=4,
        )

    for node in net.nodes:
        if node.name is None:
            continue
        x, y = pos[node.name]
        ax.plot(
            x,
            y,
            "o",
            ms=9,
            color=carrier[type(node.grid).__name__],
            mec="white",
            mew=1.5,
            zorder=3,
        )
        below = node.name.startswith(("return", "gas"))
        ax.text(
            x,
            y + (-0.28 if below else 0.28),
            node.name,
            ha="center",
            va="center",
            fontsize=8,
        )

    for child in net.childs:
        node = net.node_by_id(child.node_id)
        x, y = pos[node.name]
        model = child.model
        kind = type(model).__name__
        if kind in ("ExtPowerGrid", "ExtHydrGrid"):
            ax.plot(x - 0.55, y, "s", ms=10, color=INK, zorder=3)
            edge(ax, (x - 0.55, y), (x, y), INK, lw=1)
            ax.text(
                x - 0.75,
                y,
                child.name,
                ha="right",
                va="center",
                fontsize=8,
                weight="bold",
            )
            continue
        label = (
            f"{child.name}\n{model.p_mw:g} MW"
            if kind == "PowerLoad"
            else f"{child.name}\n{model.mass_flow_kgs:g} kg/s"
        )
        up = y > 5
        ax.annotate(
            label,
            (x, y),
            xytext=(x, y + (0.6 if up else -0.75)),
            ha="center",
            va="bottom" if up else "top",
            fontsize=7.5,
            color=MUTED,
            arrowprops=dict(arrowstyle="-|>", color=MUTED, lw=1, shrinkA=0, shrinkB=5),
        )

    ax.legend(
        [
            Line2D([], [], color=POWER, lw=2.2),
            Line2D([], [], color=GAS, lw=2.2),
            Line2D([], [], color=HEAT, lw=2.2),
            Line2D([], [], color=HEAT, lw=1.2, ls=(0, (1, 2))),
            Line2D([], [], color=MUTED, lw=1, ls=(0, (2, 2))),
            Line2D([], [], ls="", marker="s", color=INK, ms=8),
        ],
        [
            "power line (20 kV)",
            "gas pipe",
            "heat pipe, supply and return",
            "heat consumer",
            "coupler connection",
            "external grid",
        ],
        loc="upper left",
        bbox_to_anchor=(1.0, 1.0),
    )
    ax.set_title(
        "create_coupled_net(): power, gas and heat, coupled by a CHP and a heat pump",
        pad=36,
    )
    ax.set_aspect("equal")
    ax.set_axis_off()
    save(fig, "multi-energy-coupled-net.svg")


def feeder_topology():
    from mango_energy_environments.environments.feeder import feeder_ring, flex_feeder

    step, width, height, gap = 1.6, 1.48, 0.46, 0.56
    feeders = [("feeder_ring()", feeder_ring()), ("flex_feeder()", flex_feeder())]
    layouts = [
        (title, feeder.models, house_columns(feeder.models))
        for title, feeder in feeders
    ]
    most = max(len(columns) for _, _, columns in layouts)
    fig, axes = plt.subplots(2, 1, figsize=(11, 5.6), gridspec_kw={"hspace": 0.15})
    for ax, (title, models, columns) in zip(axes, layouts):
        right = step * (len(columns) - 1) + width / 2 + 0.1
        ax.plot([-0.9, right], [0, 0], color=INK, lw=4, solid_capstyle="round")
        ax.text(
            right,
            0.18,
            "copper plate: one balance, no grid",
            ha="right",
            va="bottom",
            fontsize=8,
            color=MUTED,
        )
        ax.plot(-1.6, 0, "s", ms=11, color=INK)
        edge(ax, (-1.6, 0), (-0.9, 0), INK, lw=1.5)
        ax.text(
            -1.6, 0.25, "upstream grid\n(prices)", ha="center", va="bottom", fontsize=8
        )
        for i, members in enumerate(columns):
            x = step * i
            top = -0.45
            bottom = top - 0.12 - gap * len(members)
            edge(ax, (x, 0), (x, top), INK, lw=1.2)
            if len(members) > 1:
                ax.add_patch(
                    FancyBboxPatch(
                        (x - width / 2 - 0.05, bottom),
                        width + 0.1,
                        top - bottom,
                        boxstyle="round,pad=0.02",
                        fc="#f2f2f2",
                        ec="none",
                        zorder=2,
                    )
                )
            for j, name in enumerate(members):
                y = top - 0.06 - gap * j - gap / 2
                device = models[name]
                color = {"Household": POWER, "PVPlant": PV, "Battery": GAS}.get(
                    type(device).__name__, HEAT
                )
                ax.add_patch(
                    FancyBboxPatch(
                        (x - width / 2, y - height / 2),
                        width,
                        height,
                        boxstyle="round,pad=0.02",
                        fc="white",
                        ec=color,
                        lw=2,
                        zorder=3,
                    )
                )
                ax.text(
                    x,
                    y + 0.08,
                    name,
                    ha="center",
                    va="center",
                    fontsize=8,
                    weight="bold",
                    zorder=4,
                )
                ax.text(
                    x,
                    y - 0.11,
                    describe(device),
                    ha="center",
                    va="center",
                    fontsize=6.5,
                    color=MUTED,
                    zorder=4,
                )
        deepest = max(len(m) for m in columns)
        ax.set_title(f"{title}: {len(models)} devices", pad=4)
        ax.set_xlim(-2.3, step * (most - 1) + width / 2 + 0.2)
        ax.set_ylim(-0.45 - 0.2 - gap * deepest, 0.9)
        ax.set_aspect("equal")
        ax.set_axis_off()
    save(fig, "feeder-topology.svg")


def house_columns(models):
    """One column per house with the devices of the same number (``pv_2`` at ``house_2``),
    then one column per remaining device."""
    houses = [n for n in models if n.startswith("house_")]
    columns = [
        [
            h,
            *(
                n
                for n in models
                if n != h and n.rsplit("_", 1)[-1] == h.rsplit("_", 1)[-1]
            ),
        ]
        for h in houses
    ]
    placed = {n for column in columns for n in column}
    return columns + [[n] for n in models if n not in placed]


def describe(device):
    kind = type(device).__name__
    p = device.params()
    if kind == "Household":
        return f"mean {sum(device.profile) / len(device.profile):.1f} kW"
    if kind == "PVPlant":
        return f"PV, {max(device.profile):g} kW peak"
    if kind == "Battery":
        return f"{p['capacity']:g} kWh, {p['p_max']:g} kW"
    if kind == "HeatPump":
        return f"{p['p_max']:g} kW, {p['capacity_kwh']:g} kWh"
    if kind == "Electrolyser":
        return f"{p['p_min']:g} … {p['p_max']:g} kW"
    if kind == "FlexibleLoad":
        return f"{p['energy_kwh']:g} kWh, ≤ {p['p_max']:g} kW"
    return kind


if __name__ == "__main__":
    ev_street_grid()
    oberrhein()
    coupled_net()
    feeder_topology()
