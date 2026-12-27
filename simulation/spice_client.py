"""Runs Xyce through a spice_server."""

import re
import sys
from pathlib import Path

import grpc

sys.path.append(str(Path(__file__).resolve().parent))
_messages, _services = grpc.protos_and_services('spice_simulator.proto')

# The last thing Xyce prints that we need. Measurements come just before it.
END_MARKER = 'End of Xyce(TM) Simulation'
ATTEMPTS = 3

# For example "D0 = 4.375053e-10 with targ = 1.0e-09 and trig = 5.6e-10".
MEASUREMENT = re.compile(r'^(\w+) = (FAILED|[-+]?\d\S*)', re.MULTILINE)


class SimulationError(Exception):
    def __init__(self, message, output=''):
        super().__init__(message)
        self.output = output


def wait_until_ready(address, timeout_s=10):
    with grpc.insecure_channel(address) as channel:
        try:
            grpc.channel_ready_future(channel).result(timeout=timeout_s)
        except grpc.FutureTimeoutError:
            raise SimulationError(
                f'no spice_server is reachable at {address}') from None


def _run_once(address, files, timeout_s):
    request = _messages.SimulationRequest(simulator=_messages.XYCE)
    for name, data in files.items():
        request.verbatim_files.files.add(path=name, data=data.encode())
    chunks = []
    exit_code = None
    try:
        with grpc.insecure_channel(address) as channel:
            stub = _services.SpiceSimulatorStub(channel)
            for response in stub.RunSimulation(request, timeout=timeout_s):
                chunks.append(response.output)
                if response.done:
                    exit_code = response.exit_code
    except grpc.RpcError as e:
        raise SimulationError(
            f'spice_server at {address}: {e.code().name}: {e.details()}',
            ''.join(chunks)) from e
    return ''.join(chunks), exit_code


def run_xyce(address, files, timeout_s):
    """Simulates the first of files, a dict of names to contents.

    Returns what Xyce printed. spice_server doesn't return the files Xyce
    writes, so that is the only way to get results.
    """
    for _ in range(ATTEMPTS):
        output, exit_code = _run_once(address, files, timeout_s)
        if exit_code != 0:
            raise SimulationError(f'Xyce exited with {exit_code}', output)
        if END_MARKER in output:
            return output
        # spice_server can drop the end of the output if Xyce exits while there
        # is still more than one buffer of it to read.
    raise SimulationError(
        f'the end of the output was missing, {ATTEMPTS} times', output)


def parse_measurements(output):
    """Returns measurements by lower case name. Those that failed are None."""
    section = output.partition('Measure Functions')[2]
    return {name.lower(): None if value == 'FAILED' else float(value)
            for name, value in MEASUREMENT.findall(section)}
