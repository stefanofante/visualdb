"""Numerical methods of live analysis against independent reference values.

Statistics (LA-05), trends (LA-07) and uncertainty (LA-08). The reference
numbers are the ones named in the implementation plan or computed by hand; the
Student-t critical values are the published table values.
"""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from dbvisual.app.analysis.dataset import build_revision
from dbvisual.app.analysis.model import FormulaField
from dbvisual.app.analysis.stats import (
    display,
    quantile,
    sample_sd,
    summarize,
    summarize_revision,
)
from dbvisual.app.analysis.trend import fit, moving_average
from dbvisual.app.analysis.uncertainty import (
    interval,
    replicate_interval,
    sensitivity,
    t_cdf,
    t_critical,
)
from dbvisual.app.numeric import exact_sum

# -- statistics ---------------------------------------------------------------


def test_summary_counts_and_aggregates() -> None:
    values = [3, None, 1, "", "n/a", 2, Decimal("4.5"), 2]
    s = summarize(values, field_name="qty", unit="pcs", percentiles=[0.25, 0.9])
    assert (s.rows, s.valid, s.missing, s.invalid) == (8, 5, 2, 1)
    assert s.sum == Decimal("12.5") and (s.min, s.max) == (1, Decimal("4.5"))
    assert s.mean == Decimal("2.5") and s.median == 2
    assert float(s.sd) == pytest.approx(1.3228756555322954)
    assert s.percentiles[0.25] == 2 and float(s.percentiles[0.9]) == pytest.approx(3.9)
    assert s.unit == "pcs" and s.note == ""


def test_quantile_interpolates_at_n_minus_one_times_p() -> None:
    data = [10, 20, 30, 40]
    assert quantile(data, 0) == 10 and quantile(data, 1) == 40
    assert quantile(data, 0.5) == 25  # position 1.5
    assert quantile(data, 0.25) == Decimal("17.5")  # position 0.75
    assert quantile([Decimal("1.10"), Decimal("1.30")], 0.5) == Decimal("1.20")
    assert quantile([], 0.5) is None
    with pytest.raises(ValueError):
        quantile(data, 1.5)


def test_empty_and_single_observation_are_not_zero() -> None:
    empty = summarize([None, "", "x"], percentiles=[0.5])
    assert (empty.valid, empty.missing, empty.invalid) == (0, 2, 1)
    assert empty.sum is None and empty.mean is None and empty.median is None
    assert empty.percentiles == {0.5: None}
    assert empty.note == "No valid observations."
    assert display(empty.sum) == "–" and display(0) == "0"  # no data vs measured zero

    single = summarize([7])
    assert single.mean == 7 and single.sd is None
    assert single.note == "One observation: no standard deviation."
    assert sample_sd([5]) is None
    assert summarize([]).note == "No rows in this group."


def test_currency_sums_and_differences_stay_exact() -> None:
    x = 10**27
    s = summarize([Decimal(f"{x}.01"), Decimal(f"-{x}.00")])
    assert s.sum == Decimal("0.01") and s.mean == Decimal("0.005")
    # (plain Decimal subtraction would round to 28 digits: use the exact sum)
    assert exact_sum([s.max, -s.min]) == Decimal(f"{2 * x}.01")
    assert summarize([Decimal("0.10")] * 3).sum == Decimal("0.30")
    # Rounding happens only for display.
    assert display(Decimal("1234.56789"), 2) == "1,234.57"
    assert display(Decimal("2.5000")) == "2.5"
    assert display(10**6) == "1,000,000"


