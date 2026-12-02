"""Multi-energy system restoration environment."""

from __future__ import annotations

import bisect
import logging
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mango.agent.core import State
from mango.express.topology import Topology
from mango.simulation.environment import Environment
from mango.util.clock import Clock
from monee.model.child import ExtHydrGrid, ExtPowerGrid
from monee.solver.core import find_ignored_nodes

from mango_energy_environments.base.monee import (
    calc_general_resilience_performance,
    connected_components,
    create_physics_stepper,
)
from mango_energy_environments.contract import (
    EnergyBehavior,
    Entity,
    EnvInfo,
    Kind,
    Quantity,
)

logger = logging.getLogger(__name__)

# Stepper.step requires dt_h > 0; quasi-static solves (agent-action re-solves
# with no elapsed sim time) use this floor, which is far below any timescale
# the temporal extensions integrate over.
_MIN_DT_H = 1e-9

# mango steps only to registered clock wakeups and calls on_step before it
# advances the clock: a wakeup at t ends a step at t, a second one just after it
# guarantees a step that starts at t, where the behavior then acts.
_WAKE_EPS_S = 1e-6

__all__ = [
    "Failure",
    "BranchFailureEvent",
    "NodeFailureEvent",
    "CustomFailureEvent",
    "RestorationEnvironmentBehavior",
    "schedule_failure",
    "apply_failures",
    "on_branch_failure",
    "on_node_failure",
    "on_custom_failure",
    "create_branch_aid",
    "topology_based_on_grid",
    "topology_based_on_grid_groups",
    "topology_based_on_sector_grid",
]


@dataclass
class Failure:
    """A failure of branches and nodes of a monee network, or a custom change to it.

    Parameters
    ----------
    delay_s:
        Seconds until the failure triggers, ``>= 0``. The restoration environment counts them
        from :meth:`~RestorationEnvironmentBehavior.schedule_failure` (and raises
        :class:`ValueError` for a negative one), the multi-energy environment from the start
        of the run, failing in the interval that contains the time.
    branch_ids:
        Branches to switch off: monee branch ids (``(from_node, to_node, key)`` tuples); the
        multi-energy environment also takes component names. Events carry the monee id.
    node_ids:
        Nodes to switch off, with every branch at them: monee node ids (ints); the
        multi-energy environment also takes node names. Events carry the monee id.
    custom:
        Optional callable ``(net) -> None`` applied to the monee network on failure.
    custom_id:
        Identifier emitted with the :class:`CustomFailureEvent`; may be any value.
    """

    delay_s: float
    branch_ids: list[tuple] = field(default_factory=list)
    node_ids: list[int] = field(default_factory=list)
    custom: Callable | None = None
    custom_id: Any = None


@dataclass(frozen=True)
class BranchFailureEvent:
    """Broadcast globally when a branch is deactivated by a failure."""

    branch_id: tuple


@dataclass(frozen=True)
class NodeFailureEvent:
    """Broadcast globally when a node is deactivated by a failure."""

    node_id: int


@dataclass(frozen=True)
class CustomFailureEvent:
    """Broadcast globally when a custom failure function fires."""

    custom_id: Any


_REGULATION = Quantity(
    "1",
    "Setpoint as a fraction of the component's rating (monee ``regulation``).",
    0.0,
    1.0,
)
_REGULATION_IF_MODELLED = Quantity(
    "1",
    _REGULATION.doc
    + " Only for nodes or branches whose monee model has ``regulation``, "
    "such as a CHP control node, P2G/G2P or a heat exchanger.",
    0.0,
    1.0,
)
_MONEE_VALUES = (
    "every other value of the component's monee model, unit in the name suffix "
    "(``_mw``, ``_kgs``, ``_pu``, ``_k``, ...); see the monee component reference."
)


