"""Write ``DBVisual_Demo.sqlite``: the same file from the same inputs, every time.

Run from the repository root after changing the example data::

    python -m dbvisual.demo.build

The room-treatment tables are loaded from
``docs/examples/reverberation-room.json``; the other datasets are computed here
from fixed rules, without random numbers, so that a rebuilt database has the
same rows. ``tests/test_demo.py`` rebuilds the database and compares it with
the shipped file.

Every table has a primary key and declared foreign keys. Units are part of the
column names (``t20_s``, ``area_m2``, ``level_db``) and are listed in
``demo_dataset`` together with the origin of each dataset.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, timedelta
from pathlib import Path

DATABASE_NAME = "DBVisual_Demo.sqlite"
ASSETS = Path(__file__).resolve().parent / "assets"
ROOM_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "examples"
    / "reverberation-room.json"
)

#: Nominal third-octave centre frequencies, 20 Hz to 20 kHz.
THIRD_OCTAVES = [
    20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
    1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000,
    20000,
]  # fmt: skip

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE demo_dataset (
    dataset TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('synthetic', 'workbook')),
    description TEXT NOT NULL
);

-- Measured reverberation time T20 (synthetic) -----------------------------------
CREATE TABLE ac_room (
    room_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    volume_m3 REAL NOT NULL
);
CREATE TABLE ac_position (
    position_id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES ac_room(room_id),
    label TEXT NOT NULL,
    UNIQUE (room_id, label)
);
CREATE TABLE ac_treatment (
    treatment_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE ac_band (
    band_id INTEGER PRIMARY KEY,
    band_order INTEGER NOT NULL UNIQUE,
    centre_hz REAL NOT NULL UNIQUE
);
CREATE TABLE ac_t20 (
    measurement_id INTEGER PRIMARY KEY,
    position_id INTEGER NOT NULL REFERENCES ac_position(position_id),
    treatment_id INTEGER NOT NULL REFERENCES ac_treatment(treatment_id),
    band_id INTEGER NOT NULL REFERENCES ac_band(band_id),
    replicate INTEGER NOT NULL,
    t20_s REAL,
    UNIQUE (position_id, treatment_id, band_id, replicate)
);

-- Room treatment: predicted reverberation time (workbook) -------------------------
CREATE TABLE rt_scenario (
    scenario TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    volume_m3 REAL NOT NULL,
    floor_area_m2 REAL NOT NULL,
    capacity INTEGER NOT NULL,
    target_k REAL NOT NULL
);
CREATE TABLE rt_band (
    band_id INTEGER PRIMARY KEY,
    band_order INTEGER NOT NULL UNIQUE,
    centre_hz REAL NOT NULL UNIQUE,
    person_absorption_m2 REAL NOT NULL,
    empty_seat_absorption_m2 REAL NOT NULL,
    target_summary_factor REAL NOT NULL,
    target_delta_factor REAL NOT NULL
);
CREATE TABLE rt_surface (
    surface_id INTEGER PRIMARY KEY,
    scenario TEXT NOT NULL REFERENCES rt_scenario(scenario),
    element TEXT NOT NULL,
    area_m2 REAL NOT NULL
);
CREATE TABLE rt_surface_band (
    surface_id INTEGER NOT NULL REFERENCES rt_surface(surface_id),
    band_id INTEGER NOT NULL REFERENCES rt_band(band_id),
    alpha REAL NOT NULL CHECK (alpha >= 0),
    PRIMARY KEY (surface_id, band_id)
);
CREATE TABLE rt_occupancy (
    occupancy_id INTEGER PRIMARY KEY,
    occupied_fraction REAL NOT NULL UNIQUE
);
CREATE TABLE rt_source (
    source_id INTEGER PRIMARY KEY,
    sound_power_level_db REAL NOT NULL,
    directivity REAL NOT NULL,
    four_pi_approx REAL NOT NULL
);
CREATE TABLE rt_distance (
    distance_id INTEGER PRIMARY KEY,
    distance_m REAL NOT NULL UNIQUE
);
CREATE TABLE rt_calibration (
    calibration_id INTEGER PRIMARY KEY,
    pressure_level_db REAL NOT NULL,
    distance_m REAL NOT NULL,
    pressure_reference_pa REAL NOT NULL,
    power_factor REAL NOT NULL
);

-- Sums and joins. Each view has a key: (scenario, band_id), with occupancy_id
-- or distance_id where it applies. The formulas are in the saved analyses.
CREATE VIEW rt_fixed AS
SELECT s.scenario AS scenario,
       b.band_id AS band_id,
       sum(s.area_m2 * sb.alpha) AS fixed_absorption_m2,
       sum(s.area_m2) AS surface_total_m2
FROM rt_surface s
JOIN rt_surface_band sb ON sb.surface_id = s.surface_id
JOIN rt_band b ON b.band_id = sb.band_id
GROUP BY s.scenario, b.band_id;

CREATE VIEW rt_prediction AS
SELECT f.scenario AS scenario,
       o.occupancy_id AS occupancy_id,
       b.band_id AS band_id,
       sc.title AS scenario_title,
       o.occupied_fraction AS occupied_fraction,
       b.band_order AS band_order,
       b.centre_hz AS centre_hz,
       sc.volume_m3 AS volume_m3,
       sc.target_k AS target_k,
       b.target_summary_factor AS target_summary_factor,
       b.target_delta_factor AS target_delta_factor,
       f.surface_total_m2 AS surface_total_m2,
       f.fixed_absorption_m2 AS fixed_absorption_m2,
       sc.capacity * o.occupied_fraction * b.person_absorption_m2
         + sc.capacity * (1 - o.occupied_fraction) * b.empty_seat_absorption_m2
         AS mobile_absorption_m2
FROM rt_fixed f
JOIN rt_scenario sc ON sc.scenario = f.scenario
JOIN rt_band b ON b.band_id = f.band_id
CROSS JOIN rt_occupancy o;

CREATE VIEW rt_level_at_distance AS
SELECT f.scenario AS scenario,
       d.distance_id AS distance_id,
       b.band_id AS band_id,
       sc.title AS scenario_title,
       d.distance_m AS distance_m,
       b.band_order AS band_order,
       b.centre_hz AS centre_hz,
       src.sound_power_level_db AS sound_power_level_db,
       src.directivity AS directivity,
       src.four_pi_approx AS four_pi_approx,
       f.surface_total_m2 AS surface_total_m2,
       f.fixed_absorption_m2 AS fixed_absorption_m2
FROM rt_fixed f
JOIN rt_scenario sc ON sc.scenario = f.scenario
JOIN rt_band b ON b.band_id = f.band_id
CROSS JOIN rt_distance d
CROSS JOIN rt_source src;

-- Optical filters (synthetic) -----------------------------------------------------
CREATE TABLE op_filter (
    filter_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL
);
CREATE TABLE op_sample (
    sample_id INTEGER PRIMARY KEY,
    filter_id INTEGER NOT NULL REFERENCES op_filter(filter_id),
    label TEXT NOT NULL UNIQUE
);
CREATE TABLE op_spectrum (
    spectrum_id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL REFERENCES op_sample(sample_id),
    wavelength_nm REAL NOT NULL,
    incident_mw REAL NOT NULL,
    transmitted_mw REAL,
    UNIQUE (sample_id, wavelength_nm)
);
CREATE TABLE op_calibration (
    point_id INTEGER PRIMARY KEY,
    label TEXT NOT NULL UNIQUE,
    concentration_mg_l REAL NOT NULL,
    absorbance REAL NOT NULL,
    concentration_u_mg_l REAL NOT NULL,
    absorbance_u REAL NOT NULL
);

-- Portfolio (synthetic, fictional instruments, EUR) ------------------------------
CREATE TABLE fi_instrument (
    instrument_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency = 'EUR')
);
CREATE TABLE fi_holding (
    holding_id INTEGER PRIMARY KEY,
    instrument_id INTEGER NOT NULL REFERENCES fi_instrument(instrument_id),
    as_of_date TEXT NOT NULL,
    quantity REAL NOT NULL,
    UNIQUE (instrument_id, as_of_date)
);
CREATE TABLE fi_price (
    price_id INTEGER PRIMARY KEY,
    instrument_id INTEGER NOT NULL REFERENCES fi_instrument(instrument_id),
    price_date TEXT NOT NULL,
    price_eur NUMERIC(12, 2) NOT NULL,
    UNIQUE (instrument_id, price_date)
);

-- Third-octave spectra for the tonal screening (synthetic) -------------------------
CREATE TABLE tn_measurement (
    measurement_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source_state TEXT NOT NULL,
    level_metric TEXT NOT NULL,
    frequency_weighting TEXT NOT NULL,
    time_weighting TEXT NOT NULL
);
CREATE TABLE tn_band (
    band_id INTEGER PRIMARY KEY,
    band_order INTEGER NOT NULL UNIQUE,
    centre_hz REAL NOT NULL UNIQUE
);
CREATE TABLE tn_level (
    measurement_id INTEGER NOT NULL REFERENCES tn_measurement(measurement_id),
    band_id INTEGER NOT NULL REFERENCES tn_band(band_id),
    level_db REAL,
    PRIMARY KEY (measurement_id, band_id)
);
"""

