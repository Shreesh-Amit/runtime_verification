"""The simulated embedded board.

It models four things, all advanced in small time steps (1 ms by default):

1. Heat. Every core has a temperature T_c that changes as

       dT_c/dt = a * P_c  -  b * (T_c - T_ambient)  +  kappa * sum over other cores (T_other - T_c)
                 heating      cooling to ambient       heat spreading between cores

   P_c is the power of core c: idle power plus, for each workload on it,
   heat_factor * busy_fraction * frequency^2. (Power falls faster than
   frequency because the voltage drops with it.)

2. Platform throttling. All cores share one clock. When any core reaches the
   throttling limit, the frequency of every core drops to `throttled_freq`.
   It returns to full speed once every core is below `throttle_release`.
   The framework cannot change this: it is the vendor's protection.

3. Workloads.
   - Critical applications: periodic jobs that need `wcet_ms` of work at full
     frequency, so wcet_ms / f at frequency f.
   - Best-effort applications: use min(demand, quota) of their core, where
     the quota comes from their cgroup's cpu.max file.
   - Unregistered background load: system services that add heat to every
     core. The framework sees it in cpu.stat but cannot limit it.

4. Files. The simulator plays the Linux kernel: it publishes temperatures and
   CPU usage in the files of files.py and obeys the cpu.max limits written there.

Simplifications (also listed in the walkthrough):
- every registered workload is pinned to its own core, so workloads interfere
  only through heat; background load adds heat but does not steal CPU time;
- the thermal model is linear, with all cores coupled to each other equally.
"""

from dataclasses import dataclass

from . import files


@dataclass
class ChipConfig:
    """The simulated board. The first values come from platform.toml."""
    n_cores: int
    heat_gain: float
    cooling: float
    coupling: float
    idle_power: float
    throttle_limit: float
    # Behaviour of the real board that the framework is not told about.
    throttle_release: float = 75.0  # platform stops throttling once all cores are below this
    throttled_freq: float = 0.5     # relative frequency while throttled
    sensor_period: float = 0.05     # s, how often temperature sensors update

    @classmethod
    def from_platform(cls, platform, **overrides):
        model = platform.thermal
        return cls(
            n_cores=platform.n_cores, heat_gain=model.heat_gain, cooling=model.cooling,
            coupling=model.coupling, idle_power=model.idle_power,
            throttle_limit=platform.throttle_limit, **overrides,
        )


def steps(points):
    """A value that changes in steps, as a function of time.

    steps([(0, 0.1), (20, 1.0)]) is 0.1 until t = 20 s and 1.0 from then on.
    """
    points = sorted(points)

    def value_at(t):
        value = points[0][1]
        for start, v in points:
            if t >= start:
                value = v
        return value

    return value_at


class CriticalApp:
    """A periodic task with a timing contract, pinned to its own core.

    A job is released every period_ms and needs wcet_ms of work at full
    frequency. If the previous job is still running when the next release
    comes, that release is skipped and counted as a deadline miss (like a
    video pipeline dropping a frame).
    """

    def __init__(self, spec):
        self.name = spec.name
        self.core = spec.core
        self.wcet_ms = spec.wcet_ms
        self.period_ms = spec.period_ms
        self.deadline_ms = spec.deadline_ms

        self.started = False
        self.next_release_ms = 0.0
        self.job_release_ms = None  # release time of the running job, or None if idle
        self.remaining_ms = 0.0     # work left in the running job, in ms at full frequency

        # Ground truth, used only for evaluation (the framework never sees it).
        self.releases = 0
        self.misses = 0
        self.usage_usec = 0.0  # total CPU time used, published in cpu.stat
        self.unreported = []  # response times not yet written to the response_times file
        self.window_worst = None  # worst response time since the last history sample

    def start(self, now_ms):
        self.started = True
        self.next_release_ms = now_ms

    def step(self, now_ms, dt_ms, freq):
        """Advance by one time step. Returns the fraction of the step the core was busy."""
        if not self.started:
            return 0.0

        if now_ms + 1e-9 >= self.next_release_ms:  # small tolerance for float rounding
            self.releases += 1
            if self.job_release_ms is not None:
                self.misses += 1  # previous job still running: skip this release
            else:
                self.job_release_ms = self.next_release_ms
                self.remaining_ms = self.wcet_ms
            self.next_release_ms += self.period_ms

        if self.job_release_ms is None:
            return 0.0

        work_this_step = freq * dt_ms
        if self.remaining_ms > work_this_step:
            self.remaining_ms -= work_this_step
            self.usage_usec += dt_ms * 1000
            return 1.0

        # The job finishes during this step.
        busy_ms = self.remaining_ms / freq
        response_ms = now_ms + busy_ms - self.job_release_ms
        if response_ms > self.deadline_ms:
            self.misses += 1
        self.unreported.append(response_ms)
        self.window_worst = max(response_ms, self.window_worst or 0.0)
        self.job_release_ms = None
        self.usage_usec += busy_ms * 1000
        return busy_ms / dt_ms


