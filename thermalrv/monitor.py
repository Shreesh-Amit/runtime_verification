"""The properties being checked at runtime, and their verdicts.

There are two kinds of property:

- Guard properties drive throttling. The framework creates them itself:
      contract_<app>       rt_<app> <= deadline     one per critical app
      below_user_limit     T_max <= user_limit
      heading_below_limit  T_ahead <= user_limit    the temperature 3 s from now, if it
                                                    keeps rising as fast, is below the limit.
                                                    This lets the framework act *before*
                                                    a violation when the chip heats quickly.
  A user property can also be a guard (guard = true in the spec).

- Audit properties are only checked. Their verdicts show whether the system,
  including the framework itself, behaved as the user wanted.

Every property is checked at every sample. A property is "violated" if its
robustness was negative at any sample. heading_below_limit is an exception: it
is a prediction, so a negative value is an *early warning*, not a violation,
and it is left out of the reported verdicts.

A guard's *margin* is its robustness divided by its scale. This makes margins
in °C and in ms comparable: for below_user_limit with a limit of 75 °C,
T_max = 72 gives a margin of 3 / 75 = 0.04; for contract_camera with a 10 ms
deadline, rt = 6 ms gives a margin of 4 / 10 = 0.4. The controller looks at
the smallest margin of all guards.
"""

from . import stl

EARLY_WARNINGS = {"heading_below_limit"}  # predictions: drive throttling, not reported as violations


class Property:
    def __init__(self, name, formula, signals, guard=False, scale=1.0):
        self.name = name
        self.formula = formula
        self.node = stl.parse(formula, signals)
        self.guard = guard
        self.scale = scale

        self.robustness = None       # at the latest sample
        self.worst = stl.INF         # lowest robustness seen so far
        self.violating_samples = 0
        self.first_violation = None  # time of the first violation, if any

    def check(self, t, signals):
        self.robustness = self.node.update(t, signals)
        self.worst = min(self.worst, self.robustness)
        if self.robustness < 0:
            self.violating_samples += 1
            if self.first_violation is None:
                self.first_violation = t
        return self.robustness

    @property
    def margin(self):
        return self.robustness / self.scale

    @property
    def verdict(self):
        return "violated" if self.violating_samples else "held"


class Monitor:
    def __init__(self, spec, n_cores):
        signals = spec.signal_names(n_cores)
        self.properties = {}

        for app in spec.critical:
            self.add(Property(f"contract_{app.name}", f"rt_{app.name} <= {app.deadline_ms}",
                              signals, guard=True, scale=app.deadline_ms))
        self.add(Property("below_user_limit", f"T_max <= {spec.user_limit}",
                          signals, guard=True, scale=spec.user_limit))
        self.add(Property("heading_below_limit", f"T_ahead <= {spec.user_limit}",
                          signals, guard=True, scale=spec.user_limit))
        for prop in spec.properties:
            self.add(Property(prop.name, prop.formula, signals, prop.guard, prop.scale))

    def add(self, prop):
        if prop.name in self.properties:
            raise stl.SpecError(f"property name {prop.name!r} is used twice")
        self.properties[prop.name] = prop

    def remove(self, name):
        """Stop checking a property, e.g. the contract of a rejected application."""
        self.properties.pop(name, None)

    def check(self, t, signals):
        """Check every property at time t. Returns the newly violated ones."""
        newly_violated = []
        for prop in self.properties.values():
            already = prop.violating_samples > 0
            if prop.check(t, signals) < 0 and not already:
                newly_violated.append(prop)
        return newly_violated

    def verdicts(self):
        """Verdict of every property except the early warnings."""
        return {name: prop.verdict for name, prop in self.properties.items() if name not in EARLY_WARNINGS}

    def smallest_margin(self):
        """The guard closest to (or furthest into) violation, and its margin."""
        guards = [p for p in self.properties.values() if p.guard]
        worst = min(guards, key=lambda p: p.margin)
        return worst, worst.margin
