"""Runs BFG's generators and draws a picture of each layout.

For each generator this writes, to the output directory:
  <name>.gds        the layout
  <name>.png        a detailed picture
  <name>.thumb.png  a small one
  <name>.log        what the generator logged
  <name>.json       a summary, which gallery.py reads

Example, from the root of the repository:
  pip install -r scripts/layouts/requirements.txt
  python3 scripts/layouts/render_layouts.py --bfg build/bfg --out /tmp/layouts \
      Sky130Mux LutB

Exits with an error if any generator fails, after trying all of them.
"""

import argparse
import dataclasses
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'vlsir' / 'bindings' / 'python'))

import klayout.db as kdb
import klayout.lay as klay
from vlsir import raw_pb2

# Bump this when pictures of an unchanged layout should be drawn again.
STYLE_VERSION = 1

MAX_PIXELS = 6000        # Longest side of the detailed picture.
MAX_PIXELS_PER_UM = 400  # So that tiny cells don't get enormous pictures.
THUMB_PIXELS = 480


@dataclasses.dataclass(frozen=True)
class Generator:
    name: str
    # Parameters in protobuf text format. Empty means the defaults.
    params: str = ''
    # Shown with the picture. Explain here why params are not the defaults.
    note: str = ''


SMALL = [
    Generator('LayoutDemo'),
    Generator('Sky130Buf'),
    Generator('Sky130Carry1'),
    Generator('Sky130Decap'),
    Generator('Sky130Dfxtp'),
    Generator('Sky130HdMux21'),
    Generator('Sky130InterconnectMux1'),
    Generator('Sky130InterconnectMux2',
              'num_inputs: 7 num_outputs: 2',
              '7 inputs, 2 outputs: the defaults are not valid for this mux.'),
    Generator('Sky130Mux'),
    Generator('Sky130PassiveMux3'),
    Generator('Sky130SimpleTransistor'),
    Generator('Sky130SplitBuffer'),
    Generator('Sky130SwitchComplex'),
    Generator('Sky130Tap'),
    Generator('Sky130TransmissionGate'),
    Generator('Sky130TransmissionGateStack'),
    Generator('Sky130Xor2'),
    Generator('InterconnectWireBlock',
              'channels { name: "2X" bundles { num_wires: 4 tap: true } }',
              'One channel of 4 wires: the default has no wires.'),
]

# These take minutes, so CI gives each its own job. Lut is missing because it
# aborts while routing. ReducedTile and Fabric are missing because they need an
# edge list, bfg_edges.csv, which is not in the repository.
LARGE = [
    Generator('LutB'),
    Generator('S44'),
    Generator('Interconnect',
              'num_rows: 2 num_columns: 4',
              '2 x 4: the default, 8 x 16, needs about 54 GB of memory.'),
    Generator('Slice',
              'num_luts_left: 2 num_luts_right: 2 '
              'interconnect { num_rows: 2 num_columns: 4 }',
              '2 + 2 LUTs and a 2 x 4 interconnect: the defaults need too much '
              'memory.'),
]

GENERATORS = {g.name: g for g in SMALL + LARGE}

# (GDS layer, GDS datatype), name, colour, KLayout fill pattern index, drawn
# from bottom to top. Patterns: 0 is solid, 1 is hollow, others are hatched so
# that lower layers show through. Layers not listed are not drawn.
LAYERS = [
    ((64, 20), 'nwell', 0x4a5568, 1),
    ((65, 20), 'diff', 0x2f9e44, 0),
    ((65, 44), 'tap', 0x74b816, 0),
    ((66, 20), 'poly', 0xe03131, 0),
    ((66, 44), 'licon', 0xced4da, 0),
    ((67, 20), 'li', 0xb197fc, 5),
    ((67, 44), 'mcon', 0xf8f9fa, 0),
    ((68, 20), 'met1', 0x339af0, 4),
    ((68, 44), 'via1', 0xffffff, 0),
    ((69, 20), 'met2', 0xf06595, 8),
    ((69, 44), 'via2', 0xffe066, 0),
    ((70, 20), 'met3', 0x22b8cf, 5),
    ((70, 44), 'via3', 0xffc078, 0),
    ((71, 20), 'met4', 0xfcc419, 4),
    ((71, 44), 'via4', 0xffffff, 0),
    ((72, 20), 'met5', 0xff922b, 8),
]


