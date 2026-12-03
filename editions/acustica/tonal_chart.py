"""The five chart sheets of the tonal workbook, fed by the current spectrum."""
from nicegui import ui
from dbvisual.i18n import t

from editions.acustica.lingua_acustica import field
from editions.acustica.tonal_reference import FREQUENCIES, ISO_2003, ISO_PREVIOUS

VIEWS = ('Grafico2 2003', 'Grafico2', 'Grafico1 2003', 'Grafico1', 'Gr.Ton.')


def options(view, spectrum, results):
    measured = {row['hz']: row['livello_db'] for row in spectrum}
    by_band = {row['hz']: row for row in results}
    frequencies = sorted(set(measured) | set(FREQUENCIES))
    series = [{
        'name': str(field('livello_db')), 'type': 'bar',
        'data': [{'value': measured.get(hz), 'itemStyle': {'color': '#8298af' if hz <= 200 else '#427ead'}}
                 for hz in frequencies],
    }]
    if view != 'Gr.Ton.':
        reference = ISO_2003 if view.endswith('2003') else ISO_PREVIOUS
        for phon, values in reference.items():
            curve = dict(zip(FREQUENCIES, values, strict=True))
            series.append({'name': f'{phon} phon', 'type': 'line', 'showSymbol': False,
                           'lineStyle': {'color': '#687985', 'width': 1},
                           'endLabel': {'show': True, 'formatter': f'{phon}', 'fontSize': 10},
                           'data': [curve.get(hz) for hz in frequencies]})
    for key, color in [('curva_2003_db', '#007f70'), ('curva_precedente_db', '#ba4c29')]:
        relevant = key == ('curva_2003_db' if view.endswith('2003') else 'curva_precedente_db')
        if view == 'Gr.Ton.' or (view.startswith('Grafico2') and relevant):
            series.append({'name': str(field(key)), 'type': 'line', 'showSymbol': False,
                           'lineStyle': {'color': color, 'width': 3}, 'itemStyle': {'color': color},
                           'data': [by_band.get(hz, {}).get(key) for hz in frequencies]})
    return {
        'animation': False, 'tooltip': {'trigger': 'axis', 'confine': True},
        'legend': {'data': [s['name'] for s in series if 'endLabel' not in s], 'top': 0, 'bottom': 'auto'},
        'grid': {'left': 42, 'right': 42, 'top': 48, 'bottom': 64},
        'xAxis': {'type': 'category', 'name': 'Hz', 'axisLabel': {'rotate': 55, 'interval': 0, 'fontSize': 10},
                  'data': [f'{hz:g}' for hz in frequencies]},
        'yAxis': {'type': 'value', 'name': 'dB'}, 'series': series,
    }


def render(spectrum, results, selection):
    choice = ui.select(list(VIEWS), value=selection['view'], label=t('acustica.chart_choice')).classes('w-full ac-chart-choice')
    chart = ui.echart(options(choice.value, spectrum, results)).classes('w-full').style('height: 390px')
    def switch(event):
        selection['view'] = event.value
        chart.options.update(options(event.value, spectrum, results))
        # Some views have fewer series; discard the previous ECharts series list.
        chart.run_chart_method('setOption', chart.options, True)
    choice.on_value_change(switch)
