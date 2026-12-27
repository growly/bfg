"""Runs Xyce through a spice_server."""

import re
import sys
from pathlib import Path

import grpc
import numpy as np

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
    stdout = []
    stderr = []
    exit_code = None
    try:
        with grpc.insecure_channel(address) as channel:
            stub = _services.SpiceSimulatorStub(channel)
            for response in stub.RunSimulation(request, timeout=timeout_s):
                stream = (stderr if response.stream_type ==
                          _messages.SimulationResponse.STDERR else stdout)
                stream.append(response.output)
                if response.done:
                    exit_code = response.exit_code
    except grpc.RpcError as e:
        raise SimulationError(
            f'spice_server at {address}: {e.code().name}: {e.details()}',
            ''.join(stdout + stderr)) from e
    return ''.join(stdout), ''.join(stderr), exit_code


def print_waveforms(expressions):
    """Returns the line of a deck that makes Xyce output waveforms.

    spice_server doesn't return the files Xyce writes, only what it prints, so
    waveforms go to stderr to keep them apart from everything else. They have a
    point for each of Xyce's time steps, since asking for regular ones changes
    the steps, and so the measurements.
    """
    return f'.print tran format=csv file=/dev/stderr {" ".join(expressions)}'


def parse_waveforms(stderr):
    """Returns an array with a row for each time, which is the first column."""
    lines = iter(stderr.splitlines())
    header = next((line for line in lines if line.startswith('TIME,')), '')
    columns = header.count(',') + 1
    rows = []
    for line in lines:
        try:
            row = [float(value) for value in line.split(',')]
        except ValueError:
            continue  # A warning, or cut short.
        if len(row) == columns:
            rows.append(row)
    return np.array(rows).reshape(-1, columns)


def run_xyce(address, files, end_time, timeout_s):
    """Simulates the first of files, a dict of names to contents.

    That should have a line from print_waveforms, and simulate until end_time.
    Returns what Xyce printed, and the waveforms.
    """
    for _ in range(ATTEMPTS):
        output, stderr, exit_code = _run_once(address, files, timeout_s)
        if exit_code != 0:
            raise SimulationError(f'Xyce exited with {exit_code}',
                                  output + stderr)
        waveforms = parse_waveforms(stderr)
        if (END_MARKER in output and len(waveforms)
                and waveforms[-1, 0] >= end_time * (1 - 1e-6)):
            return output, waveforms
        # spice_server can drop the end of the output if Xyce exits while there
        # is still more than one buffer of it to read.
    raise SimulationError(
        f'the end of the output was missing, {ATTEMPTS} times', output)


def parse_measurements(output):
    """Returns measurements by lower case name. Those that failed are None."""
    section = output.partition('Measure Functions')[2]
    return {name.lower(): None if value == 'FAILED' else float(value)
            for name, value in MEASUREMENT.findall(section)}
