# Simulations

Here we keep some very convenient simulation scripts, based on Hdl21 and VLSIR.

However, there are limitations. Notably, not all simulator primitives are
exposed through Hdl21 yet (like `PATTERN`), so more sophisiticated tests are not
possible. For that we have to manually craft separate decks.

## TL;DR

To convert a BFG circuit in protobuf format to Spice, use `netlist.py`:
```
./netlist.py ../build/LutB.package.pb LutB.sp
```
Note that you need to scale all model params by 1E6 for Sky130! `--scale` does
that. For Xyce's dialect add `xyce` after the output file.

To run Hdl21-based simulation flow:
```
PYTHONPATH=~/src/Hdl21:~/src/Hdl21/pdks/Sky130 python3 sky130_xor2.py
```

## Simulations in CI

On every push, the `simulations` job in `.github/workflows/ci.yml` generates
circuits and simulates them with Xyce, through a
[spice_server](https://github.com/growly/spice_server). It fails if a circuit
doesn't work. Delays and power are reported in the job's summary, but there are
no limits on them. Netlists, waveforms and Xyce's output are attached to the run.

The Layouts workflow adds plots of the waveforms, and a table of everything that
was measured, to the commit's page in the
[layout gallery](https://growly.github.io/bfg/). It starts when CI finishes, so
nothing is published while the `simulations` job waits for a runner.

To do the same locally, from the root of the repository:
```
pip install -r simulation/requirements.txt
python3 simulation/run_simulations.py --bfg build/bfg --out /tmp/sims LutB
```

Use `--package build/LutB.package.pb` instead of `--bfg` to simulate a circuit
that you already have.

| Setting | Flag | Environment, or GitHub Actions variable |
| --- | --- | --- |
| `host:port` of the spice_server | `--spice_server` | `SPICE_SERVER` |
| Path to `sky130A` on the spice_server's machine | `--pdk` | `SPICE_SERVER_PDK` |

To add a generator, write a function that returns its tests, like `make_tests`
in `lut_b_tests.py`, and add it to `GENERATORS` in `run_simulations.py` and to
the job's matrix. Each test says which waveforms to plot, and describes its
measurements. `lut_b_tests.py` also says which of the experiments in
`experiments/clb_analysis/LutB` each test came from.

These simulate the circuit that BFG intended, without parasitics from its
layout.

## Prerequisites

## LutB

## Sky130Mux

## Sky130Xor2

![Sky130Mux2 simulation plot](plot.sky130_xor2.png)