class RestorationEnvironmentBehavior(EnergyBehavior):
    """Mango environment behavior for multi-energy restoration scenarios.

    Integrates a monee :class:`~monee.model.network.Network` into a mango
    :class:`~mango.simulation.world.SimulationWorld`.  On each simulation step
    the behavior:

    1. Checks for scheduled failures that have become due and applies them.
    2. Advances the physics (via a persistent :class:`monee.Stepper <monee.simulation.stepper.Stepper>`) when the
       network state is dirty and the cooldown has passed, or the periodic physics interval
       has elapsed.

    Agents bind to a node, child or branch (``install(agent, id=..., type=...)``)
    and use :meth:`observe` and :meth:`act`.

    Every solve is a ``stepper.step(dt_h)`` on the live net, so inter-step
    state (gas linepack, lumped thermal capacitance, storage SoC) carries
    between solves via monee's ``StepState``. Two knobs decouple the physical
    timeline from the agent-communication clock (which stays in discrete-event
    seconds dominated by ~20 ms message delays):

    - ``physics_time_scale``: physical seconds per simulated second. The
      integration interval of a solve is ``elapsed_sim_s * scale / 3600``
      hours, so a 30 s agent run can span a multi-hour physical horizon.
    - ``physics_interval_s``: periodic re-solve cadence in simulated seconds.
      Without it physics only advances when an agent action or failure marks
      the net dirty — fine quasi-statically, but temporal dynamics (linepack
      depletion, thermal cooling) must keep integrating even while agents are
      quiet.

    Parameters
    ----------
    net:
        The monee network to simulate; mutated in place by actions and failures.
    on_branch_failure:
        Called with ``(branch_id,)`` after each branch failure is applied, before the solve.
    on_node_failure:
        Called with ``(node_id,)`` after each node failure is applied, before the solve.
    on_custom_failure:
        Called with ``(custom_id,)`` after each custom failure is applied, before the solve.
    energy_flow_cooldown_s:
        Minimum simulated time between two action-triggered solves. The behavior wakes
        the clock to solve an action at the latest of its own time, the end of the running
        step and the last solve plus this cooldown. Stepping event by event, observations
        lag an action by at most this long; fixed steps ignore wakeups, so the solve waits
        for the next step start, up to one step later.
    energy_flow_max_acts:
        Solve after this many setpoint actions even inside the cooldown
        (``0`` disables; ``switch`` does not count).
    physics_time_scale:
        Physical seconds represented by one simulated second (default 1.0).
    physics_interval_s:
        Re-solve the physics at least every this many simulated seconds,
        dirty or not (default ``None`` = event-driven solves only).
    physics_solve_time_limit_s:
        Per-solve wall-clock cap forwarded to the stepper's solver backend
        (applied on the gurobipy backend, i.e. nets with an ``islanding_config``).
    solver:
        monee solver for nets without an ``islanding_config`` (those always solve on
        Gurobi); it must fit the net's formulation: ``"gurobi"`` (default) for mixed-integer
        ones such as MISOCP, ``None`` (Ipopt) for monee's default nonlinear formulation,
        which the bundled benchmark nets use.
    """

    info = EnvInfo(
        title="Multi-energy restoration (monee)",
        summary=(
            "Restoration of a coupled power, gas and heat network after failures; agents "
            "regulate units, set reactive power or pressure and switch branches."
        ),
        backend="monee (persistent ``monee.Stepper``)",
        requires=(
            'Gurobi (``gurobipy`` with a licence) for the default ``solver="gurobi"``, '
            "which mixed-integer formulations such as MISOCP need. Nets on monee's default "
            "nonlinear formulation, like the bundled benchmarks, solve with ``solver=None`` "
            "(Ipopt, nothing extra)."
        ),
        time=(
            "Simulated seconds on mango's clock. A solve integrates "
            "``elapsed_s * physics_time_scale / 3600`` h; solves run after actions (at most "
            "``energy_flow_cooldown_s`` later stepping event by event, at a step start with "
            "fixed steps), at each failure and every "
            "``physics_interval_s``. A failure fires, and its event reaches agents, at its "
            "trigger time, or at the start of the next step if that time falls inside the "
            "running step. Observations show the last successful solve; "
            "``flush_energy_flow()`` forces one."
        ),
        conventions=(
            "monee load convention: positive = consumption, negative = generation. "
            "Agent ids: ``node.tid``, ``child.tid``, ``create_branch_aid(branch.id)``."
        ),
        kinds={
            "node": Kind(
                "A network node (bus, junction, CHP control node).",
                {
                    "vm_pu": Quantity("pu", "Voltage magnitude (power nodes)."),
                    "pressure_pu": Quantity("pu", "Pressure (gas and heat nodes)."),
                    "t_k": Quantity("K", "Temperature (gas and heat nodes)."),
                },
                {"regulate": _REGULATION_IF_MODELLED},
                passthrough=_MONEE_VALUES,
            ),
            "child": Kind(
                "A unit at a node (load, generator, source, sink, external grid). "
                "Its observation also contains the node's values; on equal names the "
                "child's value wins (e.g. ``p_mw`` is the unit's, not the bus's).",
                {
                    "regulation": _REGULATION,
                    "p_mw": Quantity(
                        "MW",
                        "Active power of an electric unit: the solved value for an external "
                        "grid or grid-forming generator, the rated value for a load or other "
                        "generator, which supplies or draws ``p_mw * regulation`` "
                        "(``regulation`` is 0 while it is cut off).",
                    ),
                    "q_mvar": Quantity("Mvar", "Reactive power of an electric unit."),
                    "mass_flow_kgs": Quantity(
                        "kg/s", "Mass flow of a gas or heat unit."
                    ),
                },
                {
                    "regulate": _REGULATION,
                    "set_q": Quantity(
                        "Mvar", "Reactive power setpoint (units with ``q_mvar``)."
                    ),
                    "set_pressure": Quantity(
                        "pu", "Pressure setpoint of an external hydraulic grid.", 0.0
                    ),
                },
                passthrough=_MONEE_VALUES,
            ),
            "branch": Kind(
                "A line, pipe, coupling point or heat exchanger.",
                {
                    "on_off": Quantity(
                        "1", "1 = in service (closed), 0 = switched off.", 0, 1
                    ),
                },
                {
                    "switch": Quantity(
                        "1",
                        "1 closes, 0 opens; without argument it toggles (unsafe when "
                        "messages are delayed or duplicated).",
                        0,
                        1,
                    ),
                    "regulate": _REGULATION_IF_MODELLED,
                },
                passthrough=_MONEE_VALUES,
            ),
        },
        events=(BranchFailureEvent, NodeFailureEvent, CustomFailureEvent),
        kpis={
            "curtailed_power_mw": Quantity(
                "MW",
                "Unserved electric demand of the last solve; NaN if the latest solve failed.",
                better="lower",
            ),
            "curtailed_heat_mw": Quantity(
                "MW",
                "Unserved heat demand of the last solve; NaN if the latest solve failed.",
                better="lower",
            ),
            "curtailed_gas_mw": Quantity(
                "MW",
                "Unserved gas demand of the last solve (higher heating value); NaN if the "
                "latest solve failed.",
                better="lower",
            ),
            "physics_solves_failed": Quantity(
                "1",
                "Solves that failed; observations kept the previous state.",
                better="lower",
            ),
        },
        assumptions=(
            "Quasi-static energy flow per solve; inter-step state (linepack, thermal "
            "capacitance, storage) is carried by the monee stepper.",
            "A failed solve keeps the last feasible state for observations; the "
            "curtailment KPIs are NaN until a solve succeeds again.",
        ),
        public={
            "solve_ok": Quantity(
                "-",
                "``True`` if the latest solve succeeded; ``False`` if it failed, the other "
                "observations then show the last successful solve.",
            ),
        },
    )

    def __init__(
        self,
        net,
        on_branch_failure: Callable[[Any], None] = lambda _: None,
        on_node_failure: Callable[[Any], None] = lambda _: None,
        on_custom_failure: Callable[[Any], None] = lambda _: None,
        energy_flow_cooldown_s: float = 0.1,
        energy_flow_max_acts: int = 0,
        physics_time_scale: float = 1.0,
        physics_interval_s: float | None = None,
        physics_solve_time_limit_s: float | None = None,
        solver: str | None = "gurobi",
    ) -> None:
        self._net = net
        self._solver = solver
        self._net_results = None
        self._failures: list[Failure] = []
        self._on_branch_failure = on_branch_failure
        self._on_node_failure = on_node_failure
        self._on_custom_failure = on_custom_failure
        self._dirty: bool = False

        self._energy_flow_cooldown_s: float = float(energy_flow_cooldown_s)
        self._last_energy_flow_t: float = float("-inf")
        self._energy_flow_max_acts: int = int(energy_flow_max_acts)
        self._acts_since_solve: int = 0

        self._physics_time_scale: float = float(physics_time_scale)
        self._physics_interval_s: float | None = (
            None if physics_interval_s is None else float(physics_interval_s)
        )
        self._physics_solve_time_limit_s = physics_solve_time_limit_s
        self._stepper = None
        self._clock: Clock | None = None
        self._step_end_t: float = float("-inf")
        self._solve_wake_t: float | None = None
        self._physics_solves_ok: int = 0
        self._physics_solves_failed: int = 0
        self._last_solve_ok: bool = False
        self._periodic_wake_t: float | None = None

        self._scheduled_failures: list[tuple[float, int, Failure]] = []
        self._failure_seq: int = 0

        self._observers: dict[str, Callable[[], dict]] = {}
        self._actions: dict[str, dict[str, Callable]] = {}
        self._kind_of: dict[str, str] = {}
        self._agent_of: dict[tuple[str, Any], str] = {}

    @property
    def net(self):
        return self._net

    @property
    def net_results(self):
        return self._net_results

    def _observed_net(self):
        # before the first solve (agents' on_ready runs earlier), the unsolved network
        return self._net if self._net_results is None else self._net_results.network

    @property
    def failures(self) -> list[Failure]:
        return self._failures

    @property
    def stepper(self):
        """The persistent monee Stepper (``None`` before :meth:`initialize`)."""
        return self._stepper

    def network_changes_df(self):
        """Recorded topology/islanding change events as a DataFrame, or
        ``None`` before initialization."""
        if self._stepper is None:
            return None
        return self._stepper.changes_df()

    def initialize(self, environment: Environment, clock: Clock) -> None:
        logger.debug(
            "RestorationEnvironmentBehavior: building physics stepper "
            "(time_scale=%.1f, interval_s=%s) and running initial solve",
            self._physics_time_scale,
            self._physics_interval_s,
        )
        self._stepper = create_physics_stepper(
            self._net,
            solve_time_limit_s=self._physics_solve_time_limit_s,
            solver=self._solver,
        )
        self._clock = clock
        self._net_results = self._accept_or_keep(None, self._solve_physics(_MIN_DT_H))
        self._last_energy_flow_t = clock.time
        self._step_end_t = clock.time
        self._schedule_periodic(clock)

    def _solve_physics(self, dt_h: float):
        """Advance the persistent stepper by *dt_h* hours (floored to
        ``_MIN_DT_H``) and return the monee ``StepResult``. A failed step
        carries its interval into the next successful solve
        (``on_step_error="skip"``), keeping temporal integration
        conservative."""
        return self._stepper.step(max(float(dt_h), _MIN_DT_H))

    def _dt_h_since_last(self, now: float) -> float:
        return (
            max(now - self._last_energy_flow_t, 0.0) * self._physics_time_scale / 3600.0
        )

    def _accept_or_keep(self, prev, candidate):
        """Return the step's solve result when it succeeded, otherwise keep
        *prev*.  monee's ``SolverResult`` exposes ``success`` (False on
        infeasible / non-OK termination); a solver's ``load_solutions``
        may have pushed a witness / partial solution onto every Var by
        then, so accepting that result would feed garbage to the
        ``observe()`` calls until the next successful solve.  Falling
        back to the last feasible result is the conservative choice
        and matches the energy_flow_cooldown contract (observers may
        see a slightly stale state, never an inconsistent one).
        """
        result = None
        if candidate is not None and not getattr(candidate, "failed", False):
            result = getattr(candidate, "result", candidate)
        self._last_solve_ok = result is not None and getattr(result, "success", True)
        if self._last_solve_ok:
            self._physics_solves_ok += 1
            return result
        self._physics_solves_failed += 1
        if prev is None:
            # No feasible state yet: expose the unsolved net so observers see
            # constructor-default values instead of crashing on None.
            logger.error(
                "initial physics solve failed (solver=%r) - observers read the unsolved "
                "net state until a solve succeeds. The solver must fit the net's "
                "formulation: solver=None (Ipopt) for monee's default nonlinear one, "
                "'gurobi' for mixed-integer ones such as MISOCP.",
                self._solver,
            )
            from types import SimpleNamespace

            return SimpleNamespace(network=self._net, success=False)
        logger.warning(
            "energyflow infeasible - keeping previous net_results to avoid "
            "propagating an inadmissible witness solution to observers."
        )
        return prev

    def flush_energy_flow(self) -> None:
        """Force an immediate physics solve, bypassing the cooldown.  Use at
        end-of-simulation (or any other measurement boundary) so observers
        read post-agent-action state rather than a stale ``_net_results``
        cached from a pre-cooldown solve.  The step integrates the sim time
        elapsed since the last solve.
        """
        logger.debug("RestorationEnvironmentBehavior: forced energy-flow flush")
        self._solve_at(self._clock.time)

    def _solve_at(self, t: float) -> None:
        self._net_results = self._accept_or_keep(
            self._net_results, self._solve_physics(self._dt_h_since_last(t))
        )
        self._last_energy_flow_t = max(t, self._last_energy_flow_t)
        self._acts_since_solve = 0
        self._dirty = False

    def _wake_at(self, clock: Clock, t: float) -> None:
        # the running step consumes wakeups inside it: the next step can start at its end
        t = max(t, self._step_end_t)
        clock.sleep(t - clock.time)
        clock.sleep(t - clock.time + _WAKE_EPS_S)

    def _wake_for_solve(self, clock: Clock) -> None:
        due = max(clock.time, self._step_end_t)
        if not 0 < self._energy_flow_max_acts <= self._acts_since_solve:
            due = max(due, self._last_energy_flow_t + self._energy_flow_cooldown_s)
        if due != self._solve_wake_t:
            self._solve_wake_t = due
            self._wake_at(clock, due)

    def _schedule_periodic(self, clock: Clock) -> None:
        if self._physics_interval_s is None:
            return
        due = self._last_energy_flow_t + self._physics_interval_s
        if due != self._periodic_wake_t:
            self._periodic_wake_t = due
            self._wake_at(clock, due)

    def on_step(
        self, environment: Environment, clock: Clock, step_size_s: float
    ) -> None:
        # on_step runs before mango advances the clock: everything here happens
        # at clock.time, the start of the step.
        now = clock.time
        self._step_end_t = now + step_size_s
        n_due = bisect.bisect_right(
            self._scheduled_failures, (now + _WAKE_EPS_S / 2, float("inf"))
        )
        triggered = [failure for _, _, failure in self._scheduled_failures[:n_due]]
        self._scheduled_failures = self._scheduled_failures[n_due:]

        if triggered:
            # Temporal mode: integrate the interval that elapsed BEFORE the
            # failure on the pre-failure topology first — otherwise the solve
            # charges up to a full physics interval of linepack/LTC
            # dynamics to a net that had already lost the component. Inert
            # quasi-statically (dt unused), so gated to keep solve counts
            # identical for standard campaigns.
            if self._physics_interval_s is not None and now > self._last_energy_flow_t:
                self._solve_at(now)
            self._handle_failures(environment, triggered, now)

        since_last = now - self._last_energy_flow_t
        periodic_due = (
            self._physics_interval_s is not None
            and since_last >= self._physics_interval_s - _WAKE_EPS_S / 2
        )
        acts_over = (
            self._energy_flow_max_acts > 0
            and self._acts_since_solve >= self._energy_flow_max_acts
        )
        if periodic_due or (
            self._dirty
            and (
                since_last >= self._energy_flow_cooldown_s - _WAKE_EPS_S / 2
                or acts_over
            )
        ):
            logger.debug(
                "RestorationEnvironmentBehavior: physics step "
                "(t=%.3f, dt=%.3f, since_last=%.3f, periodic=%s)",
                now,
                step_size_s,
                since_last,
                periodic_due,
            )
            self._solve_at(now)
        if self._dirty:
            self._wake_for_solve(clock)
        self._schedule_periodic(clock)

    def install(self, agent, **kwargs) -> None:
        """Register observers and actions for *agent* based on its component type.

        Parameters
        ----------
        agent:
            The agent to bind.
        **kwargs:
            ``id``: component ID in the monee network (int for nodes and children,
            tuple for branches); ``type``: ``"child"``, ``"node"``, or ``"branch"``.
        """
        # mango's world.register auto-invokes the environment install hook with
        # only ``agent_id`` (no component id/type). Ignore that call — the
        # restoration builder binds each agent explicitly via
        # ``install(agent, id=..., type=...)`` right after registering it.
        # A call carrying only one of the two is a malformed explicit bind
        # and still raises below.
        super().install(agent)
        if "id" not in kwargs and "type" not in kwargs:
            return
        component_id = kwargs["id"]
        component_type = kwargs["type"]

        if component_type == "child":
            self._install_child(agent.aid, component_id)
        elif component_type == "node":
            self._install_node(agent.aid, component_id)
        elif component_type == "branch":
            self._install_branch(agent.aid, component_id)
        else:
            raise ValueError(
                f"Unknown component type {component_type!r}. "
                "Expected 'child', 'node', or 'branch'."
            )
        self._kind_of[agent.aid] = component_type
        other = self._agent_of.setdefault((component_type, component_id), agent.aid)
        if other != agent.aid:
            warnings.warn(
                f"{component_type} {component_id!r} is already bound to {other!r}; "
                f"{agent.aid!r} binds it too, and the last action of either wins",
                stacklevel=2,
            )

    def entities(self) -> list[Entity]:
        return (
            [
                Entity(n.tid, "node", {"id": n.id, "type": "node"})
                for n in self._net.nodes
            ]
            + [
                Entity(c.tid, "child", {"id": c.id, "type": "child"})
                for c in self._net.childs
            ]
            + [
                Entity(
                    create_branch_aid(b.id), "branch", {"id": b.id, "type": "branch"}
                )
                for b in self._net.branches
            ]
        )

    def observe(self, agent_id: str, name: str | None = None) -> Any:
        """All observations of *agent_id* as a dict (``{}`` if unbound), or the one called *name*.

        With *name*, an unbound agent or unknown name raises :class:`KeyError`.
        """
        public = {"solve_ok": self._last_solve_ok}
        if name in public:
            return public[name]
        if name is None:
            fn = self._observers.get(agent_id)
            return {**fn(), **public} if fn is not None else {}
        return self._observers[agent_id]()[name]

    def act(self, agent_id: str, action: str, *args: Any, **kwargs: Any) -> None:
        """Invoke *action* for *agent_id*; :class:`KeyError` if it has no such action."""
        fn = self._actions[agent_id][action]
        values = [*args, *kwargs.values()]
        if values:
            self._check_bounds(self._kind_of[agent_id], action, values[0])
        fn(*args, **kwargs)
        if action in ("regulate", "set_q", "set_pressure"):
            self._acts_since_solve += 1
        if self._dirty and self._clock is not None:
            self._wake_for_solve(self._clock)

    def has_action(self, agent_id: str, action: str) -> bool:
        """Return ``True`` if *agent_id* has the named *action* registered."""
        return action in self._actions.get(agent_id, {})

    def kpis(self) -> dict[str, float]:
        if self._last_solve_ok:
            power, heat, gas = calc_general_resilience_performance(
                self._net_results.network, inv=False
            )
        else:
            power = heat = gas = float("nan")
        return {
            "curtailed_power_mw": float(power),
            "curtailed_heat_mw": float(heat),
            "curtailed_gas_mw": float(gas),
            "physics_solves_failed": float(self._physics_solves_failed),
        }

    def set_on_branch_failure(self, callback: Callable[[Any], None]) -> None:
        self._on_branch_failure = callback

    def set_on_node_failure(self, callback: Callable[[Any], None]) -> None:
        self._on_node_failure = callback

    def set_on_custom_failure(self, callback: Callable[[Any], None]) -> None:
        self._on_custom_failure = callback

    def schedule_failure(self, world, failure: Failure) -> None:
        """Schedule *failure* to trigger after ``failure.delay_s`` seconds.

        A failure due inside the running step (scheduled from an event handler, say)
        triggers at the start of the next step. A negative ``delay_s`` raises
        :class:`ValueError`.
        """
        if not failure.delay_s >= 0:
            raise ValueError(f"delay_s={failure.delay_s!r} must be >= 0")
        self._failures.append(failure)
        trigger_time = world.clock.time + failure.delay_s
        seq = self._failure_seq
        self._failure_seq += 1
        bisect.insort(self._scheduled_failures, (trigger_time, seq, failure))
        self._wake_at(world.clock, trigger_time)
        logger.info(
            "Scheduled failure: delay=%.3f s, trigger at t=%.3f",
            failure.delay_s,
            trigger_time,
        )

    def apply_failures(self, failures: list[Failure]) -> None:
        """Directly apply *failures* to the network without emitting events, as the module
        function :func:`apply_failures` does.

        Useful for setting up a degraded initial state before the simulation
        starts.
        """
        apply_failures(self._net, failures)

    def _handle_failures(
        self, environment: Environment, failures: list[Failure], now: float
    ) -> None:
        """Apply *failures*, run the callbacks, solve, then broadcast the events, so an
        agent reacting to an event observes the post-failure state."""
        self.apply_failures(failures)
        for failure in failures:
            for branch_id in failure.branch_ids:
                self._on_branch_failure(branch_id)
            for node_id in failure.node_ids:
                self._on_node_failure(node_id)
            if failure.custom is not None:
                self._on_custom_failure(failure.custom_id)
        self._solve_at(now)
        for failure in failures:
            for branch_id in failure.branch_ids:
                logger.info("BranchFailureEvent: branch_id=%s", branch_id)
                environment.emit_global_event(BranchFailureEvent(branch_id))
            for node_id in failure.node_ids:
                logger.info("NodeFailureEvent: node_id=%s", node_id)
                environment.emit_global_event(NodeFailureEvent(node_id))
            if failure.custom is not None:
                logger.info("CustomFailureEvent: custom_id=%s", failure.custom_id)
                environment.emit_global_event(CustomFailureEvent(failure.custom_id))

    def _install_child(self, aid: str, child_id: Any) -> None:
        def observer() -> dict:
            results_net = self._observed_net()
            child = results_net.child_by_id(child_id)
            node = results_net.node_by_id(child.node_id)
            return {**dict(node.model.values), **dict(child.model.values)}

        self._observers[aid] = observer

        def regulate(regulation_factor: float) -> None:
            self._net.child_by_id(child_id).model.regulation = regulation_factor
            self._dirty = True

        actions: dict[str, Callable] = {"regulate": regulate}

        # Reactive-power dispatch: only present on children whose model
        # carries a ``q_mvar`` attribute (PowerGenerator / PowerLoad /
        # ExtPowerGrid).  Local Q-V droop roles in scare drive this knob
        # at the inverter timescale, independent of the LP-level
        # ``regulation`` setpoint that scales active power.
        if hasattr(self._net.child_by_id(child_id).model, "q_mvar"):

            def set_q(q_mvar_value: float) -> None:
                model = self._net.child_by_id(child_id).model
                # ``q_mvar`` may be a Var (ExtPowerGrid) or a plain
                # scalar (PowerGenerator).  Setting ``.value`` works for
                # the former; direct attribute assignment for the latter.
                if hasattr(model.q_mvar, "value") and not isinstance(
                    model.q_mvar, (int, float)
                ):
                    model.q_mvar.value = float(q_mvar_value)
                else:
                    model.q_mvar = float(q_mvar_value)
                self._dirty = True

            actions["set_q"] = set_q

        if isinstance(self._net.child_by_id(child_id).model, ExtHydrGrid):

            def set_pressure(pressure_pu_value: float) -> None:
                self._net.child_by_id(child_id).model.pressure_pu = float(
                    pressure_pu_value
                )
                self._dirty = True

            actions["set_pressure"] = set_pressure

        self._actions[aid] = actions

    def _install_node(self, aid: str, node_id: Any) -> None:
        def observer() -> dict:
            results_net = self._observed_net()
            return dict(results_net.node_by_id(node_id).model.values)

        self._observers[aid] = observer

        actions: dict[str, Callable] = {}
        if "regulation" in self._net.node_by_id(node_id).model.values:

            def regulate(regulation_factor: float) -> None:
                self._net.node_by_id(node_id).model.regulation = regulation_factor
                self._dirty = True

            actions["regulate"] = regulate

        self._actions[aid] = actions

    def _install_branch(self, aid: str, branch_id: Any) -> None:
        def observer() -> dict:
            results_net = self._observed_net()
            return dict(results_net.branch_by_id(branch_id).model.values)

        self._observers[aid] = observer

        def switch(on: int | None = None) -> None:
            branch = self._net.branch_by_id(branch_id)
            if on is None:
                on = 0 if branch.model.on_off == 1 else 1
            elif on not in (0, 1):
                raise ValueError(
                    f"switch takes 1 (close), 0 (open) or nothing (toggle), not {on!r}"
                )
            branch.model.on_off = int(on)
            self._dirty = True

        actions: dict[str, Callable] = {"switch": switch}

        if "regulation" in self._net.branch_by_id(branch_id).model.values:

            def regulate(regulation_factor: float) -> None:
                self._net.branch_by_id(branch_id).model.regulation = regulation_factor
                self._dirty = True

            actions["regulate"] = regulate

        self._actions[aid] = actions


