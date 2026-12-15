"""The saved description of an analysis (requirements LA-06, LA-09, LA-10).

A named analysis belongs to one Sheet or Report definition and is stored inside
that definition's JSON, in its ``analyses`` list. It holds *settings only*: which
rows to analyse, calculated fields, the chart and its elements, statistics,
trends, uncertainty and labels. It never holds result rows, credentials or
anything read from the target database.

Identity
    Analyses, calculated fields, series and label pins carry stable ids
    (``new_id``). A field is referenced by ``FieldRef``: either the *source*
    field of the query (its output name, which is how every row is keyed) or a
    calculated field by its id. Display labels are separate, so renaming a
    label or translating a caption never breaks a reference.

Versioning
    ``ANALYSIS_VERSION`` is written with every analysis. A definition without
    ``analyses`` (every definition saved before this feature) loads unchanged.
    An analysis written by a newer release (higher version) is kept verbatim
    and reported as not editable here, instead of being dropped or misread.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import secrets
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ANALYSIS_VERSION = 1

Scope = Literal["all", "page", "selected"]
ChartType = Literal["column", "bar", "pie", "line", "histogram", "scatter"]
Aggregate = Literal["none", "sum", "mean", "median", "min", "max", "count"]
TrendKind = Literal[
    "none",
    "linear",
    "logarithmic",
    "exponential",
    "power",
    "polynomial",
    "moving_average",
]
UncertaintyKind = Literal[
    "none",  # nothing drawn; an absent uncertainty is never treated as zero
    "fixed",  # +/- a constant amount, in the unit of the value
    "percent",  # +/- a percentage of the magnitude of the value
    "column",  # +/- the value of another field (symmetric)
    "columns",  # minus one field, plus another (asymmetric)
    "bounds",  # explicit lower and upper endpoint fields
    "sd",  # sample standard deviation of the replicates in the group
    "sem",  # standard error of the mean of the replicates
    "ci",  # two-sided Student-t confidence interval for the mean
]
LabelMode = Literal["none", "all", "last", "extrema", "pinned"]
LabelContent = Literal[
    "value", "category", "percent", "category_value_percent", "field"
]


def new_id(prefix: str) -> str:
    """Return a short random id such as ``an_3f9c2a1b`` (stable once assigned)."""
    return f"{prefix}_{secrets.token_hex(4)}"


class FieldRef(BaseModel):
    """A reference to a column of the result: a query field or a calculated one."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["source", "formula"] = "source"
    # ``source``: the query's output name. ``formula``: the id of a FormulaField.
    ref: str

    @classmethod
    def source(cls, name: str) -> FieldRef:
        return cls(kind="source", ref=name)

    @classmethod
    def formula(cls, formula_id: str) -> FieldRef:
        return cls(kind="formula", ref=formula_id)


class FormulaField(BaseModel):
    """A calculated column: an expression over other fields of the same row."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("f"))
    # The name used for this field in other expressions and as its key in rows.
    name: str = Field(min_length=1, max_length=80)
    expression: str = Field(min_length=1, max_length=8192)
    unit: str = ""
    label: str = ""  # display caption; the name is shown when empty


class Uncertainty(BaseModel):
    """How the uncertainty of a series (or of X) is obtained and interpreted."""

    model_config = ConfigDict(extra="forbid")

    kind: UncertaintyKind = "none"
    amount: float | None = None  # ``fixed``: the amount; ``percent``: the percentage
    minus: FieldRef | None = None  # ``column``/``columns``: lower extent field
    plus: FieldRef | None = None  # ``columns``: upper extent field
    lower: FieldRef | None = None  # ``bounds``: lower endpoint field
    upper: FieldRef | None = None  # ``bounds``: upper endpoint field
    level: float = Field(default=0.95, gt=0, lt=1)  # ``ci`` only
    band: bool = False  # line series: draw a shaded band instead of bars


class Trend(BaseModel):
    """A fitted model or smoother drawn over one series."""

    model_config = ConfigDict(extra="forbid")

    kind: TrendKind = "none"
    degree: int = Field(default=2, ge=1, le=6)  # polynomial
    period: int = Field(default=3, ge=2, le=1000)  # moving average, in observations
    show_equation: bool = True
    show_r2: bool = True


class LabelPin(BaseModel):
    """A label kept on one data point, identified by the row key (never by position)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("p"))
    key: str  # canonical row key, or the group key for an aggregated point
    dx: float = 0.0  # manual offset from the automatic position, in pixels
    dy: float = 0.0