_DATASETS = [
    (
        "ac",
        "Measured T20",
        "synthetic",
        "Reverberation time T20 in seconds: two rooms, three positions each, before "
        "and after treatment, 18 third-octave bands, three replicates.",
    ),
    (
        "rt",
        "Room treatment",
        "workbook",
        "Predicted reverberation time of one room before and after treatment, from "
        "the supplied workbook: surfaces with area in m² and absorption coefficients "
        "in six octave bands, occupancy and target curves.",
    ),
    (
        "op",
        "Optical filters",
        "synthetic",
        "Incident and transmitted power in mW by wavelength in nm for filter "
        "samples, and a calibration line of absorbance against concentration.",
    ),
    (
        "fi",
        "Portfolio",
        "synthetic",
        "Fictional instruments in EUR with dated holdings and daily prices. Not "
        "real securities and not investment information.",
    ),
    (
        "tn",
        "Tonal component",
        "synthetic",
        "Minimum band levels in dB, linear frequency weighting, slow time "
        "weighting, for three steady-source measurements over the third-octave "
        "catalogue.",
    ),
]


# -- measured T20 ------------------------------------------------------------------

_T20_BANDS = [f for f in THIRD_OCTAVES if 100 <= f <= 5000]


def _t20_rows() -> list[tuple]:
    """648 replicate readings; one group is fixed at 0.80, 0.84 and 0.88 s."""
    rows = []
    number = 0
    for position in range(1, 7):
        room = 1 if position <= 3 else 2
        place = (position - 1) % 3
        for treatment in (1, 2):
            for order, centre in enumerate(_T20_BANDS, start=1):
                # Longer at low frequency; the second room is larger and livelier.
                base = (0.62 if room == 1 else 0.95) * (1 + 0.9 * math.exp(-order / 6))
                base += 0.03 * place
                if treatment == 2:
                    base *= 0.58 + 0.012 * order  # treatment helps most at low bands
                centre_value = round(base, 2)
                spread = 0.02 + 0.01 * ((order + place) % 3)
                if (position, treatment, centre) == (1, 1, 1000):
                    centre_value, spread = 0.84, 0.04
                for replicate, sign in ((1, -1), (2, 0), (3, 1)):
                    number += 1
                    rows.append(
                        (
                            number,
                            position,
                            treatment,
                            order,
                            replicate,
                            round(centre_value + sign * spread, 2),
                        )
                    )
    return rows


