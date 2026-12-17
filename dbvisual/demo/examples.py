"""The ready-to-use examples of the sample database: a small manifest.

:func:`definitions` returns every sheet and report of the examples, built for
the connection the sample database was registered under. :data:`ENTRIES` is
what the example chooser lists: for each example, what to open and where its
data can be seen. :func:`tonal_notebook` is the notebook of the last example.

The formulas of an example are ordinary calculated columns of its saved
analysis, so they can be read and edited under **Analyze → Formulas**. SQL is
used only for what a row formula cannot do: joins and sums, in views that keep
their key.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import MetaData

from dbvisual.app.analysis.model import (
    AnalysisSpec,
    Axis,
    Chart,
    FieldRef,
    FormulaField,
    LabelPin,
    Labels,
    Sensitivity,
    Series,
    Statistics,
    Trend,
    Uncertainty,
)
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportParam, ReportSpec
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.core.queryspec import AvailableValues
from dbvisual.notebook.document import Cell, Notebook

APPLICATION = "DBVisual Demo"
NOTEBOOK = "Tonal component"

src = FieldRef.source


@dataclass(frozen=True)
class Definition:
    """One sheet or report of the examples."""

    key: str  # stable name used by ENTRIES
    kind: str  # "sheet" or "report"
    name: str
    model: Any


@dataclass(frozen=True)
class Entry:
    """One line of the example chooser."""

    title: str
    origin: str  # "synthetic" or "workbook": shown as a label
    summary: str
    open_key: str  # the definition opened by **Open**
    analysis: str  # the saved analysis shown when it opens ("" for none)
    data_key: str  # the sheet opened by **Open data**
    notebook: bool = False  # **Open** leads to the notebook instead


ENTRIES = [
    Entry(
        "Measured T20",
        "synthetic",
        "Compare mean T20 before and after treatment in each third-octave band. The "
        "frequency axis is logarithmic. Error bars show the sample standard deviation "
        "of three measurements.",
        "ac_sheet",
        "Mean T20 by band",
        "ac_sheet",
    ),
    Entry(
        "Room treatment — SQLite formulas",
        "workbook",
        "Change a surface area or an absorption coefficient. Compare the predicted "
        "reverberation time (T60) before and after treatment with the two target "
        "curves.",
        "rt_report",
        "T60 and targets",
        "rt_sheet",
    ),
    Entry(
        "Optical filters and calibration",
        "synthetic",
        "Calculate transmittance from incident and transmitted power. Overlay the "
        "spectra, vary the incident power and inspect the uncertainty on both axes of "
        "the calibration plot.",
        "op_sheet",
        "Transmittance",
        "op_sheet",
    ),
    Entry(
        "Sales, costs and margins",
        "synthetic",
        "Edit the quantity on a sale. Check the revenue for its area and the "
        "production cost and gross margin for its product. Open the sales behind a "
        "total.",
        "sales_sheet",
        "Revenue by sales area",
        "sales_sheet",
    ),
    Entry(
        "Purchases by supplier area",
        "synthetic",
        "Group material purchases by supplier area. These amounts are separate from "
        "the production costs used to calculate sales margins.",
        "purchases_report",
        "Purchases by supplier area",
        "purchases_sheet",
    ),
    Entry(
        "Discount impact — Python notebook",
        "synthetic",
        "Calculate how many more units you need to sell to keep the same gross margin "
        "after a 10% discount. Change the discount, period or area and run the "
        "notebook again.",
        "sales_input",
        "",
        "sales_sheet",
        notebook=True,
    ),
    Entry(
        "Tonal component — Python notebook",
        "synthetic",
        "The notebook flags a third-octave band when its level exceeds both adjacent "
        "bands by at least 5 dB. Compare each candidate with the equal-loudness "
        "contours before assessing a tonal component.",
        "tn_report",
        "",
        "tn_sheet",
        notebook=True,
    ),
]


def _number_equals(value: float) -> dict[str, Any]:
    return {"filterType": "number", "type": "equals", "filter": value}


def _frequency_axis() -> Axis:
    return Axis(title="Frequency", unit="Hz", log=True)


# -- measured T20 -------------------------------------------------------------------


def _acoustics(connection_id: int, metadata: MetaData) -> list[Definition]:
    def mean_by_band(name: str, kind: str, filters: dict[str, Any]) -> AnalysisSpec:
        return AnalysisSpec(
            name=name,
            column_filters=filters,
            chart=Chart(
                type="line",
                title="Mean T20 by band",
                x=src("ac_band_centre_hz"),
                split_by=src("ac_treatment_name"),
                x_axis=_frequency_axis(),
                y_axis=Axis(title="T20", unit="s"),
                series=[
                    Series(
                        y=src("t20_s"),
                        name="T20",
                        aggregate="mean",
                        uncertainty=Uncertainty(kind=kind),
                    )
                ],
            ),
            statistics=Statistics(
                fields=[src("t20_s")],
                group_by=[src("ac_treatment_name"), src("ac_band_centre_hz")],
            ),
        )

    position_one = {"ac_position_position_id": _number_equals(1)}
    sheet = SheetSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata,
            "ac_t20",
            ["replicate", "t20_s"],
            ["ac_position", "ac_treatment", "ac_band"],
        ),
        analyses=[
            mean_by_band("Mean T20 by band", "sd", position_one),
            mean_by_band(
                "One replicate: no error bar",
                "sd",
                {**position_one, "replicate": _number_equals(1)},
            ),
            mean_by_band("Mean T20 with 95% interval", "ci", position_one),
        ],
    )
    report = ReportSpec(
        connection_id=connection_id,
        source="custom",
        custom_sql=(
            "SELECT t.measurement_id, r.name AS room, p.label AS position,\n"
            "       tr.name AS treatment, b.band_order, b.centre_hz, t.replicate,\n"
            "       t.t20_s\n"
            "FROM ac_t20 t\n"
            "JOIN ac_position p ON p.position_id = t.position_id\n"
            "JOIN ac_room r ON r.room_id = p.room_id\n"
            "JOIN ac_treatment tr ON tr.treatment_id = t.treatment_id\n"
            "JOIN ac_band b ON b.band_id = t.band_id\n"
            "WHERE r.name = :room\n"
            "ORDER BY t.measurement_id"
        ),
        params=[
            ReportParam(
                name="room",
                label="Room",
                default="Lecture room A",
                required=True,
                available=AvailableValues(
                    source="query", query="SELECT name, name FROM ac_room ORDER BY name"
                ),
            )
        ],
        key_fields=["measurement_id"],
        analyses=[
            AnalysisSpec(
                name="Room mean by band",
                chart=Chart(
                    type="line",
                    title="Mean T20 of the room",
                    x=src("centre_hz"),
                    split_by=src("treatment"),
                    x_axis=_frequency_axis(),
                    y_axis=Axis(title="T20", unit="s"),
                    series=[
                        Series(
                            y=src("t20_s"),
                            name="T20",
                            aggregate="mean",
                            uncertainty=Uncertainty(kind="ci"),
                        )
                    ],
                ),
                statistics=Statistics(
                    fields=[src("t20_s")], group_by=[src("treatment")]
                ),
            )
        ],
    )
    return [
        Definition("ac_sheet", "sheet", "T20 measurements", sheet),
        Definition("ac_report", "report", "T20 by room", report),
    ]


# -- room treatment -------------------------------------------------------------------

#: The calculated columns of the prediction, in the order of the worked example.
ROOM_FORMULAS = [
    ("total_absorption_m2", "fixed_absorption_m2 + mobile_absorption_m2", "m²"),
    ("t60_s", "0.16 * volume_m3 / (fixed_absorption_m2 + mobile_absorption_m2)", "s"),
    ("target_2khz_s", "target_k * volume_m3 ** (1 / 9)", "s"),
    ("target_summary_s", "target_2khz_s * target_summary_factor", "s"),
    ("target_s", "target_2khz_s * target_delta_factor", "s"),
    ("t60_minus_target_s", "t60_s - target_s", "s"),
    # The workbook's own diagnostic, kept for comparison; not a required area.
    ("workbook_s_times_a", "0.16 * volume_m3 / t60_minus_target_s", "m²"),
    ("mean_alpha", "fixed_absorption_m2 / surface_total_m2", ""),
    ("room_constant_m2", "surface_total_m2 * mean_alpha / (1 - mean_alpha)", "m²"),
]

LEVEL_FORMULAS = [
    ("mean_alpha", "fixed_absorption_m2 / surface_total_m2", ""),
    ("room_constant_m2", "surface_total_m2 * mean_alpha / (1 - mean_alpha)", "m²"),
    (
        "level_db",
        "sound_power_level_db + 10 * log10(directivity / "
        "(four_pi_approx * distance_m ** 2) + 4 / room_constant_m2)",
        "dB",
    ),
    (
        "level_at_1m_db",
        "sound_power_level_db + 10 * log10(directivity / four_pi_approx "
        "+ 4 / room_constant_m2)",
        "dB",
    ),
    (
        "doubling_reference_db",
        "level_at_1m_db - 6 * log(distance_m) / log(2)",
        "dB",
    ),
]

CALIBRATION_FORMULAS = [
    ("pressure_pa", "pressure_reference_pa * 10 ** (pressure_level_db / 20)", "Pa"),
    ("power_w", "power_factor * pressure_pa ** 2 * distance_m ** 2", "W"),
    ("power_level_db", "10 * log10(power_w / 1e-12)", "dB"),
]


def _formulas(items: list[tuple[str, str, str]]) -> list[FormulaField]:
    return [
        FormulaField(name=name, expression=expression, unit=unit)
        for name, expression, unit in items
    ]


def _room(connection_id: int, metadata: MetaData) -> list[Definition]:
    absorption = FormulaField(
        name="absorption_m2", expression="rt_surface_area_m2 * alpha", unit="m²"
    )
    sheet = SheetSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata, "rt_surface_band", ["alpha"], ["rt_surface", "rt_band"]
        ),
        analyses=[
            AnalysisSpec(
                name="Fixed absorption by band",
                formulas=[absorption],
                chart=Chart(
                    type="column",
                    title="Fixed absorption area",
                    x=src("rt_band_centre_hz"),
                    split_by=src("rt_surface_scenario"),
                    x_axis=Axis(title="Octave band", unit="Hz"),
                    y_axis=Axis(title="Absorption area", unit="m²"),
                    series=[
                        Series(
                            y=FieldRef.formula(absorption.id),
                            name="Sum of area × alpha",
                            aggregate="sum",
                        )
                    ],
                ),
                statistics=Statistics(
                    fields=[FieldRef.formula(absorption.id)],
                    group_by=[src("rt_surface_scenario"), src("rt_band_centre_hz")],
                ),
            )
        ],
    )

    prediction = _formulas(ROOM_FORMULAS)
    by_name = {f.name: f for f in prediction}

    def formula(name: str) -> FieldRef:
        return FieldRef.formula(by_name[name].id)

    report = ReportSpec(
        connection_id=connection_id,
        source="custom",
        custom_sql=(
            "SELECT * FROM rt_prediction\n"
            "WHERE occupied_fraction = :occupied_fraction\n"
            "ORDER BY scenario, band_order"
        ),
        params=[
            ReportParam(
                name="occupied_fraction",
                label="Occupied fraction of the 35 places",
                type="float",
                default=1,
                required=True,
                available=AvailableValues(
                    source="manual",
                    items=[
                        {"value": v, "label": f"{v:.0%}"}
                        for v in (1, 0.75, 0.5, 0.25, 0)
                    ],
                ),
            )
        ],
        key_fields=["scenario", "occupancy_id", "band_id"],
        analyses=[
            AnalysisSpec(
                name="T60 and targets",
                formulas=prediction,
                chart=Chart(
                    type="line",
                    title="Predicted reverberation time",
                    x=src("centre_hz"),
                    split_by=src("scenario_title"),
                    x_axis=_frequency_axis(),
                    y_axis=Axis(title="Time", unit="s"),
                    series=[
                        Series(y=formula("t60_s"), name="Predicted T60"),
                        Series(y=formula("target_s"), name="Target (difference table)"),
                        Series(y=formula("target_summary_s"), name="Target (summary)"),
                    ],
                ),
                statistics=Statistics(
                    fields=[formula("t60_s"), formula("t60_minus_target_s")],
                    group_by=[src("scenario_title")],
                ),
            )
        ],
    )

    level = _formulas(LEVEL_FORMULAS)
    level_by_name = {f.name: f for f in level}
    distance = ReportSpec(
        connection_id=connection_id,
        source="custom",
        custom_sql=(
            "SELECT * FROM rt_level_at_distance\nORDER BY scenario, distance_id, band_order"
        ),
        key_fields=["scenario", "distance_id", "band_id"],
        analyses=[
            AnalysisSpec(
                name="Level and distance at 500 Hz",
                formulas=level,
                column_filters={"centre_hz": _number_equals(500)},
                chart=Chart(
                    type="line",
                    title="Sound pressure level and distance, 500 Hz",
                    x=src("distance_m"),
                    split_by=src("scenario_title"),
                    x_axis=Axis(title="Distance", unit="m", log=True),
                    y_axis=Axis(title="Level", unit="dB"),
                    series=[
                        Series(
                            y=FieldRef.formula(level_by_name["level_db"].id),
                            name="Room model",
                        ),
                        Series(
                            y=FieldRef.formula(
                                level_by_name["doubling_reference_db"].id
                            ),
                            name="−6 dB per doubling",
                        ),
                    ],
                ),
            )
        ],
    )
    calibration = ReportSpec(
        connection_id=connection_id,
        source="custom",
        custom_sql="SELECT * FROM rt_calibration ORDER BY calibration_id",
        key_fields=["calibration_id"],
        analyses=[
            AnalysisSpec(
                name="Pressure and power",
                formulas=_formulas(CALIBRATION_FORMULAS),
            )
        ],
    )
    return [
        Definition("rt_sheet", "sheet", "Room surfaces and coefficients", sheet),
        Definition("rt_report", "report", "Predicted reverberation time", report),
        Definition("rt_distance", "report", "Sound level and distance", distance),
        Definition("rt_calibration", "report", "Pressure and power", calibration),
    ]


# -- optics ---------------------------------------------------------------------------


def measurement_form(connection_id, metadata, source_id, analyses):
    from dbvisual.app.form_service import FormElement, FormSpec
    from dbvisual.app.query_builder import build_queryspec

    plot = next(
        (a for a in analyses if any(f.name == "transmittance_pct" for f in a.formulas)),
        None,
    )
    blocks = []
    common = dict(source_definition_id=source_id)
    if plot:
        common["analysis_id"] = plot.id
        blocks.extend(
            [
                FormElement(
                    id="transmittance",
                    kind="summary",
                    label="Mean transmittance",
                    field="transmittance_pct",
                    aggregation="avg",
                    row=0,
                    indicator=dict(
                        display="gauge",
                        unit="%",
                        precision=2,
                        reference=50,
                        bands=[
                            dict(
                                name="< 45%",
                                lower=0,
                                upper=45,
                                include_upper=False,
                                color="orange",
                            ),
                            dict(name="45–55%", lower=45, upper=55, color="green"),
                            dict(
                                name="> 55%",
                                lower=55,
                                upper=100,
                                include_lower=False,
                                color="orange",
                            ),
                        ],
                    ),
                    **common,
                ),
                FormElement(
                    id="spectrum", kind="chart", label="Transmittance", row=1, **common
                ),
            ]
        )
    blocks.append(FormElement(id="measurements", kind="table", row=2, **common))
    return FormSpec(
        connection_id=connection_id,
        mode="results",
        layout=blocks,
        spec=build_queryspec(
            metadata,
            "op_spectrum",
            ["wavelength_nm", "transmitted_mw", "incident_mw"],
            [],
        ),
    )


def _optics(connection_id: int, metadata: MetaData) -> list[Definition]:
    transmittance = FormulaField(
        name="transmittance_pct",
        expression="100 * transmitted_mw / incident_mw",
        unit="%",
    )
    sheet = SheetSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata,
            "op_spectrum",
            ["wavelength_nm", "incident_mw", "transmitted_mw"],
            ["op_sample"],
        ),
        analyses=[
            AnalysisSpec(
                name="Transmittance",
                formulas=[transmittance],
                chart=Chart(
                    type="line",
                    title="Transmittance spectra",
                    x=src("wavelength_nm"),
                    split_by=src("op_sample_label"),
                    x_axis=Axis(title="Wavelength", unit="nm"),
                    y_axis=Axis(title="Transmittance", unit="%"),
                    series=[
                        Series(
                            y=FieldRef.formula(transmittance.id), name="Transmittance"
                        )
                    ],
                ),
                # Row 1 is 10 mW incident and 5 mW transmitted: 50 %. With the
                # incident power at 20 mW the same reading is 25 %.
                sensitivity=Sensitivity(
                    formula_id=transmittance.id,
                    input=src("incident_mw"),
                    baseline_key="[1]",
                    lower=10,
                    upper=20,
                    points=11,
                ),
            )
        ],
    )
    report = ReportSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata,
            "op_calibration",
            [
                "label",
                "concentration_mg_l",
                "absorbance",
                "concentration_u_mg_l",
                "absorbance_u",
            ],
            [],
        ),
        analyses=[
            AnalysisSpec(
                name="Linear calibration",
                chart=Chart(
                    type="scatter",
                    title="Calibration line",
                    x=src("concentration_mg_l"),
                    x_axis=Axis(title="Concentration", unit="mg/L"),
                    y_axis=Axis(title="Absorbance"),
                    x_uncertainty=Uncertainty(
                        kind="column", minus=src("concentration_u_mg_l")
                    ),
                    series=[
                        Series(
                            y=src("absorbance"),
                            name="Standards",
                            trend=Trend(kind="linear"),
                            uncertainty=Uncertainty(
                                kind="column", minus=src("absorbance_u")
                            ),
                            labels=Labels(
                                mode="pinned",
                                content="field",
                                field=src("label"),
                                pins=[LabelPin(key="[4]")],  # Standard 3
                            ),
                        )
                    ],
                ),
            )
        ],
    )
    return [
        Definition("op_sheet", "sheet", "Filter spectra", sheet),
        Definition("op_report", "report", "Calibration line", report),
    ]


# -- tonal component --------------------------------------------------------------------


def _tonal(connection_id: int, metadata: MetaData) -> list[Definition]:
    sheet = SheetSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata, "tn_level", ["level_db"], ["tn_measurement", "tn_band"]
        ),
    )
    # Every band of the catalogue for every measurement: a band that was not
    # measured is a row with an empty level, not a missing row.
    report = ReportSpec(
        connection_id=connection_id,
        source="custom",
        custom_sql=(
            "SELECT m.measurement_id, m.name AS measurement, b.band_id,\n"
            "       b.band_order, b.centre_hz, l.level_db, m.level_metric,\n"
            "       m.frequency_weighting, m.time_weighting, m.source_state\n"
            "FROM tn_measurement m\n"
            "CROSS JOIN tn_band b\n"
            "LEFT JOIN tn_level l ON l.measurement_id = m.measurement_id\n"
            "                    AND l.band_id = b.band_id\n"
            "ORDER BY m.measurement_id, b.band_order"
        ),
        key_fields=["measurement_id", "band_id"],
        analyses=[
            AnalysisSpec(
                name="Spectra",
                chart=Chart(
                    type="line",
                    title="Minimum band levels",
                    x=src("centre_hz"),
                    split_by=src("measurement"),
                    x_axis=_frequency_axis(),
                    y_axis=Axis(title="Level", unit="dB"),
                    series=[Series(y=src("level_db"), name="Level")],
                ),
            )
        ],
    )
    return [
        Definition("tn_sheet", "sheet", "Band levels", sheet),
        Definition("tn_report", "report", "Third-octave spectra", report),
    ]


def definitions(connection_id: int, metadata: MetaData) -> list[Definition]:
    """Every sheet and report of the examples, for this connection."""
    from dbvisual.demo.sales import definitions as _sales

    return [
        *_acoustics(connection_id, metadata),
        *_room(connection_id, metadata),
        *_optics(connection_id, metadata),
        *_sales(connection_id, metadata),
        *_tonal(connection_id, metadata),
    ]


# -- the notebook -----------------------------------------------------------------------

_INTRO = """# Candidate tonal components in a third-octave spectrum

