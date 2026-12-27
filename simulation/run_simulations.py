"""Simulates the circuits that BFG's generators make, using a spice_server.

For each generator this writes, to the output directory:
  <name>/bfg.log       what the generator logged
  <name>/<test>/       the input to Xyce, and what it printed
  <name>.json          results
  summary.md           a table of results

Example, from the root of the repository:
  pip install -r simulation/requirements.txt
  python3 simulation/run_simulations.py --bfg build/bfg --out /tmp/sims LutB

Exits with an error if any generator or test fails, after trying all of them.
See simulation/README.md.
"""

import argparse
import concurrent.futures
import dataclasses
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import lut_b_tests
import netlist
import spice_client

REPO = Path(__file__).resolve().parents[1]


@dataclasses.dataclass(frozen=True)
class Generator:
    name: str
    # Takes the circuit's port names, in order, and the path to the PDK.
    make_tests: callable
    # Parameters in protobuf text format. Empty means the defaults.
    params: str = ''


GENERATORS = {g.name: g for g in [
    # By default LutB replaces its S3 input with those of a mux which it only
    # adds if add_third_input_to_output_muxes is set, so nothing drives S3.
    Generator('LutB', lut_b_tests.make_tests, 'add_s3_input_mux: false'),
]}


def generate(generator, args, out):
    """Runs BFG. Returns the path of the circuit it made."""
    params_path = out / 'params.pb.txt'
    params_path.write_text(generator.params)
    log_path = out / 'bfg.log'
    env = dict(os.environ)
    if args.library_path:
        env['LD_LIBRARY_PATH'] = str(args.library_path.resolve())
    prefix = out / generator.name
    with log_path.open('w') as log:
        subprocess.run(
            [str(args.bfg.resolve()),
             '--technology', str(REPO / 'sky130.technology.pb'),
             '--primitives', str(REPO / 'sky130.primitives.pb'),
             '--external_circuits', str(REPO / 'sky130hd.pb'),
             '--run_generator', generator.name,
             '--params', str(params_path),
             '--output_library', str(prefix),
             '--logtostderr'],
            stdout=log, stderr=subprocess.STDOUT, env=env, check=True,
            timeout=args.timeout)
    Path(f'{prefix}.library.pb').unlink(missing_ok=True)
    return Path(f'{prefix}.package.pb')


def simulate(test, dut, args, out):
    """Runs one test. Returns its summary."""
    test_out = out / test.name
    test_out.mkdir(exist_ok=True)
    (test_out / 'main.sp').write_text(test.deck)
    (test_out / 'dut.sp').write_text(dut)
    result = {'name': test.name, 'status': 'failed', 'results': {}}
    start = time.monotonic()
    output = ''
    try:
        output = spice_client.run_xyce(
            args.spice_server, {'main.sp': test.deck, 'dut.sp': dut},
            args.timeout)
        measured = spice_client.parse_measurements(output)
        result['results'], result['errors'] = test.check(measured)
        if not result['errors']:
            result['status'] = 'ok'
    except spice_client.SimulationError as e:
        output = e.output
        result['errors'] = [str(e)]
    except Exception as e:  # So that one bad test doesn't hide the others.
        result['errors'] = [f'{type(e).__name__}: {e}']
    result['seconds'] = round(time.monotonic() - start, 1)
    (test_out / 'xyce.log').write_text(output)
    return result


def run(generator, args):
    """Generates a circuit and runs its tests. Returns their summaries."""
    out = args.out / generator.name
    out.mkdir(parents=True, exist_ok=True)
    try:
        package_path = args.package or generate(generator, args, out)
        package = netlist.read_package(package_path)
        netlist.scale_params(package)
        dut_path = out / 'dut.sp'
        netlist.write_netlist(package, dut_path)
        dut = dut_path.read_text()
        [top] = [m for m in package.modules if m.name == generator.name]
        tests = generator.make_tests([p.signal for p in top.ports], args.pdk)
    except Exception as e:
        return [{'name': 'generate', 'status': 'failed', 'results': {},
                 'errors': [f'{type(e).__name__}: {e}']}]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        return list(pool.map(lambda t: simulate(t, dut, args, out), tests))


def format_results(results):
    return ', '.join(
        f'{k} {v:.1f}' if isinstance(v, float) else f'{k} {v}'
        for k, v in results.items())


def markdown(name, results):
    lines = [f'### {name}', '', '| Test | | Results |', '| --- | --- | --- |']
    for r in results:
        details = '<br>'.join([format_results(r['results']), *r['errors'][:5]])
        mark = '✅' if r['status'] == 'ok' else '❌'
        lines.append(f'| {r["name"]} | {mark} | {details} |')
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('generators', nargs='+', choices=[*GENERATORS, 'all'])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--bfg', type=Path)
    source.add_argument('--package', type=Path,
                        help='simulate this circuit instead of running BFG')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--library_path', type=Path,
                        help='where to find shared libraries bfg needs')
    parser.add_argument('--spice_server',
                        default=os.environ.get('SPICE_SERVER')
                        or 'localhost:50051',
                        help='host:port (default: $SPICE_SERVER or %(default)s)')
    parser.add_argument('--pdk',
                        default=os.environ.get('SPICE_SERVER_PDK')
                        or '/home/arya/src/pdk-root/share/pdk/sky130A',
                        help='path to sky130A on the machine that runs '
                             'spice_server (default: $SPICE_SERVER_PDK or '
                             '%(default)s)')
    parser.add_argument('--jobs', type=int, default=8,
                        help='simulations to run at once')
    parser.add_argument('--timeout', type=float, default=1200,
                        help='seconds to allow each generator and simulation')
    args = parser.parse_args()
    names = list(GENERATORS) if 'all' in args.generators else args.generators
    if args.package and len(names) != 1:
        parser.error('--package needs exactly one generator')

    try:
        spice_client.wait_until_ready(args.spice_server)
    except spice_client.SimulationError as e:
        sys.exit(f'error: {e}')

    args.out.mkdir(parents=True, exist_ok=True)
    failed = False
    summary = []
    for name in dict.fromkeys(names):
        results = run(GENERATORS[name], args)
        (args.out / f'{name}.json').write_text(
            json.dumps(results, indent=2) + '\n')
        summary.append(markdown(name, results))
        for r in results:
            print(f'{name}/{r["name"]}: {r["status"]}: '
                  f'{format_results(r["results"])}', flush=True)
            for error in r['errors']:
                failed = True
                print(f'  {error}')
            if r['errors'] and 'GITHUB_ACTIONS' in os.environ:
                print(f'::error title={name}/{r["name"]}::{r["errors"][0]}')
    (args.out / 'summary.md').write_text('\n'.join(summary))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
