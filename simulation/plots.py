"""Draws the waveforms from a simulation."""

import dataclasses

import numpy as np
from matplotlib.figure import Figure

# These match the gallery that scripts/layouts/gallery.py makes.
SURFACE = '#1a2027'
TEXT = '#dee2e6'
MUTED = '#adb5bd'
GRID = '#343a40'
INPUT = '#adb5bd'
OUTPUT = '#74c0fc'


@dataclasses.dataclass(frozen=True)
class Trace:
    label: str
    # What Xyce should print, such as v(mux).
    expression: str
    unit: str = 'V'
    scale: float = 1
    is_output: bool = False
    # Times and values to mark, where the circuit is expected to be.
    expected: tuple = ()


@dataclasses.dataclass(frozen=True)
class Window:
    """A stretch of time, which gets its own column."""
    title: str
    start: float
    end: float
    width: float = 1  # Relative to the other windows.
    # Times to mark, and labels for them.
    ticks: tuple = ()


def draw(path, title, traces, windows, waveforms):
    """Draws a row for each trace.

    waveforms has a column for the time and then one for each trace.
    """
    heights = [2 if t.is_output else 1 for t in traces]
    widths = [w.width for w in windows]
    figure = Figure(figsize=(3 + 4 * sum(widths), 1.2 + 0.5 * sum(heights)),
                    facecolor=SURFACE, layout='constrained')
    figure.suptitle(title, color=TEXT, fontsize=12)
    axes = figure.subplots(len(traces), len(windows), sharex='col',
                           sharey='row', squeeze=False,
                           height_ratios=heights, width_ratios=widths)
    time = waveforms[:, 0] * 1e9
    for row, trace in enumerate(traces):
        values = waveforms[:, row + 1] * trace.scale
        for column, window in enumerate(windows):
            ax = axes[row, column]
            ax.set_facecolor(SURFACE)
            ax.spines[:].set_visible(False)
            ax.grid(axis='y', color=GRID, linewidth=0.5)
            ax.tick_params(colors=MUTED, labelsize=8, length=0)
            for tick, _ in window.ticks:
                ax.axvline(tick * 1e9, color=GRID, linewidth=0.5)
            ax.plot(time, values, linewidth=1.5 if trace.is_output else 1,
                    color=OUTPUT if trace.is_output else INPUT)
            expected = [(t, value) for t, value in trace.expected
                        if window.start <= t <= window.end]
            if expected:
                x, y = np.array(expected).T
                ax.plot(x * 1e9, y * trace.scale, 'o', markersize=5,
                        clip_on=False,
                        markerfacecolor='none', markeredgecolor=TEXT,
                        label='expected')
                if column == len(windows) - 1:
                    ax.legend(loc='upper left', bbox_to_anchor=(1, 1),
                              fontsize=8, frameon=False, labelcolor=TEXT)
            ax.set_xlim(window.start * 1e9, window.end * 1e9)
        axes[row, 0].set_ylabel(f'{trace.label}\n({trace.unit})', color=TEXT,
                                fontsize=8, rotation=0, ha='right', va='center')
        if trace.unit == 'V':
            low, high = min(0, values.min()), max(1.8, values.max())
            axes[row, 0].set_ylim(low - 0.2, high + 0.2)
            axes[row, 0].set_yticks([0, 1.8])
    for column, window in enumerate(windows):
        axes[0, column].set_title(window.title, color=TEXT, fontsize=9)
        axes[-1, column].set_xlabel('Time (ns)', color=MUTED, fontsize=8)
        if any(label for _, label in window.ticks):
            top = axes[0, column].secondary_xaxis('top')
            top.spines[:].set_visible(False)
            top.set_xticks([t * 1e9 for t, _ in window.ticks],
                           [label for _, label in window.ticks], ha='left')
            top.tick_params(colors=MUTED, labelsize=7, length=0)
    # Without the version, so that the same waveforms give the same file.
    figure.savefig(path, dpi=100, metadata={'Software': None})