def test_statistics_per_group_use_valid_observations_of_that_group() -> None:
    rows = [
        {"id": 1, "band": 500, "t20": 0.80, "d": 1},
        {"id": 2, "band": 500, "t20": 0.84, "d": 1},
        {"id": 3, "band": 500, "t20": 0.88, "d": 0},
        {"id": 4, "band": 1000, "t20": 0.70, "d": 1},
        {"id": 5, "band": 1000, "t20": None, "d": 1},
        {"id": 6, "band": 2000, "t20": None, "d": 1},
    ]
    revision = build_revision(
        rows,
        ["id", "band", "t20", "d"],
        key_fields=["id"],
        formulas=[FormulaField(name="rate", expression="t20 / d", unit="s")],
    )
    groups = summarize_revision(revision, ["t20", "rate"], ["band"], [0.5])
    assert [g.caption for g in groups] == [
        "All rows in scope",
        "band: 500",
        "band: 1000",
        "band: 2000",
    ]
    overall = groups[0].summaries[0]
    assert (overall.rows, overall.valid, overall.missing) == (6, 4, 2)
    band500 = groups[1].summaries[0]
    # The plan's reference: 0.80, 0.84, 0.88 s -> mean 0.84 s, sample sd 0.04 s.
    assert float(band500.mean) == pytest.approx(0.84)
    assert float(band500.sd) == pytest.approx(0.04)
    assert groups[2].summaries[0].sd is None  # one valid replicate
    assert groups[3].summaries[0].note == "No valid observations."
    # The invalid calculated value (division by zero) is counted as invalid.
    rate500 = groups[1].summaries[1]
    assert (rate500.valid, rate500.missing, rate500.invalid) == (2, 0, 1)
    assert rate500.unit == "s"


# -- trends -------------------------------------------------------------------


def test_linear_fit_recovers_the_plan_reference() -> None:
    result = fit("linear", [(1, 3), (2, 5), (4, 9)])
    assert result.ok and result.n == 3
    intercept, slope = result.coefficients
    assert slope == pytest.approx(2) and intercept == pytest.approx(1)
    assert result.r2 == pytest.approx(1) and result.r2_scale == "y"
    assert result.equation == "y = 2 x + 1" and result.domain == (1, 4)
    assert result.points[0] == pytest.approx((1, 3)) and result.points[
        -1
    ] == pytest.approx((4, 9))
    assert result.caption() == "y = 2 x + 1; R² = 1.0000; n = 3"


def test_other_models_recover_their_generating_parameters() -> None:
    xs = [1, 2, 3, 5, 8]
    log = fit("logarithmic", [(x, 2 + 3 * math.log(x)) for x in xs])
    assert log.coefficients == pytest.approx([2, 3]) and log.r2 == pytest.approx(1)
    exp = fit("exponential", [(x, 1.5 * math.exp(0.4 * x)) for x in xs])
    assert exp.coefficients == pytest.approx([1.5, 0.4]) and exp.r2_scale == "ln(y)"
    power = fit("power", [(x, 2.5 * x**1.7) for x in xs])
    assert power.coefficients == pytest.approx([2.5, 1.7])
    cubic = fit("polynomial", [(x, 1 - 2 * x + 0.5 * x**3) for x in xs], degree=3)
    assert cubic.coefficients == pytest.approx([1, -2, 0, 0.5], abs=1e-8)
    assert cubic.r2 == pytest.approx(1)
    # Large, clustered X (dates as elapsed seconds) stays well conditioned.
    far = [(1.7e9 + x, 4 + 0.25 * x - 0.01 * x**2) for x in range(12)]
    quadratic = fit("polynomial", far, degree=2)
    assert quadratic.ok and quadratic.r2 == pytest.approx(1)
    assert quadratic.points[-1][1] == pytest.approx(far[-1][1])


def test_fits_report_exclusions_and_impossible_cases() -> None:
    mixed = fit("power", [(0, 1), (-1, 2), (1, 2), (2, 8), (4, 32), (3, -5)])
    assert mixed.ok and (mixed.n, mixed.excluded) == (3, 3)
    assert mixed.excluded_reason == "x ≤ 0 or y ≤ 0"
    assert "3 excluded (x ≤ 0 or y ≤ 0)" in mixed.caption()

    too_few = fit("linear", [(2, 1), (2, 3), (2, 5)])
    assert not too_few.ok and "2 distinct X values (1 available)" in too_few.message
    assert not fit("polynomial", [(1, 1), (2, 4), (3, 9)], degree=3).ok
    assert not fit("exponential", [(1, -1), (2, -2)]).ok

    flat = fit("linear", [(1, 5), (2, 5), (3, 5)])
    assert flat.ok and flat.r2 is None  # no variance: R² is undefined
    assert "R² undefined" in flat.caption()
    cleaned = fit("linear", [(1, 3), (None, 4), (2, 5), (float("nan"), 1), (4, 9)])
    assert cleaned.n == 3 and cleaned.r2 == pytest.approx(1)