def schedule_failure(
    behavior: RestorationEnvironmentBehavior, world, failure: Failure
) -> None:
    """Schedule *failure* on *behavior*."""
    behavior.schedule_failure(world, failure)


def apply_failures(net, failures: list[Failure]) -> None:
    """Apply *failures* directly to *net* without going through the behavior.

    A failed node takes every branch at it out of service. A coupler (monee compound, such as
    a CHP) that the failures break or cut off is switched off as a whole: one with a failed
    node or branch of its own, a failed port node, or a port node that is left in an island
    without an external grid (with islanding enabled, a grid-forming unit also counts) or
    with no branch besides the coupler's own and no external grid at it. monee cannot solve
    such a coupler; couplers that were already in such a state stay as they are.
    """
    cut_before = _cut_couplers(net)
    for failure in failures:
        for branch_id in failure.branch_ids:
            net.branch_by_id(branch_id).active = False
        for node_id in failure.node_ids:
            net.node_by_id(node_id).active = False
            for branch in net.branches_connected_to(node_id):
                branch.active = False
        if failure.custom is not None:
            failure.custom(net)
    for compound_id in _cut_couplers(net) - cut_before:
        net.deactivate(net.compound_by_id(compound_id))


def _cut_couplers(net) -> set:
    """Ids of the active compounds with a failed part, or a port cut off from its carrier."""
    islanded = find_ignored_nodes(net.copy(), getattr(net, "islanding_config", None))

    def cut_off(node_id, own: set) -> bool:
        node = net.node_by_id(node_id)
        dead_end = not any(
            b.active and b.id not in own for b in net.branches_connected_to(node_id)
        ) and not any(
            c.active and isinstance(c.model, ExtPowerGrid | ExtHydrGrid)
            for c in net.childs_by_ids(node.child_ids)
        )
        return not node.active or node_id in islanded or dead_end

    cut = set()
    for compound in net.compounds:
        own = {s.id for s in compound.subcomponents}
        if compound.active and (
            any(not s.active for s in compound.subcomponents)
            or any(cut_off(n, own) for n in compound.connected_to.values())
        ):
            cut.add(compound.id)
    return cut