This notebook reads the **Third-octave spectra** report of the sample database:
minimum band levels in dB of a steady source, linear frequency weighting, slow
time weighting. For every band that has a neighbour on each side it compares the
level with **both** adjacent bands. A band that exceeds each neighbour by at
least 5 dB is marked as a *candidate*.

This is a screening aid. It does not decide whether a tonal correction applies:
that needs the further comparison with the equal-loudness contours and the
conditions of the regulation, on separate evidence. No penalty is assigned here.

Run the cells in order with **Run all**. Change `MEASUREMENT` and run again to
look at another spectrum.
"""

_READ = """spectra = dbv.read("all")
measurements = sorted({(r["measurement_id"], r["measurement"]) for r in spectra})
for number, name in measurements:
    print(number, name)
print(spectra.description)
"""

_SCREEN = """MEASUREMENT = 1    # the measurement_id to screen
THRESHOLD_DB = 5   # a candidate exceeds each neighbour by at least this much

# The whole band catalogue of this measurement, in order of centre frequency.
# A band that was not measured is present with an empty level.
bands = sorted(
    (r for r in spectra if r["measurement_id"] == MEASUREMENT),
    key=lambda r: r["centre_hz"],
)

result = []
for index, band in enumerate(bands):
    lower = bands[index - 1]["level_db"] if index > 0 else None
    upper = bands[index + 1]["level_db"] if index + 1 < len(bands) else None
    level = band["level_db"]
    if level is None:
        outcome, below, above = "not measured", None, None
    elif lower is None or upper is None:
        # The first and last band, or a neighbour without a level.
        outcome, below, above = "not evaluable", None, None
    else:
        # Levels have one decimal: rounding the difference to one decimal
        # removes binary noise such as 4.8999999 for 50.9 - 46.0.
        below = round(level - lower, 1)
        above = round(level - upper, 1)
        candidate = below >= THRESHOLD_DB and above >= THRESHOLD_DB
        outcome = "candidate" if candidate else "no"
    result.append({
        "measurement_id": MEASUREMENT,
        "band_id": band["band_id"],
        "centre_hz": band["centre_hz"],
        "level_db": level,
        "above_lower_db": below,
        "above_upper_db": above,
        "outcome": outcome,
        "candidate_db": level if outcome == "candidate" else None,
    })

