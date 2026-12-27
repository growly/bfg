"""Simulations of LutB, distilled from experiments/clb_analysis/LutB.

The numbered experiments there are mostly the same few tests run on differently
sized or extracted versions of the circuit. These are the distinct ones:

  read_even_ones  Load a 1 at every even address, then read addresses 0 to 15
                  and back to 0, so that the output toggles on every read. Also
                  called default_pattern. (1, 3-5, 7, 9, 20, 90, 91, 202)
  read_odd_ones   The complement, or alt_pattern. (92-94, 97, 202-205)
  read_random     100 reads in random order, toggling the output each time, so
                  that any number of inputs change at once. (95, 205)
  one_hot_*,      A single 1 or 0 at each address in turn. Unlike those above,
  one_cold_*      these notice if two even, or two odd, addresses are mixed up.
                  (cadence/35x35-scl)
  buffers         Delays through the clock buffers and the S0 buffer.
                  (2, 3, 7, 9, 20)

Not carried over: a pattern that alternates in scan order, which the first two
replaced, and one that only suits the bit order of the Cadence CLB.
"""

import dataclasses

import spice_client
from plots import Trace, Window

VDD = 1.8
EDGE = 50e-12
SCAN_PERIOD = 2e-9
SCAN_BITS = 18
READ_START = 19 * SCAN_PERIOD + EDGE
READ_TIME = 1.5e-9
SETTLED = 0.1 * VDD  # How close to the rails the output must get.

# The position in the scan chain of the bit read at each address. 0 is
# lut_dfxtp_0_0 and 15 is lut_dfxtp_1_7. This defines LutB's bitstream format,
# so it is written out here rather than worked out from the netlist.
SCAN_POSITIONS = [1, 0, 2, 3, 13, 12, 14, 15, 10, 11, 9, 8, 6, 7, 5, 4]

EVEN_ONES = [1, 0] * 8
ODD_ONES = [0, 1] * 8

SEQUENTIAL = [*range(16), 0]

# Alternately even and odd. From experiment 205.
RANDOM = [0] + [int(bits, 2) for bits in map(''.join, zip(
    '1110100010011000101101000101010001001000110000111111110101100100'
    '000111000101111001111100000001001000',
    '0100010111111100100000100110100111111001001001000110000100111110'
    '001100111000001110101101101000010101',
    '1110010111011010101101011100010011101101000111011110101100010111'
    '111111101000111101110001101110011010',
    '0101010101010101010101010101010101010101010101010101010101010101'
    '010101010101010101010101010101010101'))]


@dataclasses.dataclass(frozen=True)
class Test:
    name: str
    deck: str
    end_time: float
    traces: list
    windows: list
    # What each measurement is, and its unit.
    measurements: dict
    # Takes measurements by name. Returns results by name, and a list of errors.
    check: callable


def scan_bits(contents):
    """The order in which to shift in the bits to be read at each address."""
    by_position = dict(zip(SCAN_POSITIONS, contents))
    # The first bit ends up in the last flip-flop, which must be 0 to select the
    # LUT rather than X for the MUX output. The last selects it for Q too.
    data = ''.join(str(by_position[i]) for i in reversed(range(16)))
    return f'0{data}0'


def pattern(name, node, bits, start, bit_time):
    return (f'v{name} {node} 0 pat ({VDD} 0 {start:.6g} {EDGE:.6g} {EDGE:.6g} '
            f'{bit_time:.6g} b{bits} 0)')


def build_deck(title, ports, contents, addresses, measures, traces, pdk):
    nets = {
        'S0': 's0', 'S1': 's1', 'S2': 's2', 'S3': 's3', 'X': '0',
        'MUX': 'mux', 'Q': 'q', 'CONFIG_IN': 'scan_in',
        'CONFIG_OUT': 'scan_out', 'CLK': 'scan_clk', 'APP_CLK': '0',
        'VPWR': 'vpwr', 'VGND': '0',
    }
    if set(ports) != set(nets):
        raise ValueError(f'expected LutB to have ports {sorted(nets)} but it '
                         f'has {sorted(ports)}; update lut_b_tests.py')
    end = READ_START + len(addresses) * READ_TIME
    lines = [
        f'* {title}',
        f'.lib {pdk}/libs.tech/ngspice/sky130.lib.spice tt',
        '.include dut.sp',
        f'xdut {" ".join(nets[port] for port in ports)} LutB',
        f'vpower vpwr 0 {VDD}',
        'cscan_load scan_out 0 2f',
        pattern('scan_clk', 'scan_clk', '01' * SCAN_BITS + '0', 0,
                SCAN_PERIOD / 2),
        pattern('scan_in', 'scan_in', scan_bits(contents), 0, SCAN_PERIOD),
    ]
    for i in range(4):
        bits = ''.join(str(address >> i & 1) for address in addresses)
        lines.append(pattern(f's{i}', f's{i}', bits, READ_START, READ_TIME))
    lines += [f'.tran 1p {end:.6g}', '.option measure use_lttm=1', *measures,
              spice_client.print_waveforms(t.expression for t in traces),
              '.end', '']
    return '\n'.join(lines)


def input_traces():
    return [Trace('CLK', 'v(scan_clk)'), Trace('CONFIG_IN', 'v(scan_in)'),
            Trace('CONFIG_OUT', 'v(scan_out)'),
            *(Trace(f'S{i}', f'v(s{i})') for i in range(4))]