def on_branch_failure(
    callback: Callable, behavior: RestorationEnvironmentBehavior
) -> None:
    """Call *callback* after each branch failure (replaces the constructor's ``on_branch_failure``)."""
    behavior.set_on_branch_failure(callback)


def on_node_failure(
    callback: Callable, behavior: RestorationEnvironmentBehavior
) -> None:
    """Call *callback* after each node failure (replaces the constructor's ``on_node_failure``)."""
    behavior.set_on_node_failure(callback)


def on_custom_failure(
    callback: Callable, behavior: RestorationEnvironmentBehavior
) -> None:
    """Call *callback* after each custom failure (replaces the constructor's ``on_custom_failure``)."""
    behavior.set_on_custom_failure(callback)


def create_branch_aid(branch_id: tuple) -> str:
    """Return the canonical agent-ID string for a branch.

    Convention: higher node ID first → ``"branch-{hi}-{lo}"``.  This ensures
    the branch agent ID is uniquely determined from either endpoint.

    Example::

        create_branch_aid((3, 7))  # "branch-7-3"
        create_branch_aid((7, 3))  # "branch-7-3"
    """
    a, b = branch_id[0], branch_id[1]
    hi, lo = (a, b) if a > b else (b, a)
    return f"branch-{hi}-{lo}"