class Labels(BaseModel):
    """Data labels of one series."""

    model_config = ConfigDict(extra="forbid")

    mode: LabelMode = "none"
    content: LabelContent = "value"
    field: FieldRef | None = None  # ``content == "field"``
    decimals: int | None = Field(default=None, ge=0, le=12)
    show_unit: bool = True
    pins: list[LabelPin] = Field(default_factory=list)


class Series(BaseModel):
    """One plotted series: a value field, its aggregate and its decorations."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("s"))
    y: FieldRef
    name: str = ""  # legend caption; derived from the field when empty
    aggregate: Aggregate = "none"
    trend: Trend = Field(default_factory=Trend)
    uncertainty: Uncertainty = Field(default_factory=Uncertainty)
    labels: Labels = Field(default_factory=Labels)


class Axis(BaseModel):
    """Title, unit and scale of one axis."""

    model_config = ConfigDict(extra="forbid")

    title: str = ""
    unit: str = ""
    log: bool = False
    show_title: bool = True


class Elements(BaseModel):
    """What the **Chart elements** button switches on and off."""

    model_config = ConfigDict(extra="forbid")

    title: bool = True
    legend: bool = True
    gridlines: bool = True
    labels: bool = True
    trend: bool = True
    error_bars: bool = True


class Chart(BaseModel):
    """The chart of an analysis."""

    model_config = ConfigDict(extra="forbid")

    type: ChartType = "column"
    title: str = ""
    x: FieldRef | None = None  # category, numeric or date/time field
    x_label: FieldRef | None = None
    x_keys: list[FieldRef] = Field(default_factory=list)
    split_by: FieldRef | None = None  # one series per distinct value of this field
    series: list[Series] = Field(default_factory=list)
    x_axis: Axis = Field(default_factory=Axis)
    y_axis: Axis = Field(default_factory=Axis)
    x_uncertainty: Uncertainty = Field(default_factory=Uncertainty)  # scatter only
    bins: int = Field(default=10, ge=1, le=500)  # histogram
    pie_series: str | None = None  # id of the series shown by a pie
    elements: Elements = Field(default_factory=Elements)


class Statistics(BaseModel):
    """What the Statistics tab reports."""

    model_config = ConfigDict(extra="forbid")

    fields: list[FieldRef] = Field(default_factory=list)  # empty = numeric fields
    group_by: list[FieldRef] = Field(default_factory=list)
    percentiles: list[float] = Field(default_factory=lambda: [0.25, 0.75])

    @model_validator(mode="after")
    def _percentiles_are_fractions(self) -> Statistics:
        if any(not 0 <= p <= 1 for p in self.percentiles):
            raise ValueError(
                tr("model.percentiles_are_fractions_between_0_and_1_2e0332")
            )
        return self


class Sensitivity(BaseModel):
    """**Vary an input**: recompute one formula while one of its inputs changes."""

    model_config = ConfigDict(extra="forbid")

    formula_id: str  # the calculated field that is recomputed
    input: FieldRef  # the numeric input that varies
    baseline_key: str | None = (
        None  # row whose other inputs are held; first row if None
    )
    lower: float
    upper: float
    points: int = Field(default=11, ge=2, le=1001)

    @model_validator(mode="after")
    def _bounds_ordered(self) -> Sensitivity:
        if not self.lower < self.upper:
            raise ValueError(tr("model.the_lower_bound_must_be_below_the_d81b47"))
        return self


class AnalysisSpec(BaseModel):
    """A named analysis of one Sheet or Report."""

    # Unknown keys are kept: a later minor release may add settings.
    model_config = ConfigDict(extra="allow")

    id: str = Field(default_factory=lambda: new_id("an"))
    version: int = ANALYSIS_VERSION
    name: str = Field(default="Analysis", min_length=1, max_length=200)
    scope: Scope = "all"
    formulas: list[FormulaField] = Field(default_factory=list)
    chart: Chart = Field(default_factory=Chart)
    statistics: Statistics = Field(default_factory=Statistics)
    sensitivity: Sensitivity | None = None
    # The view the analysis was saved with: search text, per-column filters and
    # sort in the editor's own format. Parameters are not stored: an analysis
    # reopens on the current data and prompts.
    search: str = ""
    column_filters: dict[str, Any] = Field(default_factory=dict)
    sort: list[dict[str, Any]] = Field(default_factory=list)
    # Durable row selection (canonical keys); only kept when a stable key exists.
    selected_keys: list[str] = Field(default_factory=list)
    refresh_seconds: int = Field(default=10, ge=0, le=3600)  # 0 = no timed reread

    @property
    def editable(self) -> bool:
        """False for an analysis written by a newer release than this one."""
        return self.version <= ANALYSIS_VERSION

    def formula_by_id(self, formula_id: str) -> FormulaField | None:
        return next((f for f in self.formulas if f.id == formula_id), None)


class AnalysisProblem(ValueError):
    """An analysis refers to something that does not exist or cannot work."""


def check_analyses(
    analyses: list[AnalysisSpec], source_fields: list[str] | None
) -> None:
    """Raise :class:`AnalysisProblem` unless every analysis is self-consistent.

    Checked: unique ids and names, formula names that neither repeat nor shadow
    a query field, references that resolve, and a formula graph without cycles.
    Analyses from a newer version are only checked for unique ids. Pass
    ``source_fields=None`` when the query's fields are not known in advance
    (custom SQL): references to query fields are then accepted as written.
    """
    from dbvisual.app.analysis.fields import FormulaCycle, evaluation_order

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for analysis in analyses:
        if analysis.id in seen_ids:
            raise AnalysisProblem(
                tr(
                    "model.two_analyses_share_the_id_analysis_id_989a0a",
                    analysis_id=analysis.id,
                )
            )
        seen_ids.add(analysis.id)
        if not analysis.editable:
            continue
        where = f"Analysis {analysis.name!r}"
        if analysis.name in seen_names:
            raise AnalysisProblem(
                tr(
                    "model.two_analyses_are_named_analysis_name_r_1275bf",
                    analysis_name=analysis.name,
                )
            )
        seen_names.add(analysis.name)

        names = [f.name for f in analysis.formulas]
        ids = [f.id for f in analysis.formulas]
        if len(set(names)) != len(names) or len(set(ids)) != len(ids):
            raise AnalysisProblem(
                tr(
                    "model.where_calculated_columns_need_unique_names_7bcafb",
                    where=where,
                )
            )
        shadowed = sorted(set(names) & set(source_fields or []))
        if shadowed:
            raise AnalysisProblem(
                tr(
                    "model.where_a_calculated_column_cannot_reuse_the_296506",
                    where=where,
                    join_shadowed=", ".join(shadowed),
                )
            )
        try:
            evaluation_order(analysis.formulas, source_fields)
        except FormulaCycle as exc:
            raise AnalysisProblem(f"{where}: {exc}") from None

        def resolve(ref: FieldRef | None, what: str) -> None:
            if ref is None:
                return
            known = source_fields if ref.kind == "source" else ids
            if known is not None and ref.ref not in known:
                raise AnalysisProblem(
                    tr(
                        "model.where_what_refers_to_the_unknown_field_e6d8e7",
                        where=where,
                        what=what,
                        ref_ref=ref.ref,
                    )
                )

        chart = analysis.chart
        resolve(chart.x, "the X axis")
        resolve(chart.split_by, "the series split")
        series_ids = [s.id for s in chart.series]
        if len(set(series_ids)) != len(series_ids):
            raise AnalysisProblem(
                tr("model.where_series_need_unique_ids_695b53", where=where)
            )
        if chart.pie_series is not None and chart.pie_series not in series_ids:
            raise AnalysisProblem(
                tr("model.where_the_pie_refers_to_an_unknown_3c9736", where=where)
            )
        for series in chart.series:
            resolve(series.y, "a series")
            for part in ("minus", "plus", "lower", "upper"):
                resolve(getattr(series.uncertainty, part), "an uncertainty")
            resolve(series.labels.field, "a data label")
        for part in ("minus", "plus", "lower", "upper"):
            resolve(getattr(chart.x_uncertainty, part), "the X uncertainty")
        for ref in [*analysis.statistics.fields, *analysis.statistics.group_by]:
            resolve(ref, "the statistics")
        if analysis.sensitivity is not None:
            if analysis.sensitivity.formula_id not in ids:
                raise AnalysisProblem(
                    tr(
                        "model.where_the_sensitivity_refers_to_an_unknown_93a6f4",
                        where=where,
                    )
                )
            resolve(analysis.sensitivity.input, "the varied input")
