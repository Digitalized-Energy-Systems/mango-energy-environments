"""Device models of the feeder: the physics. They know nothing about agents or markets.

Sign convention: ``step`` returns the power a device feeds into the feeder in kW
(> 0 = generation or discharging, < 0 = consumption or charging). A device follows its
``setpoint`` (same convention) within its own limits; ``None`` means "no setpoint": the device
follows its default behaviour.

A new model subclasses :class:`Device` and overrides what it needs. To count towards an
unmet-demand KPI of the feeder, its ``state()`` reports the amount so far under the KPI's name
(``unmet_heat_kwh``, ``unmet_h2_kg`` or ``unmet_flex_kwh``).
"""

from __future__ import annotations

__all__ = [
    "Device",
    "PVPlant",
    "Household",
    "Generator",
    "Battery",
    "HeatPump",
    "Electrolyser",
    "FlexibleLoad",
]


class Device:
    """Base of all device models: no power, no cost, no parameters, no state.

    Set ``controllable = True`` if the device follows ``setpoint``.
    """

    controllable = False

    def __init__(self, name):
        self.name = name
        self.setpoint = 0.0

    def step(self, k, dt_h):
        """Power during interval *k*, which lasts *dt_h* hours."""
        return 0.0

    def forecast(self, k):
        """Expected power in interval *k*; only meaningful for devices that are not controllable."""
        return 0.0

    def cost(self, power, dt_h):
        """Cost in EUR of the interval just stepped, run at *power* for *dt_h* hours."""
        return 0.0

    def params(self):
        """Private parameters; only the agent of this device may read them."""
        return {}

    def state(self):
        """State of the device for the ``state`` observation, a dict; report unmet demand so
        far under ``unmet_heat_kwh``, ``unmet_h2_kg`` or ``unmet_flex_kwh``."""
        return {}

    def stored_kwh(self):
        """Energy in store, as the kWh of electricity it took to store it."""
        return 0.0


class PVPlant(Device):
    """Feeds in ``profile[k]`` kW in interval k."""

    def __init__(self, name, profile):
        super().__init__(name)
        self.profile = profile

    def step(self, k, dt_h):
        return self.profile[k]

    def forecast(self, k):
        return self.profile[k]


class Household(Device):
    """Consumes ``profile[k]`` kW (a positive number) in interval k."""

    def __init__(self, name, profile):
        super().__init__(name)
        self.profile = profile

    def step(self, k, dt_h):
        return -self.profile[k]

    def forecast(self, k):
        return -self.profile[k]


class Generator(Device):
    """Follows its setpoint within [p_min, p_max]; costs a * P^2 + b * P EUR per hour
    (P in kW, b in EUR/kWh, a in EUR/kW²h)."""

    controllable = True

    def __init__(self, name, p_max, b, a=0.0, p_min=0.0):
        super().__init__(name)
        self.p_min = p_min
        self.p_max = p_max
        self.a = a
        self.b = b

    def step(self, k, dt_h):
        return max(self.p_min, min(self.p_max, self.setpoint))

    def cost(self, power, dt_h):
        return (self.a * power**2 + self.b * power) * dt_h

    def params(self):
        return {"p_min": self.p_min, "p_max": self.p_max, "a": self.a, "b": self.b}


class Battery(Device):
    """Follows its setpoint (> 0 = discharge) within its power limit and its state of charge.

    ``capacity`` and ``soc`` in kWh, ``p_max`` in kW; ``wear`` is the cost in EUR per kWh
    charged or discharged.
    """

    controllable = True

    def __init__(self, name, capacity, p_max, soc=0.0, wear=0.0):
        super().__init__(name)
        self.capacity = capacity
        self.p_max = p_max
        self.soc = soc
        self.wear = wear

    def step(self, k, dt_h):
        power = max(-self.p_max, min(self.p_max, self.setpoint))
        power = min(power, self.soc / dt_h)
        power = max(power, (self.soc - self.capacity) / dt_h)
        self.soc -= power * dt_h
        return power

    def cost(self, power, dt_h):
        return self.wear * abs(power) * dt_h

    def params(self):
        return {"capacity": self.capacity, "p_max": self.p_max, "wear": self.wear}

    def state(self):
        return {"soc": self.soc}

    def stored_kwh(self):
        return self.soc