def topology_based_on_grid(
    monee_net,
    topology: Topology,
    world,
    *,
    include_childs: bool = False,
    include_cps: bool = False,
) -> None:
    """Populate *topology* nodes and edges from the monee network structure.

    Each monee node becomes a topology node; branches become edges.
    Agents must already be registered in *world* with their ``tid`` as the
    agent ID before calling this function.

    Parameters
    ----------
    monee_net:
        The monee Network whose topology to mirror.
    topology:
        The mango :class:`~mango.express.topology.Topology` to populate.
    world:
        The :class:`~mango.simulation.world.SimulationWorld` containing the
        registered agents.
    include_childs:
        When ``True``, child-device agents are placed in the same topology
        slot as their parent node agent.
    include_cps:
        When ``True``, coupling-point branches are included as topology edges.
    """
    monee_to_topo: dict[Any, int] = {}

    for node in monee_net.nodes:
        agents = []
        if node.tid in world.agents:
            agents.append(world.agents[node.tid])
        if include_childs:
            for child in monee_net.childs_by_ids(node.child_ids):
                if child.tid in world.agents:
                    agents.append(world.agents[child.tid])
        topo_id = topology.add_node(*agents)
        monee_to_topo[node.id] = topo_id

    for branch in monee_net.branches:
        if not include_cps and branch.model.is_cp():
            continue
        from_topo = monee_to_topo.get(branch.from_node_id)
        to_topo = monee_to_topo.get(branch.to_node_id)
        if from_topo is None or to_topo is None:
            continue
        state = (
            State.NORMAL
            if (branch.active and getattr(branch.model, "on_off", 1) == 1)
            else State.INACTIVE
        )
        topology.add_edge(from_topo, to_topo, state)