# -- optics --------------------------------------------------------------------------


def _spectrum_rows() -> list[tuple]:
    rows = []
    number = 0
    for sample in (1, 2, 3):
        for wavelength in range(400, 701, 10):
            number += 1
            incident = 10.0
            if sample == 1:  # neutral density: half the power at every wavelength
                transmitted = 5.0
            elif sample == 2:  # band-pass centred on 550 nm
                transmitted = round(
                    9.0 * math.exp(-(((wavelength - 550) / 30) ** 2)), 3
                )
            else:  # long-pass with its edge at 600 nm
                transmitted = round(9.2 / (1 + math.exp(-(wavelength - 600) / 8)), 3)
            rows.append((number, sample, float(wavelength), incident, transmitted))
    # A reading taken with the beam blocked: no incident power, so no ratio.
    rows.append((number + 1, 4, 550.0, 0.0, 0.0))
    return rows


# Standards on the line absorbance = 0.25 * concentration + 0.02.
_CALIBRATION = [
    (1, "Blank", 0.0, 0.02),
    (2, "Standard 1", 0.4, 0.12),
    (3, "Standard 2", 0.8, 0.22),
    (4, "Standard 3", 1.2, 0.32),
    (5, "Standard 4", 1.6, 0.42),
    (6, "Standard 5", 2.0, 0.52),
]


