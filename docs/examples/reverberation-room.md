# Room treatment and reverberation time

This is the numerical case from the supplied workbook *tempo di riverberazione_CORREZIONE.xls*.
The two worksheets are INIZIALE and CORREZIONE. The
[portable input and reference data](reverberation-room.json) carry their numerical
content. This example predicts reverberation time from a room model. The separate
third-octave T20 example uses replicated measurements, and the tonal example uses
sound levels.

## Load the example

Use every surface in each scenario with its own area (m²) and six absorption
coefficients. The band order is **125, 250, 500, 1000, 2000, 4000 Hz**, in octaves.
Volume is 250 m³, floor area is 63 m², and total modelled surface is 282.2 m² in
both scenarios. The treatment changes two wall finishes, three window/door
finishes and 30 m² of the 73 m² ceiling. Use the actual per-element coefficients
in the JSON. The remaining 43 m² of ceiling keeps its original finish.

For the SQLite demo use scenario, band, surface, surface-by-band coefficient and
occupancy as explicit keys. Deliver this example through an editable SQLite-backed
Sheet, calculated fields, grouped sums and a Report showing both scenarios.
Users can inspect and edit the named formulas in the Analysis UI and reproduce the
entire example without opening a notebook. Use keyed SQLite views where a sum or
join is needed, and bind their outputs to editable analysis formulas. For example,
surface rows expose `area_m2 * alpha`, and the scenario summary exposes
`0.16 * volume_m3 / (fixed_absorption_m2 + mobile_absorption_m2)`.
The arrays under `reference` are validation values. Compute the displayed values
from the inputs, including after an edit or a change in occupancy.

## Reproduce the calculation

1. Use capacity 35 and occupancy fractions 1, 0.75, 0.50, 0.25 and 0, in that
   order. Fractional counts are the original design scenarios. Floor density is
   35/63 people/m². The workbook target at 2 kHz is `k × V^(1/9)`, with k = 0.3.
   This target is an assumption of this example.
2. For each frequency, fixed absorption area is `A_fixed = sum(S_i × alpha_i)`.
   Mobile absorption is `A_mobile = N_occupied × a_person + N_empty × a_empty_seat`.
   Both per-place band vectors are supplied in m². Add them to obtain total
   absorption area. The predicted time in seconds is `T60 = 0.16 × V / A_total`.
   Use the workbook coefficient 0.16 for the reproduction.
3. The summary target in row 25 scales the 2 kHz target by
   `[1.8, 1.4, 1.2, 1.1, 1, 1.1]`. The difference table uses a second curve with
   `[1.8, 1.4, 1.2, 1, 1, 1]` (initial row 116, treated row 117). Plot and name
   both targets. The reference residual is predicted time minus the **second**
   target. Identify scenarios by occupancy fraction. The captions for 25% and 75%
   in the residual table are interchanged relative to the referenced predictions.
4. For historical comparison the source also divides `0.16 × V` by each residual
   in the first two bands, under the label “S*A”. Preserve signed reference values,
   including the negative results. Label this a workbook diagnostic. If the
   residual is zero, show an undefined result. A required extra absorption area
   calculated for a target would be a different quantity.
5. The mean fixed absorption coefficient is `A_fixed / S_total`. The room
   constant is `R = S_total × mean_alpha / (1 − mean_alpha)`. For the separate
   pressure/power conversion block, use `p = 0.00002 × 10^(Lp/20)` Pa and the
   workbook relation `W = 0.03095 × p² × r²`. At 90 dB and 1 m the conversion
   gives 0.632455532 Pa, 0.01238 W and 100.927206447 dB re 1 pW.
6. The distance block has its own sound power input of **90 dB**, directivity
   factor Q = 1 and distances 1, 2, 4, 8 and 16 m. Its saved results follow
   `Lp = Lw + 10 log10(Q / (12.566 × r²) + 4 / R)`. The comparison starts at
   the 500 Hz value at 1 m and subtracts 6 dB for each doubling. The row at 0 m
   is the chart's 90 dB reference marker and is outside this distance formula.

| Fully occupied room | Fixed area at 500 Hz (m²) | Mobile area (m²) | Total area (m²) | Predicted T60 (s) |
| --- | ---: | ---: | ---: | ---: |
| Initial | 11.284 | 17.5 | 28.784 | 1.38966 |
| Treated | 62.087 | 17.5 | 79.587 | 0.502595 |

The reference arrays cover both scenarios, five occupancies, six bands and five
distances. Check each defined value by unit against its saved reference (absolute
or relative tolerance 1×10⁻⁸). As an independent edit test, increase a surface's
coefficient by 0.10 at 500 Hz. Its fixed absorption must rise by 0.10 × its area
at that band. Other bands retain their previous results. Show the change in the
linked chart, then discard the edit and recover the original curve.
