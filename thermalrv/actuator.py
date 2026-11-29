"""The actuator: the only component allowed to change system settings.

On a real system this would be a small separate program running with the
privileges needed to write cgroup files. The monitor and controller run as an
ordinary user and can only *ask* it to act. Here it is a class, but it keeps the
same rules. It accepts one kind of action only, "set the CPU quota of a
best-effort cgroup", and it

- refuses any cgroup that is not a registered best-effort workload, including
  critical applications and unregistered processes;
- clamps the quota to [q_min, q_max];
- refuses more than one change per cgroup every min_interval seconds.

So even a malicious specification can at worst slow down registered
best-effort workloads, within these bounds.
"""

import math

from . import files


class Actuator:
    def __init__(self, layout, best_effort_names, critical_names, config, log):
        self.layout = layout
        self.allowed = set(best_effort_names)
        self.protected = set(critical_names)
        self.q_min, self.q_max = config.q_min, config.q_max
        self.min_interval = config.min_interval
        self.log = log
        self.last_write = {}  # cgroup name -> time of its last change

    def set_quota(self, t, name, cpus):
        """Ask for a new quota. Returns True if it was written."""
        if name in self.protected:
            return self._refuse(t, name, "critical applications are never throttled")
        if name not in self.allowed:
            return self._refuse(t, name, "not a registered best-effort workload")
        if not isinstance(cpus, (int, float)) or not math.isfinite(cpus):
            return self._refuse(t, name, f"invalid quota {cpus!r}")
        if t - self.last_write.get(name, -math.inf) < self.min_interval:
            return self._refuse(t, name, "too soon after the previous change")

        cpus = min(max(cpus, self.q_min), self.q_max)
        files.write_atomic(self.layout.workload_cgroup(name) / "cpu.max", files.format_cpu_max(cpus))
        self.last_write[name] = t
        return True

    def _refuse(self, t, name, reason):
        self.log.add(t, "actuator", f"refused to change {name}: {reason}")
        return False