def library_to_layout(library):
    """Converts a vlsir.raw.Library to a klayout.db.Layout."""
    units = {raw_pb2.MICRO: 1.0, raw_pb2.NANO: 1e-3, raw_pb2.ANGSTROM: 1e-4}
    layout = kdb.Layout()
    layout.dbu = units[library.units]
    cells = {c.name: layout.create_cell(c.name) for c in library.cells}

    for cell_pb in library.cells:
        cell = cells[cell_pb.name]
        for shapes_pb in cell_pb.layout.shapes:
            shapes = cell.shapes(
                layout.layer(shapes_pb.layer.number, shapes_pb.layer.purpose))
            for r in shapes_pb.rectangles:
                x, y = r.lower_left.x, r.lower_left.y
                shapes.insert(kdb.Box(x, y, x + r.width, y + r.height))
            for p in shapes_pb.polygons:
                shapes.insert(
                    kdb.Polygon([kdb.Point(v.x, v.y) for v in p.vertices]))
            for p in shapes_pb.paths:
                shapes.insert(
                    kdb.Path([kdb.Point(v.x, v.y) for v in p.points], p.width))
        for instance in cell_pb.layout.instances:
            # Despite the field's name BFG writes counter-clockwise degrees. See
            # Layout::ToVLSIRLayout.
            degrees = instance.rotation_clockwise_degrees % 360
            if degrees % 90:
                raise ValueError(
                    f'{cell_pb.name}/{instance.name} is rotated by {degrees}')
            transform = kdb.Trans(
                degrees // 90, instance.reflect_vert,
                instance.origin_location.x, instance.origin_location.y)
            cell.insert(kdb.CellInstArray(
                cells[instance.cell.local].cell_index(), transform))
    return layout


def geometry_hash(layout, top):
    """Identifies what is drawn, however it is split into shapes and cells."""
    digest = hashlib.sha256(f'style {STYLE_VERSION}'.encode())
    for info in sorted(layout.layer_infos(),
                       key=lambda i: (i.layer, i.datatype)):
        region = kdb.Region(top.begin_shapes_rec(layout.layer(info)))
        region.merge()
        polygons = sorted(str(p) for p in region.each())
        if polygons:
            digest.update(f'{info.layer}/{info.datatype}:'.encode())
            digest.update(';'.join(polygons).encode())
    return digest.hexdigest()[:20]


def draw(gds_path, top_name, bounds, png_path, thumb_path):
    view = klay.LayoutView()
    view.set_config('background-color', '#101418')
    view.set_config('grid-visible', 'false')
    view.set_config('text-visible', 'false')
    view.set_config('cell-box-visible', 'false')
    index = view.load_layout(str(gds_path), False)
    view.cellview(index).cell_name = top_name
    view.max_hier()

    view.clear_layers()
    for (layer, datatype), name, colour, pattern in LAYERS:
        node = klay.LayerPropertiesNode()
        node.source = f'{layer}/{datatype}@1'
        node.name = name
        node.fill_color = node.frame_color = colour
        node.dither_pattern = pattern
        node.width = 1
        view.insert_layer(view.end_layers(), node)

    margin = 0.02 * max(bounds.width(), bounds.height())
    window = bounds.enlarged(margin, margin)
    longest = max(window.width(), window.height())
    scale = min(MAX_PIXELS / longest, MAX_PIXELS_PER_UM)
    for path, scale in ((png_path, scale), (thumb_path, THUMB_PIXELS / longest)):
        view.save_image_with_options(
            str(path),
            max(1, round(window.width() * scale)),
            max(1, round(window.height() * scale)),
            0, 0, 0.0, window, False)


def log_tail(path, max_lines=15):
    lines = path.read_text(errors='replace').splitlines()
    return '\n'.join(line[:300] for line in lines[-max_lines:])


