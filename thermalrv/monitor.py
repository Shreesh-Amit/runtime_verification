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

Violations are tracked in *episodes*: an episode starts at the first sample
with negative robustness and ends at the next sample where the property holds
again. Every episode is reported, so a property that is violated, recovers and
is violated again yields two episodes. Its length is measured between those two
samples, so it is accurate to within one sampling interval.

A guard's *margin* is its robustness divided by its scale. This makes margins
in °C and in ms comparable: for below_user_limit with a limit of 75 °C,
T_max = 72 gives a margin of 3 / 75 = 0.04; for contract_camera with a 10 ms
deadline, rt = 6 ms gives a margin of 4 / 10 = 0.4. The controller looks at
the smallest margin of all guards.
"""

from dataclasses import dataclass

from . import stl

EARLY_WARNINGS = {"heading_below_limit"}  # predictions: drive throttling, not reported as violations


@dataclass
class Episode:
    """A violation episode that started or ended at the current sample."""
    prop: "Property"
    kind: str           # "started" or "ended"
    start: float        # time of the episode's first violating sample
    duration: float     # s from start to the end (0 when it has just started)
    worst: float        # lowest robustness during the episode so far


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
        self.episodes = 0            # violation episodes so far, including an open one
        self.episode_start = None    # start of the current episode, None if the property holds
        self.episode_worst = None    # lowest robustness in the current episode

    def check(self, t, signals):
        """Update the robustness at time t. Returns an Episode if one started or
        ended at this sample, otherwise None."""
        self.robustness = self.node.update(t, signals)
        self.worst = min(self.worst, self.robustness)
        if self.robustness < 0:
            self.violating_samples += 1
            if self.first_violation is None:
                self.first_violation = t
            if self.episode_start is None:
                self.episodes += 1
                self.episode_start, self.episode_worst = t, self.robustness
                return Episode(self, "started", t, 0.0, self.robustness)
            self.episode_worst = min(self.episode_worst, self.robustness)
            return None
        if self.episode_start is not None:
            ended = Episode(self, "ended", self.episode_start, t - self.episode_start, self.episode_worst)
            self.episode_start = self.episode_worst = None
            return ended
        return None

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
        """Check every property at time t. Returns the violation episodes that
        started or ended at this sample."""
        changes = []
        for prop in self.properties.values():
            change = prop.check(t, signals)
            if change is not None:
                changes.append(change)
        return changes

    def open_episodes(self, t):
        """Episodes still running at time t, e.g. at the end of a run."""
        return [Episode(p, "open", p.episode_start, t - p.episode_start, p.episode_worst)
                for p in self.properties.values() if p.episode_start is not None]

    def stored_samples(self):
        """Past samples held by all properties' temporal windows (the monitor's memory)."""
        return sum(stl.stored_samples(prop.node) for prop in self.properties.values())

    def verdicts(self):
        """Verdict of every property except the early warnings."""
        return {name: prop.verdict for name, prop in self.properties.items() if name not in EARLY_WARNINGS}

    def smallest_margin(self):
        """The guard closest to (or furthest into) violation, and its margin."""
        guards = [p for p in self.properties.values() if p.guard]
        worst = min(guards, key=lambda p: p.margin)
        return worst, worst.margin
