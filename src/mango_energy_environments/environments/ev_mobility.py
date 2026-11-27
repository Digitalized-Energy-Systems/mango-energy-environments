"""EVs on the move: an EV fleet, charging sites and stationary batteries in mango's ``Area2D``.

Sites are places with charging points and their own load and PV; the feeder net is the sum of the
site nets. EVs drive between sites in a straight line, which costs time and energy, and charge or
feed back only where they are parked. Their owners' trips run on the environment's agenda.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from types import SimpleNamespace

from mango.simulation.environment import Area2D, Position2D, distance

from ..contract import EnvInfo, Kind, Quantity
from .interval import IntervalBehavior, interval_vocabulary

__all__ = ["EV", "EVFleetBehavior", "Site", "StationaryBattery", "Trip"]

_OBSERVATIONS, _ACTIONS, _PUBLIC = interval_vocabulary("kW", "EUR/kWh")

# household load shape, one factor per hour of the day
_LOAD_SHAPE = [
    0.50, 0.45, 0.40, 0.40, 0.45, 0.60, 0.90, 1.30, 1.20, 0.90, 0.80, 0.80,
    0.90, 0.80, 0.75, 0.80, 0.95, 1.30, 1.70, 1.80, 1.60, 1.30, 1.00, 0.70,
]  # fmt: skip


@dataclass(frozen=True)
class Site:
    """A place with charging points and its own load and PV, e.g. a car park next to a building.

    Parameters
    ----------
    name:
        Device name, also the agent id of a site agent.
    x_m, y_m:
        Position in the area.
    points:
        Charging points: how many EVs the site supplies at the same time.
    point_kw:
        Largest charging or feed-in power per point.
    load_kw, pv_kw:
        Consumption and PV feed-in per interval (both ≥ 0); empty for none.
    """

    name: str
    x_m: float
    y_m: float
    points: int = 1
    point_kw: float = 11.0
    load_kw: Sequence[float] = ()
    pv_kw: Sequence[float] = ()


@dataclass(frozen=True)
class Trip:
    """A trip of the EV's owner: it leaves its home site at the start of interval *depart* and is
    back there at the start of interval *back*.

    Parameters
    ----------
    depart, back:
        Intervals.
    km:
        Length; the trip uses ``km * kwh_per_km`` of the EV's charge.
    need_kwh:
        State of charge the owner needs at departure; ``None``: the trip's energy.
    """

    depart: int
    back: int
    km: float
    need_kwh: float | None = None


@dataclass(frozen=True)
class EV:
    """An electric vehicle.

    Parameters
    ----------
    name:
        Device name, also the agent id of its agent.
    home:
        Site where it starts and where its trips start and end.
    capacity_kwh, soc_kwh:
        Battery capacity and initial state of charge.
    p_max_kw:
        Largest charging (and, with *v2g*, feed-in) power.
    v2g:
        Whether it can feed back.
    kwh_per_km:
        Energy it uses for driving.
    speed_m_s:
        Speed when driving between sites.
    trips:
        Its owner's trips, sorted and not overlapping.
    wear_eur_per_kwh:
        Cost of the energy charged or fed back (the run's ``cost``).
    """

    name: str
    home: str
    capacity_kwh: float = 40.0
    soc_kwh: float = 20.0
    p_max_kw: float = 7.0
    v2g: bool = False
    kwh_per_km: float = 0.18
    speed_m_s: float = 6.0
    trips: Sequence[Trip] = ()
    wear_eur_per_kwh: float = 0.0


@dataclass(frozen=True)
class StationaryBattery:
    """A battery that stays at one site.

    Parameters
    ----------
    name:
        Device name, also the agent id of its agent.
    site:
        Site it is connected to.
    capacity_kwh, p_max_kw, soc_kwh:
        Capacity, largest charging or discharging power, initial state of charge.
    wear_eur_per_kwh:
        Cost of the energy charged or discharged (the run's ``cost``).
    """

    name: str
    site: str
    capacity_kwh: float
    p_max_kw: float
    soc_kwh: float = 0.0
    wear_eur_per_kwh: float = 0.0


class EVFleetBehavior(IntervalBehavior):
    """EVs that drive between charging sites, on mango's ``Area2D`` space.

    Every site, EV and stationary battery is a device: bind an agent with
    ``world.register(agent, suggested_aid=name, device=name)``. :attr:`space` holds the
    positions, keyed by device name; pass it to the world
    (``DefaultEnvironment(space=behavior.space, behavior=behavior)``) to use mango's
    ``agents_within`` and ``distance`` on the agents. The environment also runs without it.

    The record of a run (:class:`IntervalBehavior`): ``power`` per device and interval (a site's
    power is its local net), ``net`` (the feeder: sum of the site nets) and ``cost`` (wear).

    Parameters
    ----------
    sites, evs, batteries:
        The world; names are unique over all three.
    dt_h:
        Length of one interval in hours.
    steps:
        Number of intervals.
    prices:
        One price per interval in EUR/kWh, or ``None``.
    """

    info = EnvInfo(
        title="EV fleet",
        summary=(
            "An EV fleet drives between charging sites in mango's Area2D space. Every site has "
            "charging points and its own load and PV; the feeder net is the sum of the site nets. "
            "An EV helps only where it is, and driving there costs time and energy."
        ),
        backend="Pure Python on mango's Area2D (no solver)",
        requires="Nothing beyond mango-agents",
        time=(
            "Intervals of dt_h hours (scenario: 15 min, one day). Interval k is settled when "
            "the clock reaches (k + 1) · dt_s, with the setpoints and drive targets in force "
            "then. Trips depart and return at the start of an interval."
        ),
        conventions=(
            "Power > 0 = feed-in (PV, discharging, V2G), < 0 = consumption or charging; kW, kWh. "
            "Positions in m."
        ),
        kinds={
            "ev": Kind(
                "An electric vehicle. It charges or feeds back only while parked at a site with "
                "a free point. Until an agent sets a setpoint, it charges at full power until "
                "full (first come, first served).",
                {
                    "power": Quantity(
                        "kW",
                        "Average power at its site in the last settled interval, < 0 = charging, "
                        "> 0 = feeding back; 0 while driving or away (``None`` before the first).",
                    ),
                    "params": Quantity(
                        "-",
                        "Dict: ``capacity`` (kWh), ``p_max`` (kW), ``wear`` (EUR/kWh), ``v2g``, "
                        "``kwh_per_km``, ``speed_m_s``, ``home`` (its home site).",
                    ),
                    "state": Quantity(
                        "-",
                        "Dict: ``soc`` (kWh), ``site`` where it is parked (``None`` while "
                        "driving or away), ``target`` it drives to, ``away_until`` (interval in "
                        "which it is back from its trip, ``None`` if not away).",
                    ),
                    "position_m": Quantity(
                        "m", "Position (x, y); (inf, inf) while away on a trip."
                    ),
                    "distance_m": Quantity(
                        "m", "Straight-line distance to every site (dict)."
                    ),
                    "travel_h": Quantity(
                        "h", "Driving time to every site at its speed (dict)."
                    ),
                    "trips": Quantity(
                        "-",
                        "Trips not over yet (list of dicts: ``depart``, ``back`` (intervals), "
                        "``km``, ``need_kwh``).",
                    ),
                },
                {
                    "regulate": Quantity(
                        "kW",
                        "Setpoint from now on, < 0 = charge, > 0 = feed back (V2G only); "
                        "applies while parked with a free point. The EV keeps to its limits.",
                    ),
                    "schedule": _ACTIONS["schedule"],
                    "drive_to": Quantity(
                        "-",
                        "Name of the site to drive to. The EV leaves its site at once and parks "
                        "on arrival; not while away on a trip.",
                    ),
                },
            ),
            "site": Kind(
                "A place with charging points, its own load and PV.",
                {
                    "power": Quantity(
                        "kW",
                        "Local net of the last settled interval: PV − load + EVs and batteries "
                        "here, > 0 = surplus (``None`` before the first).",
                    ),
                    "params": Quantity(
                        "-", "Dict: ``x_m``, ``y_m``, ``points``, ``point_kw``."
                    ),
                    "load_kw": Quantity(
                        "kW", "Load forecast from the current interval on (list)."
                    ),
                    "pv_kw": Quantity(
                        "kW", "PV forecast from the current interval on (list)."
                    ),
                    "free_points": Quantity(
                        "1", "Points no EV used in the last settled interval."
                    ),
                    "evs": Quantity(
                        "-",
                        "EVs parked here in arrival order: the first-come-first-served "
                        "queue (list).",
                    ),
                },
            ),
            "battery": Kind(
                "A stationary battery at a site. Idle until an agent sets a setpoint.",
                {
                    "power": _OBSERVATIONS["power"],
                    "params": Quantity(
                        "-",
                        "Dict: ``capacity`` (kWh), ``p_max`` (kW), ``wear`` (EUR/kWh), "
                        "``site``.",
                    ),
                    "state": Quantity("-", "Dict: ``soc`` (kWh)."),
                },
                _ACTIONS,
            ),
        },
        kpis={
            "peak_import_kw": Quantity(
                "kW", "Largest import of the feeder (−net).", better="lower"
            ),
            "import_kwh": Quantity(
                "kWh", "Energy the feeder imported.", better="lower"
            ),
            "local_imbalance_kwh": Quantity(
                "kWh",
                "Energy the sites exchanged with the feeder, Σ |site net| · dt: moving energy "
                "between sites lowers it, the feeder net does not see it.",
                better="lower",
            ),
            "driven_m": Quantity(
                "m",
                "Distance the EVs drove between sites (trips not included).",
                better="lower",
            ),
            "driving_kwh": Quantity(
                "kWh", "Energy the EVs used to drive between sites.", better="lower"
            ),
            "unmet_kwh": Quantity(
                "kWh",
                "Charge missing at trip departures (need − state of charge), plus the whole "
                "need of missed trips.",
                better="lower",
            ),
            "missed_trips": Quantity(
                "1",
                "Trips that could not depart because the EV was not parked at home.",
                better="lower",
            ),
        },
        assumptions=(
            "EVs drive in a straight line at their speed (Area2D.move_toward). A street grid "
            "makes the way longer: scale speed_m_s and kwh_per_km for that.",
            "A site supplies at most `points` EVs at a time. In every interval the EVs parked "
            "there that want power get the points in arrival order; the others wait.",
            "An EV that arrives during an interval charges for the rest of it. An EV with an "
            "empty battery stops where it is.",
            "Trips start and end at the EV's home site; a trip departs only if the EV is "
            "parked there at its start, otherwise it is missed. While away, the EV is outside "
            "the area, infinitely far from every site.",
            "Charging is lossless. The feeder is a copper plate: no line limits.",
        ),
        public={
            **_PUBLIC,
            "sites": Quantity(
                "-",
                "Every site: name → dict with ``x_m``, ``y_m``, ``points``, ``point_kw``, "
                "``free_points`` and ``net`` (its local net of the last settled interval).",
            ),
        },
    )

    def __init__(
        self,
        sites: Sequence[Site],
        evs: Sequence[EV],
        batteries: Sequence[StationaryBattery] = (),
        dt_h: float = 0.25,
        steps: int = 96,
        prices: Sequence[float] | None = None,
    ) -> None:
        self.sites = {s.name: s for s in sites}
        self.evs = {e.name: e for e in evs}
        self.batteries = {b.name: b for b in batteries}
        devices = {
            **dict.fromkeys(self.sites, "site"),
            **dict.fromkeys(self.evs, "ev"),
            **dict.fromkeys(self.batteries, "battery"),
        }
        if len(devices) != len(sites) + len(evs) + len(batteries):
            raise ValueError("names of sites, EVs and batteries must be unique")
        super().__init__(devices, dt_h, steps, prices)
        for name, site in [
            *((e.name, e.home) for e in evs),
            *((b.name, b.site) for b in batteries),
        ]:
            if site not in self.sites:
                raise ValueError(
                    f"{name}: no site {site!r}; sites: {', '.join(self.sites)}"
                )
        for e in evs:
            back = 0
            for t in e.trips:
                if not back <= t.depart < t.back:
                    raise ValueError(
                        f"{e.name}: trips must be sorted with depart < back: {t}"
                    )
                back = t.back
        self.load = {s.name: self._profile(s.name, s.load_kw) for s in sites}
        self.pv = {s.name: self._profile(s.name, s.pv_kw) for s in sites}

        self.space = Area2D(max(s.x_m for s in sites), max(s.y_m for s in sites))
        self._where = {s.name: Position2D(s.x_m, s.y_m) for s in sites}
        # Area2D keys positions by agent.aid; stand-ins keep the devices that have no agent placed
        self._handle = {name: SimpleNamespace(aid=name) for name in devices}
        for name, at in [
            *((s, s) for s in self.sites),
            *((e.name, e.home) for e in evs),
            *((b.name, b.site) for b in batteries),
        ]:
            self.space.move(self._handle[name], self._where[at])

        self.soc = {x.name: float(x.soc_kwh) for x in [*evs, *batteries]}
        self.site_of: dict[str, str | None] = {e.name: e.home for e in evs}
        self.target: dict[str, str | None] = dict.fromkeys(self.evs)
        self.away_until: dict[str, int | None] = dict.fromkeys(self.evs)
        self.queue = {s: [e.name for e in evs if e.home == s] for s in self.sites}
        self.free_points = {s.name: s.points for s in sites}
        self.driven_m = dict.fromkeys(self.evs, 0.0)
        self.unmet_kwh = 0.0
        self.missed_trips = 0
        self._params = {
            **{
                s.name: {
                    "x_m": s.x_m,
                    "y_m": s.y_m,
                    "points": s.points,
                    "point_kw": s.point_kw,
                }
                for s in sites
            },
            **{
                e.name: {
                    "capacity": e.capacity_kwh,
                    "p_max": e.p_max_kw,
                    "wear": e.wear_eur_per_kwh,
                    "v2g": e.v2g,
                    "kwh_per_km": e.kwh_per_km,
                    "speed_m_s": e.speed_m_s,
                    "home": e.home,
                }
                for e in evs
            },
            **{
                b.name: {
                    "capacity": b.capacity_kwh,
                    "p_max": b.p_max_kw,
                    "wear": b.wear_eur_per_kwh,
                    "site": b.site,
                }
                for b in batteries
            },
        }
        self._begin(0)

    @classmethod
    def street_grid(
        cls,
        evs: int = 6,
        points: tuple[int, int, int] = (2, 1, 1),
        battery_kwh: float = 0.0,
        speed_m_s: float = 6.0,
        dt_h: float = 0.25,
        seed: int = 0,
    ) -> EVFleetBehavior:
        """Three charging sites on a 5 km street grid, one day.

        ``flats`` (an apartment block: evening peak, 8 kW PV), ``office`` (daytime load, 30 kW
        PV) and ``market`` (daytime load, 10 kW PV). EV ``ev_i`` (40 kWh, 7 kW, V2G) lives at
        site ``i % 3`` and is full at midnight. Its owner commutes (70 %) or runs an errand
        around noon, takes an evening trip with 24 kWh needed at departure (50 %), and wants
        32 kWh at midnight for tomorrow: a trip that departs at the end of the day. The price is
        0.30 EUR/kWh, lower around noon and higher in the evening.

        Parameters
        ----------
        evs:
            Number of EVs. The EVs do not depend on the number: ``evs=7`` has the six EVs of
            ``evs=6`` and one more.
        points:
            Charging points at flats, office and market.
        battery_kwh:
            Capacity of a stationary battery (7 kW, full) at flats, ``0`` for none.
            ``street_grid(7)`` and ``street_grid(6, battery_kwh=40)`` add the same capacity,
            once mobile and once stationary.
        speed_m_s:
            Speed of every EV (6 m/s ≈ 22 km/h in town).
        dt_h:
            Length of one interval in hours.
        seed:
            Seed of the trips.
        """
        steps = round(24 / dt_h)
        hours = [(k + 0.5) * dt_h for k in range(steps)]

        def pv(peak):
            return [max(0.0, peak * math.sin(math.pi * (h - 6) / 12)) for h in hours]

        def daytime(night, day):
            return [day if 8 <= h < 18 else night for h in hours]

        flats_load = [12 * _LOAD_SHAPE[int(h)] for h in hours]
        sites = [
            Site("flats", 1250, 1165, points[0], 11.0, flats_load, pv(8)),
            Site("office", 3750, 2335, points[1], 11.0, daytime(2, 10), pv(30)),
            Site("market", 5000, 0, points[2], 11.0, daytime(1, 6), pv(10)),
        ]
        rng = random.Random(seed)

        def trip(earliest_h, latest_h, hours_range, km_range, need_kwh=None):
            depart_h = rng.uniform(earliest_h, latest_h)
            back_h = depart_h + rng.uniform(*hours_range)
            km = round(rng.uniform(*km_range), 1)
            return Trip(round(depart_h / dt_h), round(back_h / dt_h), km, need_kwh)

        fleet = []
        for i in range(evs):
            commuter = rng.random() < 0.7
            trips = [
                trip(6.5, 8.5, (8, 10), (30, 80))
                if commuter
                else trip(9.5, 12, (1, 2), (5, 15))
            ]
            if rng.random() < 0.5:
                trips.append(trip(19, 20.5, (1, 2), (5, 15), need_kwh=24.0))
            trips.append(Trip(steps, steps + 1, 0.0, need_kwh=32.0))
            home = sites[i % 3].name
            fleet.append(
                EV(
                    f"ev_{i}",
                    home,
                    soc_kwh=40.0,
                    v2g=True,
                    speed_m_s=speed_m_s,
                    trips=trips,
                )
            )

        batteries = (
            [StationaryBattery("battery", "flats", battery_kwh, 7.0, battery_kwh)]
            if battery_kwh
            else []
        )
        hourly = [0.30] * 24
        hourly[11:14] = [0.20, 0.18, 0.21]
        hourly[18:21] = [0.40, 0.42, 0.38]
        return cls(
            sites, fleet, batteries, dt_h, steps, [hourly[int(h)] for h in hours]
        )

    def kpis(self) -> dict[str, float]:
        imports = [max(0.0, -n) for n in self.net]
        kpis = {
            "peak_import_kw": max(imports, default=0.0),
            "import_kwh": sum(imports) * self.dt_h,
            "local_imbalance_kwh": sum(
                abs(p) for s in self.sites for p in self.power[s]
            )
            * self.dt_h,
            "driven_m": sum(self.driven_m.values()),
            "driving_kwh": sum(
                m / 1000 * self.evs[n].kwh_per_km for n, m in self.driven_m.items()
            ),
            "unmet_kwh": self.unmet_kwh,
            "missed_trips": self.missed_trips,
        }
        return {name: float(value) for name, value in kpis.items()}

    def _profile(self, site: str, values: Sequence[float]) -> list[float]:
        profile = [float(v) for v in values] or [0.0] * self.steps
        if len(profile) != self.steps:
            raise ValueError(
                f"{site}: {len(profile)} profile values for {self.steps} intervals"
            )
        return profile

    def _park(self, ev: str, site: str) -> None:
        self.site_of[ev] = site
        self.queue[site].append(ev)

    def _leave(self, ev: str) -> None:
        self.queue[self.site_of[ev]].remove(ev)
        self.site_of[ev] = None

    def _begin(self, k: int) -> None:
        """Trips return and depart at the start of interval *k*."""
        for name, ev in self.evs.items():
            if self.away_until[name] == k:
                self.away_until[name] = None
                self._park(name, ev.home)
                self.space.move(self._handle[name], self._where[ev.home])
            for trip in ev.trips:
                if trip.depart != k:
                    continue
                need = (
                    trip.km * ev.kwh_per_km if trip.need_kwh is None else trip.need_kwh
                )
                if self.site_of[name] != ev.home:
                    self.missed_trips += 1
                    self.unmet_kwh += need
                    continue
                self.unmet_kwh += max(0.0, need - self.soc[name])
                self.soc[name] = max(0.0, self.soc[name] - trip.km * ev.kwh_per_km)
                self._leave(name)
                self.away_until[name] = trip.back
                # infinitely far: agents_within no longer finds it
                self.space.move(self._handle[name], Position2D(math.inf, math.inf))

    def _act(self, device: str, action: str, value) -> None:
        if value not in self.sites:
            raise ValueError(f"no site {value!r}; sites: {', '.join(self.sites)}")
        if self.away_until[device] is not None:
            raise ValueError(
                f"{device} is away on a trip until interval {self.away_until[device]}"
            )
        if self.site_of[device] == value:
            return
        if self.site_of[device] is not None:
            self._leave(device)
        self.target[device] = value

    def _drive(self, name: str, ev: EV) -> float:
        """Move *name* toward its target for one interval; return the hours it is parked after."""
        handle, goal = self._handle[name], self._where[self.target[name]]
        left = distance(self.space.location(handle), goal)
        reach = min(left, ev.speed_m_s * self.dt_s)
        if ev.kwh_per_km:
            reach = min(reach, self.soc[name] / ev.kwh_per_km * 1000)
        self.space.move_toward(handle, goal, reach)
        self.driven_m[name] += reach
        self.soc[name] = max(0.0, self.soc[name] - reach / 1000 * ev.kwh_per_km)
        if reach < left:
            return 0.0
        self._park(name, self.target[name])
        self.target[name] = None
        return self.dt_h - reach / ev.speed_m_s / 3600

    def _limit(
        self,
        name: str,
        setpoint: float,
        p_max: float,
        feed_in: bool,
        capacity: float,
        hours: float,
    ) -> float:
        """Power within the limits for *hours*; updates the state of charge."""
        if hours <= 0:
            return 0.0
        p = max(-p_max, min(p_max if feed_in else 0.0, setpoint))
        p = max(-(capacity - self.soc[name]) / hours, min(self.soc[name] / hours, p))
        if abs(p) < 1e-9:
            return 0.0
        self.soc[name] -= p * hours
        return p

    def _settle(self, environment, k: int) -> tuple[dict[str, float], float, float]:
        hours = {
            name: self._drive(name, ev)
            if self.target[name]
            else (self.dt_h if self.site_of[name] else 0.0)
            for name, ev in self.evs.items()
        }
        power = dict.fromkeys(self.evs, 0.0)
        for name, b in self.batteries.items():
            power[name] = self._limit(
                name,
                self.setpoints[name] or 0.0,
                b.p_max_kw,
                True,
                b.capacity_kwh,
                self.dt_h,
            )
        for site_name, site in self.sites.items():
            free = site.points
            for name in self.queue[site_name]:
                ev = self.evs[name]
                if not free:
                    break
                setpoint = self.setpoints[name]
                p = self._limit(
                    name,
                    -ev.p_max_kw if setpoint is None else setpoint,
                    min(ev.p_max_kw, site.point_kw),
                    ev.v2g,
                    ev.capacity_kwh,
                    hours[name],
                )
                if p:
                    free -= 1
                power[name] = p * hours[name] / self.dt_h
            self.free_points[site_name] = free
            here = [
                *self.queue[site_name],
                *(b for b in self.batteries if self.batteries[b].site == site_name),
            ]
            power[site_name] = (
                self.pv[site_name][k]
                - self.load[site_name][k]
                + sum(power[n] for n in here)
            )
        cost = sum(
            self._params[name]["wear"] * abs(power[name]) * self.dt_h
            for name in [*self.evs, *self.batteries]
        )
        self._begin(k + 1)
        return power, sum(power[s] for s in self.sites), cost

    def _observe(self, device: str | None, name: str):
        k = self.k
        if name == "residual":
            return [
                sum(self.load[s][t] - self.pv[s][t] for s in self.sites)
                for t in range(k, self.steps)
            ]
        if name == "sites":
            return {
                s: {
                    **self._params[s],
                    "free_points": self.free_points[s],
                    "net": self.power[s][-1] if self.power[s] else None,
                }
                for s in self.sites
            }
        if name == "params":
            return dict(self._params[device])
        if name == "state":
            if device in self.batteries:
                return {"soc": self.soc[device]}
            return {
                "soc": self.soc[device],
                "site": self.site_of[device],
                "target": self.target[device],
                "away_until": self.away_until[device],
            }
        if name == "load_kw":
            return self.load[device][k:]
        if name == "pv_kw":
            return self.pv[device][k:]
        if name == "free_points":
            return self.free_points[device]
        if name == "evs":
            return list(self.queue[device])
        here = self.space.location(self._handle[device])
        if name == "position_m":
            return (here.x, here.y)
        distances = {s: distance(here, at) for s, at in self._where.items()}
        if name == "distance_m":
            return distances
        if name == "travel_h":
            speed = self.evs[device].speed_m_s
            return {s: d / speed / 3600 for s, d in distances.items()}
        ev = self.evs[device]
        return [
            {
                "depart": t.depart,
                "back": t.back,
                "km": t.km,
                "need_kwh": t.km * ev.kwh_per_km if t.need_kwh is None else t.need_kwh,
            }
            for t in ev.trips
            if t.back > k
        ]
