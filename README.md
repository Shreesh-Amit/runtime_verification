# Runtime verification of timing contracts under thermal interference

A simulator and framework for the CS5628 project described in [docs/proposal.md](docs/proposal.md). Users declare timing contracts for critical applications and STL properties about temperature. The framework monitors them at runtime and throttles only registered best-effort workloads,
before the platform's own throttling would slow every core.

## Run it

Set up a virtual environment once, with Python 3.12:

```sh
python3.12 -m venv .venv             # Windows: py -3.12 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Then, with the venv active:

```sh
python run.py                          # all scenarios, all setups (~45 s)
python run.py --scenario heavy_phased  # one scenario
python run.py --out results/my_run     # choose the output folder
python -m unittest discover tests      # tests
```

Python 3.12 is the full setup. A newer Python also works, but RTAMT does not
install there, so pip leaves it out and the one test that compares our STL
monitor with RTAMT is skipped. The pinned numpy needs Python 3.12 or newer.

Each run writes to a new folder, `results/<date>_<time>/`, so earlier runs are
kept, and `results/latest` points to the newest one. A folder holds
`summary.md`, one figure per scenario, and per scenario and setup an event log,
a CSV trace of every monitor sample and a CSV of the framework's overhead. It
also holds `run.json` (command, seed, git commit) and `config/`, copies of the
settings and specs the run used. Use `--out <folder>` to choose the folder.

## Layout

```
config/platform.toml   administrator's settings: chip, throttling limit, thermal model, tuning
specs/*.toml           user specifications: workloads, contracts, properties
thermalrv/             the simulator and the framework (one module per component)
run.py                 runs the experiments, writes results/
requirements.txt       pinned dependencies
tests/                 unit tests, and the comparison with RTAMT
docs/                  proposal and walkthrough
```
