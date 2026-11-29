# Runtime verification of timing contracts under thermal interference

A simulator and framework for the CS5628 project described in [docs/proposal.md](docs/proposal.md). Users declare timing contracts for critical applications and STL properties about temperature. The framework monitors them at runtime and throttles only registered best-effort workloads,
before the platform's own throttling would slow every core.

## Run it

Needs Python 3.11+ with numpy and matplotlib.

```sh
python run.py                                    # all scenarios, all setups (~45 s)
python run.py --scenario heavy_phased            # one scenario
python -m unittest discover tests                # tests
```

Results go to `results/`: `summary.md`, one figure per scenario, and per run
an event log and a CSV trace of every monitor sample.

The test that checks the STL monitor against RTAMT needs RTAMT, which only
installs on Python 3.12 or older:

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt rtamt
.venv/bin/python -m unittest discover tests
```

## Layout

```
config/platform.toml   administrator's settings: chip, throttling limit, thermal model, tuning
specs/*.toml           user specifications: workloads, contracts, properties
thermalrv/             the simulator and the framework (one module per component)
run.py                 runs the experiments, writes results/
tests/                 unit tests, and the comparison with RTAMT
docs/                  proposal and walkthrough
```
