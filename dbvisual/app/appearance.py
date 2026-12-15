"""Shared appearance tokens; update mounted widgets without rebuilding their data."""

import json
from weakref import WeakValueDictionary

from nicegui import Client, ui

from dbvisual.app.app_settings import get_appearance, set_appearance

_modes = WeakValueDictionary()

CSS = """
:root { --dbv-cell:14px; --dbv-row:42px; --dbv-head:48px; --dbv-gap:16px; }
html[data-density=compact] { --dbv-cell:13px; --dbv-row:28px; --dbv-head:30px; --dbv-gap:8px; }
html[data-density=large] { --dbv-cell:16px; --dbv-row:48px; --dbv-head:52px; --dbv-gap:20px; }
.nicegui-aggrid { --ag-font-size:var(--dbv-cell) !important; --ag-row-height:var(--dbv-row) !important;
 --ag-header-height:var(--dbv-head) !important; --ag-cell-horizontal-padding:8px !important; }
.ag-cell { font-size:var(--dbv-cell) !important; }
.ag-cell-inline-editing input { font-size:var(--dbv-cell) !important; min-height:0 !important;
 height:100% !important; line-height:normal !important; padding:0 4px !important; }
.q-table tbody td { height:var(--dbv-row) !important; font-size:var(--dbv-cell) !important; padding:2px 8px !important; }
.q-table thead th { height:var(--dbv-head) !important; }
.q-btn__content { white-space:normal; overflow-wrap:anywhere; }
.q-field__label { max-width:100%; white-space:normal; overflow-wrap:anywhere; }
.q-field--labeled .q-field__control { min-height:54px; }
html[data-density=compact] .dbv-page { padding:8px 12px; gap:8px; }
html[data-density=compact] .dbv-page .q-card { padding:8px; }
html[data-density=compact] .q-btn { min-height:28px; padding:3px 8px; font-size:12px; }
html[data-density=compact] .q-toolbar, html[data-density=compact] .q-header { min-height:40px; }
html[data-density=compact] .q-field__control { min-height:36px !important; height:auto; }
html[data-density=compact] .q-field__native { font-size:13px; min-height:28px; }
html[data-density=compact] .q-field--labeled .q-field__native { padding-top:20px; padding-bottom:4px; }
html[data-density=compact] .q-field--labeled .q-field__control { min-height:48px !important; }
html[data-density=compact] .q-field__marginal { height:auto; min-height:36px; }
html[data-density=compact] .gap-2 { gap:6px; }
html[data-density=large] .q-field__native { font-size:16px; }
@media(max-width:1100px) {
 .dbv-grid-tools { gap:4px; }
 .dbv-grid-tools .q-field { width:130px; max-width:130px; }
}
.body--dark { --dbv-ink:#e5e7eb; --dbv-surface:#1d2634; }
.body--dark .dbv-nav-link { color:#e5e7eb; }
.body--dark .q-btn:is(.q-btn--flat, .q-btn--outline).text-primary,
.body--dark .q-drawer .text-primary { --q-primary:#93c5fd; color:#93c5fd !important; }
.body--dark .dbv-nav-link:hover, .body--dark .dbv-nav-link[aria-current=page] { background:#263c5c; color:#bfdbfe; }
.body--dark .bg-gray-50, .body--dark .bg-white { background:#1d2634 !important; }
.body--dark [class*=text-gray-], .body--dark .text-black { color:#cbd5e1 !important; }
.body--dark [class*=text-red-], .body--dark .text-negative { color:#fca5a5 !important; }
.body--dark [class*=bg-red-] { background:#54222a !important; }
.body--dark [class*=text-amber-] { color:#fcd34d !important; }
.body--dark [class*=text-green-] { color:#86efac !important; }
.body--dark .ag-cell-invalid { background:#54222a !important; color:#fecaca !important; }
.body--dark .dbv-invalid { background:#54222a !important; color:#fecaca !important; }
.body--dark .dbv-negative { color:#fca5a5; }
.body--dark .hlp, .body--dark .hlp h1, .body--dark .hlp h2, .body--dark .hlp h3,
.body--dark .hlp h4 { color:#e5e7eb; }
.body--dark .hlp-sidebar, .body--dark .hlp-mobile-index, .body--dark .hlp-main th,
.body--dark .hlp-note, .body--dark .hlp-tip { background:#24354a; color:#e5e7eb; }
.body--dark .hlp a, .body--dark .hlp summary { color:#93c5fd; }
.body--dark pre, .body--dark code { background:#18202e; color:#e5e7eb; }
"""