# -- portfolio ----------------------------------------------------------------------


def _business_days(first: date, last: date) -> list[date]:
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def _price_rows() -> list[tuple]:
    """Daily prices for the first half of 2026.

    On Friday 16 January the first two instruments close at exactly EUR 10.00:
    with 3 and 7 units held they are worth EUR 30 and EUR 70 on the following
    Saturday, when there is no price of the day. The fourth instrument has no
    price before March.
    """
    rows = []
    number = 0
    pin = date(2026, 1, 16)
    for instrument, base, swing, drift, first in (
        (1, 10.0, 0.15, 0.002, date(2026, 1, 2)),
        (2, 10.0, 0.60, 0.010, date(2026, 1, 2)),
        (3, 24.0, 0.90, -0.004, date(2026, 1, 2)),
        (4, 50.0, 0.40, 0.006, date(2026, 3, 2)),
    ):
        for day in _business_days(first, date(2026, 6, 30)):
            offset = (day - pin).days
            price = base + drift * offset + swing * math.sin(offset / (5 + instrument))
            number += 1
            rows.append((number, instrument, day.isoformat(), f"{price:.2f}"))
    return rows


_HOLDINGS = [
    (1, 1, "2026-01-05", 3.0),
    (2, 2, "2026-01-05", 7.0),
    (3, 4, "2026-01-05", 5.0),
    (4, 3, "2026-02-02", 4.0),
    (5, 2, "2026-03-02", 9.0),
    (6, 1, "2026-04-01", 6.0),
]


# -- tonal ----------------------------------------------------------------------------


def _level_rows() -> list[tuple]:
    """Three spectra that differ only around 1 kHz.

    The broadband shape changes by at most 1.5 dB from one band to the next, so
    no band stands out except where the example puts a tone: 45 / 51 / 46 dB at
    800 / 1000 / 1250 Hz.
    """
    rows = []
    for measurement in (1, 2, 3):
        for order, centre in enumerate(THIRD_OCTAVES, start=1):
            level: float | None = round(
                46.0 - 0.4 * abs(order - 16) + 0.5 * (order % 2), 1
            )
            if centre == 800:
                level = 45.0
            elif centre == 1000:
                level = 51.0 if measurement != 2 else 50.9
            elif centre == 1250:
                level = 46.0
                if measurement == 3:
                    continue  # the neighbour was not measured
            rows.append((measurement, order, level))
    return rows


# -- the build ----------------------------------------------------------------------