candidates = [r for r in result if r["outcome"] == "candidate"]
skipped = [r for r in result if r["outcome"] == "not evaluable"]
print(f"{len(candidates)} candidate band(s), {len(skipped)} band(s) not evaluable")
for r in candidates:
    print(f"  {r['centre_hz']:g} Hz: +{r['above_lower_db']} dB and +{r['above_upper_db']} dB")
"""

_PUBLISH = """dbv.publish(
    "Tonal screening",
    result,
    x="centre_hz",
    y=["level_db", "candidate_db"],
    kind="column",
    title=f"Measurement {MEASUREMENT}: band levels and candidates",
)
"""

_OUTRO = """## What to try

* `MEASUREMENT = 2`: the 1 kHz band is 50.9 dB instead of 51 dB, 4.9 dB above
  its upper neighbour, so there is no candidate.
* `MEASUREMENT = 3`: the 1.25 kHz band was not measured, so the 1 kHz band and
  the 1.6 kHz band cannot be evaluated.
* Open the **Band levels** sheet in another window and change a level. The
  cells that read the data are marked **Stale**: run them again.
"""


def tonal_notebook(report_id: int) -> Notebook:
    """The notebook of the tonal example, bound to its report. No outputs."""
    return Notebook(
        source={"kind": "report", "definition_id": report_id},
        cells=[
            Cell(kind="markdown", source=_INTRO),
            Cell(source=_READ),
            Cell(source=_SCREEN),
            Cell(source=_PUBLISH),
            Cell(kind="markdown", source=_OUTRO),
        ],
    )