JS = r"""
(() => {
 if (!window.dbvAppearance) {
   const seen = new WeakMap();
   let scheduled=false;
   window.dbvAppearanceRefresh = () => {
     if(scheduled)return; scheduled=true;
     requestAnimationFrame(()=>{
       scheduled=false;
       const density=document.documentElement.dataset.density || 'compact';
       const dark=document.body.classList.contains('body--dark');
       const dim={compact:[28,30],standard:[42,48],large:[48,52]}[density];
       document.querySelectorAll('.nicegui-aggrid,.nicegui-echart:not(.dbv-export-chart),.nicegui-codemirror').forEach(el=>{
         // CodeMirror consumes the id prop instead of rendering it on the div.
         const id=el.dataset.dbvEditor || el.id.replace(/^c/,'');
         if(!id) return;
         const component=getElement(Number(id));
         const signature=density+dark;
         if (!component) return;
         const widget=component.api||component.chart||component.editor;
         const previous=seen.get(el);
         if(previous?.signature===signature && previous.widget===widget && previous.options===component.options)return;
         const remember=()=>seen.set(el,{signature,widget,options:component.options});
         if(component.api) {
           remember();
           component.api.setGridOption('rowHeight',dim[0]);
           component.api.setGridOption('headerHeight',dim[1]);
           component.api.resetRowHeights();
         }
         if(component.chart) {
           remember();
           const ink=dark?'#e5e7eb':'#334155', line=dark?'#475569':'#d1d5db';
           const option=component.chart.getOption();
           component.chart.setOption({backgroundColor:dark?'#1d2634':'#ffffff',textStyle:{color:ink},
             title:(option.title||[]).map(()=>({textStyle:{color:ink},subtextStyle:{color:ink}})),
             legend:(option.legend||[]).map(()=>({textStyle:{color:ink}})),
             xAxis:(option.xAxis||[]).map(()=>({axisLabel:{color:ink},nameTextStyle:{color:ink},axisLine:{lineStyle:{color:line}}})),
             yAxis:(option.yAxis||[]).map(()=>({axisLabel:{color:ink},nameTextStyle:{color:ink},splitLine:{lineStyle:{color:line}}})),
             tooltip:{backgroundColor:dark?'#18202e':'#ffffff',textStyle:{color:ink}}});
         }
         if(component.setTheme && component.editor) {
           remember();
           component.setTheme(el.closest('.nb-cell')
             ? (dark?'githubDark':'githubLight') : (dark?'basicDark':'basicLight'));
         }
       });
     });
   };
   window.dbvAppearance = preferences => {
     document.documentElement.dataset.density=preferences.display_density;
     window.dbvAppearanceRefresh();
   };
   new MutationObserver(window.dbvAppearanceRefresh).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class']});
 }
 window.dbvAppearance(PREFERENCES);
})();
"""


def install() -> None:
    from dbvisual.app.localization import install as install_language

    install_language()
    preferences = get_appearance()
    ui.add_css(CSS)
    _modes[ui.context.client.id] = ui.dark_mode(
        None if preferences["theme"] == "system" else preferences["theme"] == "dark"
    )
    ui.add_body_html(
        "<script>" + JS.replace("PREFERENCES", json.dumps(preferences)) + "</script>"
    )


def change(key: str, value: str) -> None:
    set_appearance(key, value)
    current = get_appearance()
    preferences = json.dumps(current)
    for mode in list(_modes.values()):
        mode.value = (
            None if current["theme"] == "system" else current["theme"] == "dark"
        )
    for client in list(Client.instances.values()):
        if client.has_socket_connection:
            client.run_javascript(f"window.dbvAppearance?.({preferences})")
