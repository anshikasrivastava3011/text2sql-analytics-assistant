"""Heuristic chart selection + Plotly figure builder."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import plotly.express as px
from pandas.api.types import is_datetime64_any_dtype, is_numeric_dtype

_DATE_HINTS = ("date", "month", "week", "day", "year", "quarter", "time")


@dataclass
class ChartSpec:
    kind: str  # metric | line | bar | scatter | table
    x: str | None = None
    y: str | None = None
    color: str | None = None


def _is_time(df: pd.DataFrame, col: str) -> bool:
    if is_datetime64_any_dtype(df[col]):
        return True
    if is_numeric_dtype(df[col]) or not any(h in col.lower() for h in _DATE_HINTS):
        return False
    try:
        pd.to_datetime(df[col].dropna().head(20))
        return True
    except (ValueError, TypeError):
        return False


def suggest_chart(df: pd.DataFrame) -> ChartSpec:
    if df.empty:
        return ChartSpec("table")
    num = [c for c in df.columns if is_numeric_dtype(df[c]) and not _is_time(df, c)]
    other = [c for c in df.columns if c not in num]
    if len(df) == 1 and len(num) == 1 and len(df.columns) == 1:
        return ChartSpec("metric", y=num[0])
    if not num:
        return ChartSpec("table")
    time_cols = [c for c in other if _is_time(df, c)]
    if time_cols and len(df) > 1:
        color = next((c for c in other if c != time_cols[0] and df[c].nunique() <= 8), None)
        return ChartSpec("line", x=time_cols[0], y=num[0], color=color)
    if other and len(df) <= 30:
        return ChartSpec("bar", x=other[0], y=num[0])
    if len(num) >= 2 and len(df) > 1:
        return ChartSpec("scatter", x=num[0], y=num[1])
    return ChartSpec("table")


def build_figure(df: pd.DataFrame, spec: ChartSpec):
    """Return a Plotly figure, or None when a chart adds nothing (table/metric)."""
    if spec.kind not in ("line", "bar", "scatter"):
        return None
    d = df.copy()
    if spec.kind == "line":
        d[spec.x] = pd.to_datetime(d[spec.x])
        d = d.sort_values(spec.x)
        fig = px.line(d, x=spec.x, y=spec.y, color=spec.color, markers=True)
    elif spec.kind == "bar":
        fig = px.bar(d, x=spec.x, y=spec.y)
    else:
        fig = px.scatter(d, x=spec.x, y=spec.y)
    fig.update_layout(margin=dict(l=10, r=10, t=30, b=10), height=380)
    return fig
