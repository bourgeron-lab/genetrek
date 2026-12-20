"""Describe's figures: an ECDF per numeric property, shares per categorical one.

Built with the same :class:`~genetrek_server.services.compare_figures.FigureStyle`
as Compare's, so "Download figure" gives the same publication export (Arial
7 pt, 0.5 pt lines, Okabe-Ito, sized in mm) and the browser draws it.

An ECDF rather than a box or violin plot: it shows every gene, needs no
smoothing choice, and the vertical gap between two curves is the very thing the
rank test is about.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
import plotly.graph_objects as go

from genetrek_server.services.compare_figures import SCREEN, FigureStyle, _layout

if TYPE_CHECKING:
    from collections.abc import Sequence

    from genetrek_server.backgrounds import Property
    from genetrek_server.services.describe import CategoryResult, Description, Sample

#: The reference curve, behind the sets.
REFERENCE_COLOUR = "#9E9E9E"
#: Most points one curve sends to the browser; a 19,000-gene background is
#: drawn from its quantiles, which a screen cannot tell from every gene.
MAX_POINTS = 1500
#: A positive property spanning more than this ratio (5th to 95th percentile)
#: is drawn on a log axis: gene lengths and mutation rates span orders of
#: magnitude, GC content does not.
LOG_SPREAD = 30.0
#: Most zeros a log axis may leave undrawn.
MAX_ZERO_SHARE = 0.05


def use_log_axis(samples: Sequence[Sample]) -> bool:
    """Whether a property's values call for a log x axis.

    Non-negative values whose positive part spans orders of magnitude: gene
    lengths, mutation rates, expression in TPM. A few zeros (a gene not
    expressed) do not stop it -- the curve then starts at their share, since a
    log axis cannot place 0 -- but more than :data:`MAX_ZERO_SHARE` do.
    """
    values = np.concatenate([s.values for s in samples]) if samples else np.array([])
    values = values[np.isfinite(values)]
    if values.size == 0 or values.min() < 0:
        return False
    positive = values[values > 0]
    if positive.size < values.size * (1 - MAX_ZERO_SHARE):
        return False
    low, high = np.quantile(positive, [0.05, 0.95])
    return bool(high / low > LOG_SPREAD)


def axis_scale(samples: Sequence[Sample], prop: Property) -> str:
    """``linear``, ``log`` or ``log1p``: the property's, or chosen from the values."""
    if prop.scale != "auto":
        return prop.scale
    return "log" if use_log_axis(samples) else "linear"