def read_test(name, contents, addresses, ports, pdk):
    expected = [contents[address] for address in addresses]
    # Xyce centres the edges of patterns on these times.
    starts = [READ_START + i * READ_TIME for i in range(len(addresses))]
    end = starts[-1] + READ_TIME
    toggles = [i for i in range(1, len(addresses))
               if expected[i] != expected[i - 1]]
    measures = [
        f'.measure tran v{i} find v(mux) at={start + READ_TIME - EDGE:.8g}'
        for i, start in enumerate(starts)]
    # When the output last crosses the middle, so glitches count.
    measures += [
        f'.measure tran t{i} when v(mux)={VDD / 2} cross=last '
        f'from={starts[i]:.8g} to={starts[i] + READ_TIME:.8g}'
        for i in toggles]
    measures += [
        f'.measure tran i_scan avg i(vpower) from=0 to={READ_START:.8g}',
        f'.measure tran i_read avg i(vpower) from={READ_START:.8g} '
        f'to={end:.8g}']

    descriptions = {}
    for i, address in enumerate(addresses):
        descriptions[f'v{i}'] = (
            f'MUX at the end of read {i}, of address {address}', 'V')
        if i in toggles:
            descriptions[f't{i}'] = (
                f'When MUX last switches in read {i}, which starts at '
                f'{starts[i] * 1e9:.2f} ns', 's')
    descriptions['i_scan'] = ('Mean current of VPWR source while loading', 'A')
    descriptions['i_read'] = ('Mean current of VPWR source while reading', 'A')

    traces = [
        *input_traces(),
        Trace('MUX', 'v(mux)', is_output=True, expected=tuple(
            (start + READ_TIME - EDGE, bit * VDD)
            for start, bit in zip(starts, expected))),
        # Sources count current that flows into them.
        Trace('Supply current', 'i(vpower)', unit='mA', scale=-1e3),
    ]
    windows = [
        Window('Loading', 0, READ_START),
        Window('Reading each address', READ_START, end,
               width=max(2, len(addresses) / 20),
               ticks=tuple(zip(starts, map(str, addresses)))),
    ]

    def check(measured):
        errors = []
        for i, bit in enumerate(expected):
            volts = measured[f'v{i}']
            if volts is None or abs(volts - bit * VDD) > SETTLED:
                errors.append(f'read {i}, of address {addresses[i]}: expected '
                              f'{bit} but MUX is at {volts} V')
        results = {
            'scan_power_uw': -measured['i_scan'] * VDD * 1e6,
            'read_power_uw': -measured['i_read'] * VDD * 1e6,
        }
        delays = {i: (measured[f't{i}'] - starts[i]) * 1e12
                  for i in toggles if measured[f't{i}'] is not None}
        if delays:
            worst = max(delays, key=delays.get)
            results.update(
                max_delay_ps=delays[worst],
                mean_delay_ps=sum(delays.values()) / len(delays),
                slowest_read=f'{addresses[worst - 1]} to {addresses[worst]}')
        return results, errors

    deck = build_deck(name, ports, contents, addresses, measures, traces, pdk)
    return Test(name, deck, end, traces, windows, descriptions, check)


def buffers_test(ports, pdk):
    # These are nets inside LutB, so renaming them there breaks this.
    half = f'{VDD / 2}'
    clock = f'trig v(scan_clk)={half} rise=1'
    select = f'trig v(s0)={half} rise=1'
    delays = {
        'clk_i_0': f'{clock} targ v(xdut:clk_i_0)={half} fall=1',
        'clk_0': f'{clock} targ v(xdut:clk_0)={half} rise=1',
        'clk_i_1': f'{clock} targ v(xdut:clk_i_1)={half} fall=1',
        'clk_1': f'{clock} targ v(xdut:clk_1)={half} rise=1',
        'mux_s0_b': f'{select} targ v(xdut:mux_s0_b)={half} fall=1 '
                    f'from={READ_START:.8g}',
        'mux_s0': f'{select} targ v(xdut:mux_s0)={half} rise=1 '
                  f'from={READ_START:.8g}',
    }
    measures = [f'.measure tran {k} {v}' for k, v in delays.items()]
    descriptions = {
        name: (f'Delay from {"S0" if "s0" in name else "CLK"} to {name}', 's')
        for name in delays}
    traces = [
        Trace('CLK', 'v(scan_clk)'),
        *(Trace(name, f'v(xdut:{name})', is_output=True)
          for name in delays if 's0' not in name),
        Trace('S0', 'v(s0)'),
        *(Trace(name, f'v(xdut:{name})', is_output=True)
          for name in delays if 's0' in name),
    ]
    clock_rise = SCAN_PERIOD / 2
    select_rise = READ_START + READ_TIME
    windows = [
        Window(title, start - 0.1e-9, start + 0.6e-9, width=1.2,
               ticks=((start, ''),))
        for title, start in (('CLK rises', clock_rise),
                             ('S0 rises', select_rise))]

    def check(measured):
        errors = [f'{name} did not switch' for name in delays
                  if measured[name] is None]
        return {f'{name}_ps': measured[name] * 1e12 for name in delays
                if measured[name] is not None}, errors

    deck = build_deck('buffers', ports, EVEN_ONES, [0, 1], measures, traces,
                      pdk)
    return Test('buffers', deck, READ_START + 2 * READ_TIME, traces, windows,
                descriptions, check)


def make_tests(ports, pdk):
    """Returns the tests for a LutB with the given ports, in order.

    pdk is where the spice_server can find sky130A.
    """
    tests = [
        buffers_test(ports, pdk),
        read_test('read_even_ones', EVEN_ONES, SEQUENTIAL, ports, pdk),
        read_test('read_odd_ones', ODD_ONES, SEQUENTIAL, ports, pdk),
        read_test('read_random', ODD_ONES, RANDOM, ports, pdk),
    ]
    for name, bit in (('one_hot', 1), ('one_cold', 0)):
        for address in range(16):
            contents = [1 - bit] * 16
            contents[address] = bit
            tests.append(read_test(f'{name}_{address}', contents, SEQUENTIAL,
                                   ports, pdk))
    return tests
