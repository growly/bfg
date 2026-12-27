#!/usr/bin/env python3
"""Converts a circuit from BFG, a vlsir.circuit.Package, to a Spice netlist.

  ./netlist.py [package.pb [netlist.sp [spice|xyce|ngspice|spectre]]] [--scale]
"""

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.extend([str(REPO / 'vlsir' / 'VlsirTools'),
                 str(REPO / 'vlsir' / 'bindings' / 'python')])

import vlsir.circuit_pb2 as circuit_pb
import vlsir.utils_pb2 as utils_pb
from vlsirtools.netlist.spectre import SpectreNetlister
from vlsirtools.netlist.spice import NgspiceNetlister
from vlsirtools.netlist.spice import SpiceNetlister
from vlsirtools.netlist.spice import XyceNetlister

NETLISTERS = {
    'spice': SpiceNetlister,
    'xyce': XyceNetlister,
    'ngspice': NgspiceNetlister,
    'spectre': SpectreNetlister,
}

# Each of these is 1E6 times the last.
SCALED_PREFIXES = {
    utils_pb.PICO: utils_pb.MICRO,
    utils_pb.NANO: utils_pb.MILLI,
    utils_pb.MICRO: utils_pb.UNIT,
}


def read_package(path):
    package_pb = circuit_pb.Package()
    package_pb.ParseFromString(Path(path).read_bytes())
    return package_pb


def scale_params(package_pb):
    """Multiplies instance parameters by 1E6, as Sky130's models need."""
    for module in package_pb.modules:
        for instance in module.instances:
            for param in instance.parameters:
                if param.value.WhichOneof('value') != 'prefixed':
                    raise ValueError(
                        f'cannot scale {module.name}/{instance.name} '
                        f'parameter {param.name}: {param.value}')
                prefixed = param.value.prefixed
                prefixed.prefix = SCALED_PREFIXES[prefixed.prefix]


def write_netlist(package_pb, out_path, spice_type='xyce'):
    with open(out_path, 'w') as out_file:
        NETLISTERS[spice_type](out_file).write_package(package_pb)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('package', nargs='?', default='../build/package.pb')
    parser.add_argument('netlist', nargs='?', default='package.sp')
    parser.add_argument('spice_type', nargs='?', default='spice',
                        choices=NETLISTERS)
    parser.add_argument('--scale', action='store_true',
                        help='multiply all instance parameters by 1E6, which '
                             'the Sky130 models need')
    args = parser.parse_args()

    package_pb = read_package(args.package)
    if args.scale:
        scale_params(package_pb)
    write_netlist(package_pb, args.netlist, args.spice_type)


if __name__ == "__main__":
    main()