class BestEffortApp:
    """A workload without a contract. Uses min(demand, quota) of its core."""

    def __init__(self, spec, heat_factor, demand):
        self.name = spec.name
        self.core = spec.core
        self.heat_factor = heat_factor  # heat per unit of CPU, relative to an average workload
        self.demand = demand            # function of time: fraction of a CPU it wants
        self.started = False
        self.quota = 1.0                # from cpu.max, in CPUs
        self.busy = 0.0                 # fraction of the core used in the last step
        self.usage_usec = 0.0           # total CPU time used, published in cpu.stat
        self.work_done = 0.0            # CPU-seconds of work at full frequency (for evaluation)

    def step(self, t, dt, freq):
        self.busy = min(self.demand(t), self.quota) if self.started else 0.0
        self.usage_usec += self.busy * dt * 1e6
        self.work_done += self.busy * freq * dt
        return self.busy


class Simulator:
    def __init__(self, chip, layout, ambient, critical, best_effort, background, dt=0.001):
        """
        chip         ChipConfig
        layout       files.Layout: where to publish the files
        ambient      function of time: ambient temperature in °C
        critical     list of CriticalApp
        best_effort  list of BestEffortApp
        background   function of time: background load on every core, as a fraction of a CPU
        """
        self.chip, self.layout = chip, layout
        self.ambient, self.background = ambient, background
        self.critical, self.best_effort = critical, best_effort
        self.dt = dt

        self.step_count = 0
        self.temps = [ambient(0.0)] * chip.n_cores
        self.throttled = False
        self.throttled_seconds = 0.0
        self.background_usec = 0.0
        self.next_sensor_update = 0.0
        self.history = []

        self._create_files()

    @property
    def time(self):
        return self.step_count * self.dt

    @property
    def freq(self):
        return self.chip.throttled_freq if self.throttled else 1.0

    def start(self, names):
        """Start the named workloads (after admission control)."""
        for app in self.critical:
            if app.name in names:
                app.start(self.time * 1000)
        for app in self.best_effort:
            if app.name in names:
                app.started = True

    # --- One time step ---------------------------------------------------

    def step(self):
        t, dt, chip = self.time, self.dt, self.chip
        freq = self.freq

        # 1. Run the workloads and add up the power of each core.
        power = [chip.idle_power] * chip.n_cores
        for app in self.critical:
            busy = app.step(t * 1000, dt * 1000, freq)
            power[app.core] += busy * freq ** 2
        for app in self.best_effort:
            busy = app.step(t, dt, freq)
            power[app.core] += app.heat_factor * busy * freq ** 2
        background = self.background(t)
        for core in range(chip.n_cores):
            power[core] += background * freq ** 2
        self.background_usec += background * chip.n_cores * dt * 1e6

        # 2. Update temperatures (heating, cooling, spreading).
        ambient = self.ambient(t)
        new_temps = []
        for core, temp in enumerate(self.temps):
            heating = chip.heat_gain * power[core]
            cooling = chip.cooling * (temp - ambient)
            # (the core itself is in the sum too, but adds temp - temp = 0)
            spreading = chip.coupling * sum(other - temp for other in self.temps)
            new_temps.append(temp + (heating - cooling + spreading) * dt)
        self.temps = new_temps

        # 3. Platform throttling, with a gap between the on and off temperatures.
        hottest = max(self.temps)
        if hottest >= chip.throttle_limit:
            self.throttled = True
        elif hottest < chip.throttle_release:
            self.throttled = False
        if self.throttled:
            self.throttled_seconds += dt

        self.step_count += 1

        # 4. Sensors update only every sensor_period, like real sensors.
        if self.time >= self.next_sensor_update:
            self._publish_temperatures()
            self.next_sensor_update += chip.sensor_period

        # 5. Record a history sample every 0.1 s for plots and evaluation.
        if self.step_count % round(0.1 / dt) == 0:
            self._record(ambient)

    # --- Files: the simulator plays the kernel -------------------------------

    def sync_files(self):
        """Bring the files that Linux always keeps current up to the present.

        On real Linux, cpu.stat is exact whenever it is read, and an application
        writes its response time as soon as a job ends. The simulator writes
        these files just before every monitor sample. Temperature files are
        different: sensors only update every sensor_period.
        """
        for app in self.critical + self.best_effort:
            files.write_atomic(self.layout.workload_cgroup(app.name) / "cpu.stat",
                               files.format_cpu_stat(app.usage_usec))
        files.write_atomic(self.layout.cgroup_dir(files.BACKGROUND_GROUP) / "cpu.stat",
                           files.format_cpu_stat(self.background_usec))
        for app in self.critical:
            if app.unreported:
                with open(self.layout.response_log(app.name), "a") as log:
                    log.writelines(f"{rt:.3f}\n" for rt in app.unreported)
                app.unreported.clear()

    def apply_cgroup_limits(self):
        """Read cpu.max of every best-effort cgroup. The kernel applies a new
        limit as soon as it is written, so this is called right after every
        framework step."""
        for app in self.best_effort:
            text = files.read_text(self.layout.workload_cgroup(app.name) / "cpu.max")
            app.quota = min(files.parse_cpu_max(text), 1.0)  # one core at most

    def _create_files(self):
        layout = self.layout
        for zone in range(self.chip.n_cores):
            files.write_atomic(layout.zone_dir(zone) / "type", f"cpu{zone}-thermal\n")
            files.write_atomic(layout.zone_dir(zone) / "trip_point_0_type", "passive\n")
            files.write_atomic(layout.zone_dir(zone) / "trip_point_0_temp",
                               files.format_millidegrees(self.chip.throttle_limit))
        self._publish_temperatures()
        for app in self.critical + self.best_effort:
            files.write_atomic(layout.workload_cgroup(app.name) / "cpuset.cpus", f"{app.core}\n")
        for app in self.best_effort:
            files.write_atomic(layout.workload_cgroup(app.name) / "cpu.max", files.format_cpu_max(1.0))
        for app in self.critical:
            files.write_atomic(layout.response_log(app.name), "")
        self.sync_files()

    def _publish_temperatures(self):
        for zone, temp in enumerate(self.temps):
            files.write_atomic(self.layout.zone_dir(zone) / "temp", files.format_millidegrees(temp))

    def _record(self, ambient):
        row = {
            "t": round(self.time, 3),
            "ambient": ambient,
            "freq": self.freq,
            "throttled": self.throttled,
            "T_max": max(self.temps),
        }
        for core, temp in enumerate(self.temps):
            row[f"T_{core}"] = temp
        for app in self.best_effort:
            row[f"demand_{app.name}"] = app.demand(self.time) if app.started else 0.0
            row[f"quota_{app.name}"] = app.quota
            row[f"busy_{app.name}"] = app.busy
        for app in self.critical:
            row[f"rt_{app.name}"] = app.window_worst  # None if no job finished in this window
            row[f"misses_{app.name}"] = app.misses
            app.window_worst = None
        self.history.append(row)
