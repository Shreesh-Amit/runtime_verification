"""Deciding the best-effort CPU quotas.

The controller turns the monitor's smallest guard margin into new quotas:

    margin < tighten_margin   TIGHTEN: every best-effort workload's quota is set
                              to (1 - cut_fraction) times what it currently uses.
                              Workloads that use more CPU lose more in absolute
                              terms: the cut is proportional to usage (cpu.stat).
    margin > relax_margin     RELAX, once the margin has stayed high for
                              relax_hold seconds: every quota grows by relax_step.
    in between                HOLD: nothing changes.

Two gaps keep the quotas from swinging up and down: the dead band between
tighten_margin and relax_margin, and tighten_hold, the minimum time between two
changes.

The controller is in one of three states:
    NORMAL      all quotas at their maximum
    THROTTLING  some quota below its maximum
    SATURATED   every quota already at its minimum and the margin still too low:
                the framework has no action left. Critical apps are never
                throttled and unregistered processes are not controlled.
"""

NORMAL, THROTTLING, SATURATED = "normal", "throttling", "saturated"


class Controller:
    def __init__(self, config, q_min, q_max):
        self.config = config
        self.q_min, self.q_max = q_min, q_max
        self.last_change = -float("inf")  # time of the last quota change
        self.calm_since = None            # when the margin last rose above relax_margin
        self.state = NORMAL

    def decide(self, t, margin, usage, quotas):
        """Return the new quotas (a dict like `quotas`) for the current sample.

        margin  smallest guard margin from the monitor
        usage   CPUs each best-effort workload used since the last sample
        quotas  their current quotas, in CPUs
        """
        cfg = self.config
        new = dict(quotas)
        can_change = t - self.last_change >= cfg.tighten_hold

        if margin < cfg.tighten_margin:
            self.calm_since = None
            if can_change:
                for name in quotas:
                    cut = min(quotas[name], usage[name]) * (1 - cfg.cut_fraction)
                    new[name] = max(self.q_min, cut)

        elif margin > cfg.relax_margin:
            if self.calm_since is None:
                self.calm_since = t
            if can_change and t - self.calm_since >= cfg.relax_hold:
                for name in quotas:
                    new[name] = min(self.q_max, quotas[name] + cfg.relax_step)

        else:
            self.calm_since = None

        if any(abs(new[name] - quotas[name]) > 1e-9 for name in quotas):
            self.last_change = t

        self.state = self._state(margin, new)
        return new

    def _state(self, margin, quotas):
        at_min = all(q <= self.q_min + 1e-9 for q in quotas.values())
        if at_min and margin < self.config.tighten_margin:
            return SATURATED
        if any(q < self.q_max - 1e-9 for q in quotas.values()):
            return THROTTLING
        return NORMAL
