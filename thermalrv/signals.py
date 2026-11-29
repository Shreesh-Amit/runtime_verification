"""Reading the system's files and turning them into monitor signals.

Signals available to formulas (all evaluated at the time of the sample):

    T_<c>      temperature of zone c, °C
    T_max      temperature of the hottest zone, °C
    dT_max     fastest rate of temperature rise over the last second, °C/s
    T_ahead    T_max predicted LOOKAHEAD seconds ahead if it keeps rising at dT_max, °C
               (= T_max + LOOKAHEAD * dT_max when heating, = T_max when cooling)
    rt_<app>   worst response time of critical app <app> since the last sample, ms
    u_crit     CPU used by critical applications since the last sample, in CPUs
    u_be       CPU used by registered best-effort workloads since the last sample, in CPUs
    q_be       total CPU quota of registered best-effort workloads, in CPUs
    u_bg       CPU used by unregistered background processes since the last sample, in CPUs

Rates (dT_max, u_be, u_bg) are computed from the *real* timestamps of the
samples, never from the nominal sampling period, so that OS-induced jitter in
when the monitor runs does not distort them.
"""

from collections import deque

from . import files

LOOKAHEAD = 3.0  # s


class SignalReader:
    def __init__(self, layout, n_zones, critical_names, best_effort_names):
        self.layout = layout
        self.zones = range(n_zones)
        self.critical = list(critical_names)
        self.best_effort = list(best_effort_names)

        self.previous_time = None
        self.previous_usage = {}         # cgroup -> usage_usec at the previous sample
        self.temp_history = deque()      # (time, [temperatures]) of the last few seconds
        self.log_offset = {app: 0 for app in self.critical}   # bytes already read
        self.last_rt = {app: 0.0 for app in self.critical}    # kept if no job finished

    def read(self, t):
        """Read all files at time t. Returns (signals, usage per BE app, quota per BE app)."""
        signals = {}

        # Temperatures.
        temps = [files.parse_millidegrees(files.read_text(self.layout.zone_dir(z) / "temp"))
                 for z in self.zones]
        for zone, temp in zip(self.zones, temps):
            signals[f"T_{zone}"] = temp
        signals["T_max"] = max(temps)
        signals["dT_max"] = self._rate_of_rise(t, temps)
        signals["T_ahead"] = signals["T_max"] + LOOKAHEAD * max(signals["dT_max"], 0.0)

        # CPU usage of each best-effort cgroup and of the background, from cpu.stat.
        usage = {name: self._cpu_rate(t, self.layout.workload_cgroup(name)) for name in self.best_effort}
        signals["u_be"] = sum(usage.values())
        signals["u_crit"] = sum(self._cpu_rate(t, self.layout.workload_cgroup(name)) for name in self.critical)
        signals["u_bg"] = self._cpu_rate(t, self.layout.cgroup_dir(files.BACKGROUND_GROUP))

        # Current quotas, from cpu.max.
        quotas = {}
        for name in self.best_effort:
            text = files.read_text(self.layout.workload_cgroup(name) / "cpu.max")
            quotas[name] = files.parse_cpu_max(text)
        signals["q_be"] = sum(quotas.values())

        # Response times reported by the critical applications.
        for app in self.critical:
            signals[f"rt_{app}"] = self._worst_new_response_time(app)

        self.previous_time = t
        return signals, usage, quotas

    def _rate_of_rise(self, t, temps, window=1.0):
        """Fastest rise among the zones, measured over about the last second.

        Sensors round and update in steps, so a rate between two consecutive
        samples would be noisy; one second smooths that out.
        """
        self.temp_history.append((t, temps))
        while len(self.temp_history) >= 2 and self.temp_history[1][0] <= t - window:
            self.temp_history.popleft()
        old_time, old_temps = self.temp_history[0]
        if t - old_time <= 0:
            return 0.0
        return max((new - old) / (t - old_time) for new, old in zip(temps, old_temps))

    def _cpu_rate(self, t, cgroup):
        """CPUs used since the previous sample = extra CPU time / elapsed time."""
        usage_usec = files.parse_cpu_stat(files.read_text(cgroup / "cpu.stat"))
        previous = self.previous_usage.get(cgroup)
        self.previous_usage[cgroup] = usage_usec
        if previous is None or self.previous_time is None or t <= self.previous_time:
            return 0.0
        return (usage_usec - previous) / ((t - self.previous_time) * 1e6)

    def _worst_new_response_time(self, app):
        """Read the lines appended to the app's response_times file since last time."""
        with open(self.layout.response_log(app)) as log:
            log.seek(self.log_offset[app])
            new_text = log.read()
        complete = new_text[: new_text.rfind("\n") + 1]  # ignore a half-written last line
        self.log_offset[app] += len(complete)
        values = [float(line) for line in complete.splitlines() if line]
        if values:
            self.last_rt[app] = max(values)
        return self.last_rt[app]
