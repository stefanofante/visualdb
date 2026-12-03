"""Compact result tables arranged like the calculation workbooks."""
from nicegui import ui
from editions.acustica.lingua_acustica import field, label


def number(v):
    if v is None:
        return '—'
    return f'{v:.4f}'.rstrip('0').rstrip('.') if isinstance(v, float) else str(v)


def table(headers, values):
    with ui.element('div').classes('w-full overflow-x-auto'):
        with ui.element('table').classes('ac-results'):
            with ui.element('thead'), ui.element('tr'):
                for header in headers:
                    with ui.element('th'):
                        ui.label(str(header))
            with ui.element('tbody'):
                for values_row in values:
                    with ui.element('tr'):
                        for cell in values_row:
                            with ui.element('td'):
                                ui.label(number(cell))


def present(first, rows, selected, case, occupancy):
    ui.add_css("""
    .ac-results{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:.88rem}
    .ac-results th,.ac-results td{padding:.22rem .45rem;border-bottom:1px solid #8794a64d;text-align:right}
    .ac-results th:first-child,.ac-results td:first-child{text-align:left}
    .ac-results th{font-weight:600;background:#8192a319}
    """)
    def columns(data, keys):
        table([field(k) for k in keys], ([r[k] for k in keys] for r in data))
    def matrix(data, hz, keys):
        table(['Hz', *(number(r[hz]) for r in data)],
              ([field(k), *(r[k] for r in data)] for k in keys))

    if first == 'rt_scenario':
        data = sorted(selected('riverbero'), key=lambda r:r['centre_hz'])
        if data:
            # One row per room treatment at the same occupancy; one column per octave.
            bands = [r['centre_hz'] for r in data]
            values = []
            for room in rows('rt_scenario'):
                curve = {r['centre_hz']: r['t60_s'] for r in rows('riverbero', scenario_title=room['title'],
                          occupied_fraction=occupancy.value)}
                values.append([f"{room['title']} · T60 (s)", *(curve.get(h) for h in bands)])
            values.append([field('obiettivo_s'), *(r['obiettivo_s'] for r in data)])
            table(['Hz', *bands], values)
    elif first == 'geometria_barriera':
        geometry = rows('geometria_barriera')[0]
        left, right, hs, hb, hr = (geometry[k] for k in ('distanza_sorgente_barriera_m',
              'distanza_barriera_ricettore_m','altezza_sorgente_m','altezza_barriera_m','altezza_ricettore_m'))
        if None not in (left,right,hs,hb,hr):
            ui.echart({
                'animation': False, 'grid': {'top':10,'bottom':28,'left':45,'right':28},
                'xAxis': {'type':'value','name':'m'}, 'yAxis': {'type':'value','name':'m'},
                'tooltip': {'trigger':'item'},
                'series': [
                    {'type':'line','lineStyle':{'type':'dashed'},'data':[[0,hs],[left+right,hr]]},
                    {'type':'line','data':[[0,hs],[left,hb],[left+right,hr]]},
                    {'type':'line','lineStyle':{'width':5},'data':[[left,0],[left,hb]]},
                ],
            }).classes('w-full h-36')
        matrix(selected('diffrazione'), 'hz', ['lp_db','attenuazione_db','lp_schermato_db','lp_schermato_dba'])
    elif first == 'spettri_edilizia':
        rows_case = selected('prospetti')
        if rows_case:
            r = rows_case[0]
            terms = [f"{r['indice']}  {number(r['valore_dichiarato_db'])} dB"]
            for i in (1, 2):
                if r[f'termine_{i}']:
                    terms.append(f"{r[f'termine_{i}']} {number(r[f'adattamento_{i}_db'])} dB")
            ui.label('    ·    '.join(terms)).classes('text-lg font-semibold')
        columns(selected('elementi_edilizia'), ['elemento','descrizione','massa_kg_m2','indice','valore_db'])
    elif first == 'strati':
        layers = rows('strati')
        table([field('materiale'), field('spessore_m'), field('densita_kg_m3'),field('massa_kg_m2')],
              ([r['materiale'],r['spessore_m'],r['densita_kg_m3'],
                r['spessore_m'] * r['densita_kg_m3'] if None not in (r['spessore_m'],r['densita_kg_m3']) else None] for r in layers))
        columns(rows('potere_fonoisolante'), ['metodo','rw_db'])
    elif first == 'sala':
        modes = rows('modi')
        lowest = {}
        for r in sorted(modes, key=lambda x:x['hz'] if x['hz'] is not None else float('inf')):
            lowest.setdefault(r['famiglia'],r)
        columns(lowest.values(), ['famiglia','nx','ny','nz','hz'])
    elif first == 'spettro_tonale':
        columns([r for r in rows('toni') if r['picco'] is not None],
                ['hz','picco','phon_2003','phon_precedente'])
    elif first == 'pr_caso':
        columns(selected('pr_indici'), ['nome','indice','bande_complete','indice_db'])
        incomplete = {r['stato'] for r in selected('pr_previsione') if r['previsione_db'] is None}
        for status in sorted(incomplete):
            ui.label(status)
    elif first == 'misure_livelli':
        columns(rows('operazioni_livelli'), ['intervalli','durata_totale_s','somma_db','media_energetica_db','leq_db'])
