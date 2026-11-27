"""``env-card`` directive: renders an environment's ``info`` (contract.EnvInfo) as MyST.

One part per use, so each sits under its own page heading::

    ```{env-card} mango_energy_environments.CopperPlateBehavior
    :part: entities
    ```

Parts: ``overview`` (summary and fact sheet), ``entities`` (one tab per entity kind with its
observations and actions), ``public`` (observations every agent reads), ``events``, ``kpis``;
without ``:part:`` all of them.
A unit outside ``contract.UNITS``, a missing description or a KPI without ``better`` is a build
warning (``-W`` fails).
"""

from importlib import import_module

from docutils import nodes
from docutils.parsers.rst import Directive, directives
from docutils.statemachine import StringList

from mango_energy_environments.contract import UNITS

PARTS = ("overview", "entities", "public", "events", "kpis")


def _resolve(path):
    module, _, name = path.rpartition(".")
    return getattr(import_module(module), name)


def _range(q):
    if q.low is None and q.high is None:
        return ""
    if q.high is None:
        return f"≥ {q.low:g}"
    if q.low is None:
        return f"≤ {q.high:g}"
    return f"{q.low:g} … {q.high:g}"


def _unit(unit):
    return "—" if unit == "-" else unit


def _table(rows, title="", header=True, widths=""):
    lines = [f"```{{list-table}} {title}".rstrip()]
    lines += [":header-rows: 1"] if header else [":stub-columns: 1"]
    lines += [f":widths: {widths}"] if widths else []
    lines += [":width: 100%", ""]
    for row in rows:
        lines.append(f"* - {row[0]}")
        lines += [f"  - {cell}" for cell in row[1:]]
    return [*lines, "```", ""]


def _first_line(obj):
    return obj.__doc__.strip().splitlines()[0] if obj.__doc__ else ""


class EnvCard(Directive):
    required_arguments = 1
    option_spec = {"part": lambda arg: directives.choice(arg, PARTS)}

    def run(self):
        info = _resolve(self.arguments[0]).info
        self.problems = []
        parts = [self.options["part"]] if "part" in self.options else PARTS
        lines = [line for part in parts for line in getattr(self, f"_{part}")(info)]

        reporter = self.state.document.reporter
        warnings = [
            reporter.warning(f"env-card {self.arguments[0]}: {p}", line=self.lineno)
            for p in self.problems
        ]
        card = nodes.container(classes=["env-card", *(f"env-card-{p}" for p in parts)])
        text = StringList("\n".join(lines).splitlines(), source=self.arguments[0])
        self.state.nested_parse(text, 0, card)
        return [*warnings, card]

    def _check(self, name, q):
        if q.unit not in UNITS:
            self.problems.append(f"{name}: unit {q.unit!r} not in contract.UNITS")
        if not q.doc:
            self.problems.append(f"{name}: no description")

    def _rows(self, quantities):
        rows = []
        for name, q in quantities.items():
            if q is None:
                rows.append([f"`{name}`", "", "", "No argument."])
                continue
            self._check(name, q)
            rows.append([f"`{name}`", _unit(q.unit), _range(q), q.doc])
        return rows

    def _overview(self, info):
        facts = [
            ["Backend", info.backend],
            ["Requires", info.requires],
            ["Time", info.time],
            ["Conventions", info.conventions],
        ]
        if info.assumptions:
            facts.append(
                ["Assumptions", "\n    ".join(f"- {a}" for a in info.assumptions)]
            )
        return [info.summary, "", *_table(facts, header=False, widths="1 5")]

    def _entities(self, info):
        header = ["Name", "Unit", "Range", "Meaning"]
        lines = ["::::{tab-set}", ""]
        for kind_name, kind in info.kinds.items():
            lines += [f":::{{tab-item}} {kind_name}", "", kind.doc, ""]
            lines += _table(
                [header, *self._rows(kind.observations)],
                "Observations",
                widths="3 2 2 8",
            )
            if kind.passthrough:
                lines += [f"Further observations: {kind.passthrough}", ""]
            if kind.actions:
                lines += _table(
                    [header, *self._rows(kind.actions)], "Actions", widths="3 2 2 8"
                )
            else:
                lines += ["No actions.", ""]
            lines += [":::", ""]
        return [*lines, "::::", ""]

    def _public(self, info):
        if not info.public:
            return ["This environment has no public observations.", ""]
        header = ["Name", "Unit", "Range", "Meaning"]
        return _table([header, *self._rows(info.public)], widths="3 2 2 8")

    def _events(self, info):
        if not info.events:
            return ["This environment emits no events.", ""]
        return _table(
            [
                ["Event", "Meaning"],
                *[
                    [f"{{class}}`~{e.__module__}.{e.__qualname__}`", _first_line(e)]
                    for e in info.events
                ],
            ],
            widths="1 2",
        )

    def _kpis(self, info):
        if not info.kpis:
            return ["This environment declares no KPIs.", ""]
        rows = []
        for name, q in info.kpis.items():
            self._check(name, q)
            if q.better not in ("lower", "higher"):
                self.problems.append(f"KPI {name}: better must be 'lower' or 'higher'")
            arrow = {"lower": "↓ lower", "higher": "↑ higher"}.get(q.better, "")
            rows.append([f"`{name}`", _unit(q.unit), arrow, q.doc])
        return _table([["KPI", "Unit", "Better", "Meaning"], *rows], widths="3 1 2 8")


def setup(app):
    app.add_directive("env-card", EnvCard)
    return {"parallel_read_safe": True}