def topology_based_on_grid_groups(
    monee_net,
    topology: Topology,
    world,
    *,
    separate_sectors: list[str] | None = None,
    include_cps: bool = False,
    include_nodes: bool = False,
    include_childs: bool = True,
    include_branches: list[str] | None = None,
) -> None:
    """Populate *topology* using connected-component groups from the monee network.

    Each connected component becomes a fully-connected topology cluster.
    Optionally separate clusters are created per energy sector string
    (e.g. ``["electricity", "gas"]``).

    Parameters
    ----------
    monee_net:
        The monee Network.
    topology:
        The mango :class:`~mango.express.topology.Topology` to populate.
    world:
        The :class:`~mango.simulation.world.SimulationWorld`.
    separate_sectors:
        If given, independent clusters are built for each sector substring.
    include_cps:
        Add coupling-point components to topology clusters.
    include_nodes:
        Add network-node agents to topology clusters.
    include_childs:
        Add child-device agents to topology clusters.
    include_branches:
        List of branch model type-name substrings whose agents to include.
    """
    if include_branches is None:
        include_branches = []

    components = connected_components(monee_net)

    if separate_sectors is None:
        _topology_grid_groups_by_sector(
            components,
            monee_net,
            topology,
            world,
            sector=None,
            include_cps=include_cps,
            include_nodes=include_nodes,
            include_childs=include_childs,
            include_branches=include_branches,
        )
    else:
        for sector in separate_sectors:
            _topology_grid_groups_by_sector(
                components,
                monee_net,
                topology,
                world,
                sector=sector,
                include_cps=include_cps,
                include_nodes=include_nodes,
                include_childs=include_childs,
                include_branches=include_branches,
            )