def build(path: str | Path, fixture: str | Path = ROOM_FIXTURE) -> Path:
    """Create the sample database at ``path`` (which must not exist) and return it."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    room = json.loads(Path(fixture).read_text(encoding="utf-8"))
    connection = sqlite3.connect(path)
    try:
        connection.executescript(_SCHEMA)
        many = connection.executemany
        many("INSERT INTO demo_dataset VALUES (?, ?, ?, ?)", _DATASETS)

        many(
            "INSERT INTO ac_room VALUES (?, ?, ?)",
            [(1, "Lecture room A", 180.0), (2, "Rehearsal room B", 420.0)],
        )
        many(
            "INSERT INTO ac_position VALUES (?, ?, ?)",
            [(n, 1 if n <= 3 else 2, f"P{(n - 1) % 3 + 1}") for n in range(1, 7)],
        )
        many(
            "INSERT INTO ac_treatment VALUES (?, ?)",
            [(1, "Before treatment"), (2, "After treatment")],
        )
        many(
            "INSERT INTO ac_band VALUES (?, ?, ?)",
            [(n, n, float(f)) for n, f in enumerate(_T20_BANDS, start=1)],
        )
        many("INSERT INTO ac_t20 VALUES (?, ?, ?, ?, ?, ?)", _t20_rows())

        titles = {"initial": "Initial", "treated": "Treated"}
        many(
            "INSERT INTO rt_scenario VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    name,
                    titles[name],
                    float(room["room_volume_m3"]),
                    float(room["floor_area_m2"]),
                    room["capacity"],
                    room["target_k"],
                )
                for name in room["scenarios"]
            ],
        )
        many(
            "INSERT INTO rt_band VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    n,
                    n,
                    float(centre),
                    room["person_absorption_m2"][n - 1],
                    room["empty_seat_absorption_m2"][n - 1],
                    room["target_summary_factors"][n - 1],
                    room["target_delta_factors"][n - 1],
                )
                for n, centre in enumerate(room["band_hz"], start=1)
            ],
        )
        surface_id = 0
        for name, scenario in room["scenarios"].items():
            for surface in scenario["surfaces"]:
                surface_id += 1
                connection.execute(
                    "INSERT INTO rt_surface VALUES (?, ?, ?, ?)",
                    (surface_id, name, surface["element"], surface["area_m2"]),
                )
                many(
                    "INSERT INTO rt_surface_band VALUES (?, ?, ?)",
                    [
                        (surface_id, band, alpha)
                        for band, alpha in enumerate(surface["alpha"], start=1)
                    ],
                )
        many(
            "INSERT INTO rt_occupancy VALUES (?, ?)",
            list(enumerate(room["occupied_fraction"], start=1)),
        )
        model = room["distance_model"]
        connection.execute(
            "INSERT INTO rt_source VALUES (1, ?, ?, ?)",
            (
                model["sound_power_level_db"],
                model["directivity"],
                model["four_pi_approx"],
            ),
        )
        many(
            "INSERT INTO rt_distance VALUES (?, ?)",
            list(enumerate(map(float, room["distances_m"]), start=1)),
        )
        calibration = room["power_calibration"]
        connection.execute(
            "INSERT INTO rt_calibration VALUES (1, ?, ?, ?, ?)",
            (
                calibration["pressure_level_db"],
                calibration["distance_m"],
                calibration["pressure_reference_pa"],
                calibration["power_factor"],
            ),
        )

        many(
            "INSERT INTO op_filter VALUES (?, ?, ?)",
            [
                (1, "ND 0.3", "neutral density"),
                (2, "BP 550", "band-pass"),
                (3, "LP 600", "long-pass"),
                (4, "Beam stop", "opaque"),
            ],
        )
        many(
            "INSERT INTO op_sample VALUES (?, ?, ?)",
            [
                (1, 1, "ND 0.3 sample A"),
                (2, 2, "BP 550 sample A"),
                (3, 3, "LP 600 sample A"),
                (4, 4, "Blocked beam"),
            ],
        )
        many("INSERT INTO op_spectrum VALUES (?, ?, ?, ?, ?)", _spectrum_rows())
        many("INSERT INTO op_calibration VALUES (?, ?, ?, ?, 0.02, 0.01)", _CALIBRATION)

        many(
            "INSERT INTO fi_instrument VALUES (?, ?, ?, 'EUR')",
            [
                (1, "Alpen Bond 2030", "bond"),
                (2, "Nordwind Equity", "equity"),
                (3, "Solaris Fund", "fund"),
                (4, "Tiber Note", "note"),
            ],
        )
        many("INSERT INTO fi_holding VALUES (?, ?, ?, ?)", _HOLDINGS)
        many("INSERT INTO fi_price VALUES (?, ?, ?, ?)", _price_rows())

        many(
            "INSERT INTO tn_measurement VALUES (?, ?, 'steady', 'minimum', 'Z', 'S')",
            [
                (1, "Fan A: tone at 1 kHz"),
                (2, "Fan B: just below the threshold"),
                (3, "Fan C: 1.25 kHz not measured"),
            ],
        )
        many(
            "INSERT INTO tn_band VALUES (?, ?, ?)",
            [(n, n, float(f)) for n, f in enumerate(THIRD_OCTAVES, start=1)],
        )
        many("INSERT INTO tn_level VALUES (?, ?, ?)", _level_rows())
        connection.commit()
        connection.execute("VACUUM")
    finally:
        connection.close()
    return path


def main() -> None:
    """Rebuild the shipped database in the package's ``assets`` folder."""
    ASSETS.mkdir(exist_ok=True)
    target = ASSETS / DATABASE_NAME
    target.unlink(missing_ok=True)
    build(target)
    print(f"Wrote {target} ({target.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