class HeatPump(Device):
    """A heat pump that heats a hot-water tank.

    It draws up to ``p_max`` kW (setpoint ``-p``: draw ``p``) and puts ``cop`` times as much
    heat into the tank. The tank holds up to ``capacity_kwh`` of heat, loses the fraction
    ``loss`` of it per hour, and serves ``heat_demand[k]`` kW of heat in interval k. Heat that
    the empty tank cannot serve is unmet and costs ``penalty`` EUR/kWh. Without a setpoint, a
    thermostat heats at full power from the moment the tank falls below the fraction ``low``
    of its capacity until it is full.
    """

    controllable = True

    def __init__(
        self,
        name,
        p_max,
        cop,
        capacity_kwh,
        heat_demand,
        heat_kwh=0.0,
        loss=0.01,
        low=0.25,
        penalty=1.0,
    ):
        super().__init__(name)
        self.setpoint = None
        self.p_max = p_max
        self.cop = cop
        self.capacity_kwh = capacity_kwh
        self.heat_demand = heat_demand
        self.heat_kwh = heat_kwh
        self.loss = loss
        self.low = low
        self.penalty = penalty
        self.heating = False
        self.shortfall = 0.0
        self.unmet_heat_kwh = 0.0

    def step(self, k, dt_h):
        if self.setpoint is None:
            self.heating = self.heating or self.heat_kwh < self.low * self.capacity_kwh
            draw = self.p_max if self.heating else 0.0
        else:
            draw = max(0.0, min(self.p_max, -self.setpoint))
        used = (self.heat_demand[k] + self.loss * self.heat_kwh) * dt_h
        draw = min(draw, (self.capacity_kwh - self.heat_kwh + used) / (self.cop * dt_h))
        heat = self.heat_kwh + self.cop * draw * dt_h - used
        self.shortfall = max(0.0, -heat)
        self.unmet_heat_kwh += self.shortfall
        self.heat_kwh = max(0.0, heat)
        self.heating = self.heating and self.heat_kwh < self.capacity_kwh - 1e-9
        return -draw

    def cost(self, power, dt_h):
        return self.penalty * self.shortfall

    def params(self):
        return {
            "p_max": self.p_max,
            "cop": self.cop,
            "capacity_kwh": self.capacity_kwh,
            "loss": self.loss,
            "heat_demand": list(self.heat_demand),
        }

    def state(self):
        return {"heat_kwh": self.heat_kwh, "unmet_heat_kwh": self.unmet_heat_kwh}

    def stored_kwh(self):
        return self.heat_kwh / self.cop


class Electrolyser(Device):
    """An electrolyser that fills a hydrogen storage.

    It is off or draws between ``p_min`` and ``p_max`` kW (a setpoint between 0 and ``-p_min``
    runs it at ``p_min``) and makes one kg of hydrogen from ``kwh_per_kg`` kWh. The storage holds
    up to ``storage_kg`` and serves ``h2_demand[k]`` kg/h in interval k. Hydrogen that the empty
    storage cannot serve is unmet and costs ``penalty`` EUR/kg. Without a setpoint it follows the
    demand: it makes in each interval what is used in it.
    """

    controllable = True

    def __init__(
        self,
        name,
        p_min,
        p_max,
        kwh_per_kg,
        storage_kg,
        h2_demand,
        h2_kg=0.0,
        penalty=10.0,
    ):
        super().__init__(name)
        self.setpoint = None
        self.p_min = p_min
        self.p_max = p_max
        self.kwh_per_kg = kwh_per_kg
        self.storage_kg = storage_kg
        self.h2_demand = h2_demand
        self.h2_kg = h2_kg
        self.penalty = penalty
        self.shortfall = 0.0
        self.unmet_h2_kg = 0.0

    def step(self, k, dt_h):
        used = self.h2_demand[k] * dt_h
        wanted = (
            used * self.kwh_per_kg / dt_h if self.setpoint is None else -self.setpoint
        )
        room = (self.storage_kg - self.h2_kg + used) * self.kwh_per_kg / dt_h
        draw = min(self.p_max, max(self.p_min, wanted), room) if wanted > 0 else 0.0
        if draw < self.p_min:
            draw = 0.0  # the storage has no room for its minimum load
        h2 = self.h2_kg + draw * dt_h / self.kwh_per_kg - used
        self.shortfall = max(0.0, -h2)
        self.unmet_h2_kg += self.shortfall
        self.h2_kg = max(0.0, h2)
        return -draw

    def cost(self, power, dt_h):
        return self.penalty * self.shortfall

    def params(self):
        return {
            "p_min": self.p_min,
            "p_max": self.p_max,
            "kwh_per_kg": self.kwh_per_kg,
            "storage_kg": self.storage_kg,
            "h2_demand": list(self.h2_demand),
        }

    def state(self):
        return {"h2_kg": self.h2_kg, "unmet_h2_kg": self.unmet_h2_kg}

    def stored_kwh(self):
        return self.h2_kg * self.kwh_per_kg


class FlexibleLoad(Device):
    """An industrial job that needs ``energy_kwh`` between interval ``start`` and interval
    ``deadline`` (both included), at most ``p_max`` kW.

    Energy still missing after interval ``deadline`` is unmet and costs ``penalty`` EUR/kWh.
    Without a setpoint the job runs as early as possible at full power.
    """

    controllable = True

    def __init__(self, name, energy_kwh, p_max, start, deadline, penalty=1.0):
        super().__init__(name)
        self.setpoint = None
        self.energy_kwh = energy_kwh
        self.p_max = p_max
        self.start = start
        self.deadline = deadline
        self.penalty = penalty
        self.remaining_kwh = energy_kwh
        self.shortfall = 0.0
        self.unmet_flex_kwh = 0.0

    def step(self, k, dt_h):
        wanted = self.p_max if self.setpoint is None else -self.setpoint
        draw = 0.0
        if self.start <= k <= self.deadline:
            draw = max(0.0, min(self.p_max, wanted, self.remaining_kwh / dt_h))
        self.remaining_kwh -= draw * dt_h
        self.shortfall = self.remaining_kwh if k == self.deadline else 0.0
        self.unmet_flex_kwh += self.shortfall
        return -draw

    def cost(self, power, dt_h):
        return self.penalty * self.shortfall

    def params(self):
        return {
            "energy_kwh": self.energy_kwh,
            "p_max": self.p_max,
            "start": self.start,
            "deadline": self.deadline,
        }

    def state(self):
        return {
            "remaining_kwh": self.remaining_kwh,
            "unmet_flex_kwh": self.unmet_flex_kwh,
        }