def test_moving_average_starts_at_the_first_full_window() -> None:
    points = [(1, 10), (2, 20), (3, 30), (4, 40), (5, 50)]
    result = moving_average(points, 3)
    assert result.ok and result.points == [(3, 20.0), (4, 30.0), (5, 40.0)]
    assert result.equation == "moving average of 3 observations"
    assert not moving_average(points[:2], 3).ok
    assert fit("moving_average", points, period=5).points == [(5, 30.0)]


# -- uncertainty --------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "df", "reference"),
    [
        (0.95, 1, 12.706204736),
        (0.95, 2, 4.302652730),
        (0.95, 9, 2.262157163),
        (0.99, 4, 4.604094871),
        (0.90, 30, 1.697260887),
        (0.95, 1000, 1.962339081),
    ],
)
def test_student_t_critical_values_match_the_tables(level, df, reference) -> None:
    assert t_critical(level, df) == pytest.approx(reference, rel=1e-8)
    assert t_cdf(reference, df) == pytest.approx(0.5 + level / 2, abs=1e-9)


def test_replicate_intervals_for_the_t20_reference() -> None:
    values = [0.80, 0.84, None, 0.88, "n/a"]
    sd = replicate_interval(values, "sd")
    assert (sd.n, sd.mean, sd.sd) == (3, pytest.approx(0.84), pytest.approx(0.04))
    assert sd.interval.lower == pytest.approx(0.80)
    sem = replicate_interval(values, "sem")
    assert sem.half_width == pytest.approx(0.04 / math.sqrt(3))
    ci = replicate_interval(values, "ci", 0.95)
    # 4.302652730 * 0.04 / sqrt(3)
    assert ci.half_width == pytest.approx(0.09936550, abs=1e-8)
    assert ci.method.startswith("95% confidence interval")
    assert replicate_interval(values, "ci", 0.99).half_width > ci.half_width

    single = replicate_interval([0.84], "ci")
    assert single.mean == 0.84 and not single.interval.ok
    assert single.reason == "a single replicate has no dispersion"
    assert replicate_interval([None, "x"], "sd").reason == "no valid replicate"


def test_supplied_uncertainty_is_validated_not_guessed() -> None:
    assert interval("fixed", 10, amount=0.5) == interval(
        "bounds", 10, lower=9.5, upper=10.5
    )
    percent = interval("percent", -20, amount=10)
    assert (percent.lower, percent.upper) == (-22, -18)  # of the magnitude
    asym = interval("columns", 5, minus=1, plus=2)
    assert (asym.lower, asym.upper) == (4, 7)
    assert interval("column", 5, minus=Decimal("0.25")).upper == 5.25

    assert interval("column", 5, minus=None).reason == "uncertainty missing"
    assert interval("column", 5, minus=-1).reason == "negative uncertainty"
    assert interval("fixed", 5, amount=-1).reason == "the amount is negative"
    assert interval("bounds", 5, lower=6, upper=7).reason == (
        "endpoints do not enclose the value"
    )
    assert interval("bounds", 5, lower=7, upper=6).reason == (
        "lower endpoint above upper endpoint"
    )
    assert interval("none", 5).reason == "no uncertainty"
    assert not interval("fixed", None, amount=1).ok


def test_sensitivity_marks_invalid_points() -> None:
    def transmittance(incident: float) -> float:
        if incident == 0:
            raise ValueError("Division by zero.")
        return 100 * 5 / incident

    points = sensitivity(transmittance, 0, 20, 5)
    assert [x for x, _y, _r in points] == [0, 5, 10, 15, 20]
    assert points[0] == (0, None, "Division by zero.")
    # The plan's optics reference: 5 mW of 10 mW is 50 %, of 20 mW is 25 %.
    assert points[2][1] == 50 and points[4][1] == 25