def _component_aid(comp) -> str:
    """Agent id for a monee component, as registered in ``world.agents``.

    A branch's ``tid`` is NOT its agent id: monee embeds the MultiGraph key
    (``branch-{hi}-{lo}-{key}``, ``monee.model.core:582``) so parallel branches
    stay distinct, while branch agents are registered under
    :func:`create_branch_aid` (``branch-{hi}-{lo}``). Looking a branch up by
    ``tid`` therefore always misses, and callers that filter on
    ``aid in world.agents`` drop it silently — which left the ``cps`` topology
    with zero agents and every holon leader with an empty connector list.
    """
    if hasattr(comp, "from_node_id") and hasattr(comp, "to_node_id"):
        return create_branch_aid(comp.id)
    return comp.tid


def _topology_grid_groups_by_sector(
    components: list[set],
    monee_net,
    topology: Topology,
    world,
    sector: str | None,
    *,
    include_nodes: bool,
    include_childs: bool,
    include_cps: bool,
    include_branches: list[str],
) -> None:
    for component in components:
        id_list: list[tuple[Any, list[str]]] = []
        added: list[str] = []

        for component_id in component:
            node = monee_net.node_by_id(component_id)

            if sector is not None:
                grid = node.grid
                grid_str = str(grid) if not isinstance(grid, str) else grid
                if isinstance(grid, list) or sector not in grid_str:
                    continue

            agent_ids: list[str] = []

            if include_nodes and node.tid in world.agents:
                agent_ids.append(node.tid)

            if include_childs:
                for child in monee_net.childs_by_ids(node.child_ids):
                    if child.tid in world.agents and child.tid not in added:
                        agent_ids.append(child.tid)

            if include_cps:
                for comp in monee_net.components_connected_to(node.id):
                    comp_aid = _component_aid(comp)
                    if comp.model.is_cp() and comp_aid not in added:
                        agent_ids.append(comp_aid)
                if node.model.is_cp() and node.tid not in added:
                    agent_ids.append(node.tid)

            for branch_type_substr in include_branches:
                for branch in monee_net.branches_connected_to(node.id):
                    model_type_name = type(branch.model).__name__
                    branch_agent_aid = _component_aid(branch)
                    if (
                        branch_type_substr in model_type_name
                        and branch_agent_aid not in added
                    ):
                        agent_ids.append(branch_agent_aid)

            id_list.append((node.id, agent_ids))
            added.extend(agent_ids)

        added_topo_ids: list[int] = []
        first_in_group = True

        for node_id, agent_ids in id_list:
            if not agent_ids:
                continue
            agents = [world.agents[aid] for aid in agent_ids if aid in world.agents]
            if not agents:
                continue

            nid = topology.add_node(*agents)

            if first_in_group and hasattr(topology, "set_characteristic"):
                topology.set_characteristic(nid, agents[0], "leader")
                first_in_group = False

            for prev_nid in added_topo_ids:
                topology.add_edge(nid, prev_nid, State.NORMAL)

            added_topo_ids.append(nid)