def run(generator, bfg, library_path, out, timeout_s):
    """Generates and draws one layout. Returns its summary."""
    name = generator.name
    result = {
        'name': name,
        'params': generator.params,
        'note': generator.note,
        'status': 'failed',
    }
    params_path = out / f'{name}.params.pb.txt'
    params_path.write_text(generator.params)
    log_path = out / f'{name}.log'
    env = dict(os.environ)
    if library_path:
        env['LD_LIBRARY_PATH'] = str(library_path)

    prefix = out / name
    start = time.monotonic()
    try:
        with log_path.open('w') as log:
            subprocess.run(
                [str(bfg),
                 '--technology', str(REPO / 'sky130.technology.pb'),
                 '--primitives', str(REPO / 'sky130.primitives.pb'),
                 '--external_circuits', str(REPO / 'sky130hd.pb'),
                 '--run_generator', name,
                 '--params', str(params_path),
                 '--output_library', str(prefix),
                 '--logtostderr'],
                stdout=log, stderr=subprocess.STDOUT, env=env, check=True,
                timeout=timeout_s)
        result['seconds'] = round(time.monotonic() - start, 1)

        library = raw_pb2.Library()
        library.ParseFromString(
            pathlib.Path(f'{prefix}.library.pb').read_bytes())
        layout = library_to_layout(library)
        top = layout.cell(name)
        bounds = top.dbbox()
        if bounds.empty():
            raise ValueError('the layout is empty')

        gds_path = out / f'{name}.gds'
        layout.write(str(gds_path))
        draw(gds_path, name, bounds, out / f'{name}.png',
             out / f'{name}.thumb.png')
        result.update(
            status='ok',
            hash=geometry_hash(layout, top),
            width_um=round(bounds.width(), 3),
            height_um=round(bounds.height(), 3),
            # A generator can succeed even though some nets were not connected.
            unrouted=log_path.read_text(errors='replace').count(
                'Failed to route order'))
    except subprocess.TimeoutExpired:
        result['error'] = f'timed out after {timeout_s} s'
    except subprocess.CalledProcessError as e:
        result['error'] = f'exited with {e.returncode}\n{log_tail(log_path)}'
    except Exception as e:  # So that one bad layout doesn't hide the others.
        result['error'] = f'{type(e).__name__}: {e}'
    finally:
        for suffix in ('library.pb', 'package.pb'):
            pathlib.Path(f'{prefix}.{suffix}').unlink(missing_ok=True)

    (out / f'{name}.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('generators', nargs='+',
                        help='names, or "small", "large" or "all"')
    parser.add_argument('--bfg', type=pathlib.Path, required=True)
    parser.add_argument('--out', type=pathlib.Path, required=True)
    parser.add_argument('--library_path', type=pathlib.Path,
                        help='where to find shared libraries bfg needs')
    parser.add_argument('--timeout', type=float, default=3000,
                        help='seconds to allow each generator')
    args = parser.parse_args()

    groups = {'small': SMALL, 'large': LARGE, 'all': SMALL + LARGE}
    selected = {}
    for name in args.generators:
        if name not in groups and name not in GENERATORS:
            parser.error(f'unknown generator {name}; choose from '
                         f'{", ".join([*groups, *GENERATORS])}')
        for generator in groups.get(name) or [GENERATORS[name]]:
            selected[generator.name] = generator

    args.out.mkdir(parents=True, exist_ok=True)
    failed = False
    in_ci = 'GITHUB_ACTIONS' in os.environ
    for generator in selected.values():
        result = run(generator, args.bfg.resolve(), args.library_path,
                     args.out.resolve(), args.timeout)
        if result['status'] == 'ok':
            print(f'{generator.name}: ok, {result["seconds"]} s, '
                  f'{result["width_um"]} x {result["height_um"]} um, '
                  f'{result["unrouted"]} unrouted', flush=True)
            if result['unrouted'] and in_ci:
                print(f'::warning title={generator.name}::'
                      f'{result["unrouted"]} route orders failed')
        else:
            failed = True
            print(f'{generator.name}: FAILED: {result["error"]}', flush=True)
            if in_ci:
                print(f'::error title={generator.name}::'
                      f'{result["error"].splitlines()[0]}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