def ecdf_points(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """x and y of a step ECDF, thinned to at most :data:`MAX_POINTS` points."""
    values = np.sort(values[np.isfinite(values)])
    n = values.size
    if n == 0:
        return values, values
    if n <= MAX_POINTS:
        return values, np.arange(1, n + 1) / n
    levels = np.linspace(0, 1, MAX_POINTS)
    return np.quantile(values, levels), levels


def axis_title(prop: Property) -> str:
    """The name with its unit, unless the name already gives it."""
    if not prop.unit or prop.unit in prop.name:
        return prop.name
    return f"{prop.name} ({prop.unit})"


def ecdf_figure(
    samples: Sequence[Sample],
    prop: Property,
    style: FigureStyle = SCREEN,
) -> go.Figure:
    """One curve per set, coloured, over the reference's grey curve."""
    scale = axis_scale(samples, prop)
    fig = go.Figure()
    colours = iter(style.palette)
    # The reference first, so the sets are drawn on top of it.
    for sample in sorted(samples, key=lambda s: not s.reference):
        x, y = ecdf_points(
            np.log10(1 + sample.values) if scale == "log1p" else sample.values,
        )
        colour = REFERENCE_COLOUR if sample.reference else next(colours)
        median = float(np.median(sample.values)) if sample.values.size else math.nan
        fig.add_trace(
            go.Scatter(
                x=x,
                y=y,
                mode="lines",
                line={
                    "color": colour,
                    "width": style.line_width * (1.5 if sample.reference else 1),
                    "shape": "hv",
                },
                name=f"{sample.label} (n = {sample.values.size:,})",
                hovertemplate=(
                    f"{sample.label}<br>%{{x:.4g}}: %{{y:.0%}} of genes at or "
                    f"below<br>median {median:.4g} {prop.unit}<extra></extra>"
                ),
            ),
        )
    layout = _layout(style, aspect=0.7, margin={"l": 60, "r": 20, "t": 20, "b": 50})
    layout["showlegend"] = True
    layout["legend"] = {
        "orientation": "h",
        "yanchor": "bottom",
        "y": 1.04,
        "x": 0,
        "font": {"size": style.font_size},
    }
    # Room for the legend above the plot, a line per two curves: Plotly does
    # not grow the margin for a legend placed outside it.
    layout["margin"]["t"] = style.font_size * (2 + 1.8 * math.ceil(len(samples) / 2))
    axis = {
        "showline": True,
        "linecolor": "#000",
        "linewidth": style.line_width / 2 if style.export else 1,
        "ticks": "outside",
        "showgrid": not style.export,
        "gridcolor": "#eeeeee",
        "zeroline": False,
    }
    layout["xaxis"] = {
        **axis,
        "title": {
            "text": (
                f"log10(1 + {prop.unit or 'x'}), {prop.name}"
                if scale == "log1p"
                else axis_title(prop)
            ),
        },
        "type": "log" if scale == "log" else "linear",
    }
    layout["yaxis"] = {
        **axis,
        "title": {"text": "Cumulative fraction of genes"},
        "range": [0, 1.02],
        "tickformat": ".0%",
    }
    fig.update_layout(layout)
    return fig


def shares_figure(
    rows: Sequence[CategoryResult],
    description: Description,
    prop: Property,
    style: FigureStyle = SCREEN,
) -> go.Figure:
    """For each value, the share of each set's genes, beside the reference's."""
    values = list(dict.fromkeys(r.value for r in rows))
    fig = go.Figure()
    reference = {r.value: r.share_reference for r in rows if r.set_index == 0}
    fig.add_trace(
        go.Bar(
            y=values,
            x=[reference.get(v, math.nan) for v in values],
            orientation="h",
            name=description.background,
            marker={"color": REFERENCE_COLOUR},
        ),
    )
    for i, (gene_set, colour) in enumerate(
        zip(description.sets, style.palette, strict=False),
    ):
        shares = {r.value: r.share_set for r in rows if r.set_index == i}
        fig.add_trace(
            go.Bar(
                y=values,
                x=[shares.get(v, math.nan) for v in values],
                orientation="h",
                name=gene_set.label,
                marker={"color": colour},
            ),
        )
    top = style.font_size * (3 + 1.4 * (len(description.sets) // 3))
    layout = _layout(style, aspect=0.9, margin={"l": 110, "r": 20, "t": top, "b": 50})
    if style.width is None:
        layout["height"] = max(320, 60 + len(values) * 14 * (len(description.sets) + 1))
    layout["showlegend"] = True
    layout["barmode"] = "group"
    layout["legend"] = {"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0}
    layout["xaxis"] = {
        "title": {"text": f"Share of genes ({prop.name})"},
        "tickformat": ".0%",
        "showline": True,
        "linecolor": "#000",
        "ticks": "outside",
        "showgrid": not style.export,
        "gridcolor": "#eeeeee",
    }
    layout["yaxis"] = {"autorange": "reversed", "type": "category"}
    fig.update_layout(layout)
    return fig


def ecdf_alt_text(samples: Sequence[Sample], prop: Property) -> str:
    """A factual description of an ECDF, for a journal's alt-text field."""
    curves = "; ".join(
        f"{s.label}: {s.values.size:,} genes, median {float(np.median(s.values)):.4g}"
        if s.values.size
        else f"{s.label}: no genes with a value"
        for s in samples
    )
    scale = {
        "log": "logarithmic axis",
        "log1p": "axis log10(1 + x)",
        "linear": "linear axis",
    }[axis_scale(samples, prop)]
    return (
        f"Empirical cumulative distribution of {axis_title(prop)} ({scale}), "
        f"one curve per gene set and one for the reference in grey: {curves}."
    )