def topology_based_on_sector_grid(
    monee_net,
    topology: Topology,
    world,
    *,
    sector: str,
    include_nodes: bool = False,
    include_childs: bool = True,
    include_branches: list[str] | None = None,
) -> None:
    """Populate *topology* with the physical subgraph of a single energy sector.

    Each monee node whose grid string matches *sector* becomes a topology
    node holding the node-agent (when *include_nodes* is true), all
    child-device agents at that node (when *include_childs* is true), and
    all branch-device agents matching *include_branches* (typically
    ``["HeatExchanger"]`` so heat exchangers appear as point-devices in
    the heat sector).

    Edges are added for same-sector branches that are **not** coupling
    points and whose model name does not contain any of the
    *include_branches* substrings — those branches represent point-devices
    rather than network connections.

    The resulting topology is the natural communication overlay for
    sector-local self-organisation (e.g. label-propagation community
    formation), preserving physical adjacency without merging sectors at
    coupling points.

    Parameters
    ----------
    monee_net:
        The monee Network.
    topology:
        The mango :class:`~mango.express.topology.Topology` to populate.
    world:
        The :class:`~mango.simulation.world.SimulationWorld` containing
        the registered agents.
    sector:
        Substring matched against the node's grid object's string
        representation (e.g. ``"power"``, ``"gas"``, ``"water"``).
    include_nodes:
        If true, the node-agent itself (when registered) is attached to
        its topology node.  Defaults to false because energy-balance
        roles are typically installed only on child / branch agents.
    include_childs:
        If true, all child-device agents at the node are attached.
        Defaults to true.
    include_branches:
        Branch model-name substrings whose agents are attached to their
        incident node as point-devices.  Edges spanning these branches
        are *not* added.
    """
    if include_branches is None:
        include_branches = []

    monee_to_topo: dict[Any, int] = {}
    added_branch_aids: set = set()

    def _matches(node) -> bool:
        grid = node.grid
        if isinstance(grid, list):
            return False
        grid_str = str(grid) if not isinstance(grid, str) else grid
        return sector in grid_str

    def _is_point_device(branch) -> bool:
        type_name = type(branch.model).__name__
        return any(sub in type_name for sub in include_branches)

    for node in monee_net.nodes:
        if not _matches(node):
            continue

        agents = []
        if include_nodes and node.tid in world.agents:
            agents.append(world.agents[node.tid])
        if include_childs:
            for child in monee_net.childs_by_ids(node.child_ids):
                if child.tid in world.agents:
                    agents.append(world.agents[child.tid])
        for branch in monee_net.branches_connected_to(node.id):
            if not _is_point_device(branch):
                continue
            branch_agent_aid = _component_aid(branch)
            if branch_agent_aid in added_branch_aids:
                continue
            if branch_agent_aid in world.agents:
                agents.append(world.agents[branch_agent_aid])
                added_branch_aids.add(branch_agent_aid)

        # Always add the node — even agentless transit nodes are needed
        # to keep the physical graph connected for downstream community
        # detection.  Empty-agent nodes get filtered later when groups
        # are formed.
        topo_id = topology.add_node(*agents)
        monee_to_topo[node.id] = topo_id

    for branch in monee_net.branches:
        if branch.model.is_cp():
            continue
        if _is_point_device(branch):
            continue
        from_topo = monee_to_topo.get(branch.from_node_id)
        to_topo = monee_to_topo.get(branch.to_node_id)
        if from_topo is None or to_topo is None or from_topo == to_topo:
            continue
        if topology.graph.has_edge(from_topo, to_topo):
            continue
        state = (
            State.NORMAL
            if (branch.active and getattr(branch.model, "on_off", 1) == 1)
            else State.INACTIVE
        )
        topology.add_edge(from_topo, to_topo, state)
