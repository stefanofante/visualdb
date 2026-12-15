"""Translate mounted labels without navigating, reading data, or restarting kernels."""

from __future__ import annotations

import json
from weakref import WeakKeyDictionary

from nicegui import ui
from nicegui.element import Element

from dbvisual import i18n
from dbvisual.app.app_settings import get_language, set_language

_clients = WeakKeyDictionary()
_selectors = WeakKeyDictionary()
_mode = "web"
_native = []
_installed = False


def configure(mode):
    global _mode, _native
    _mode = mode
    _native = i18n.system_ui_languages() if mode == "desktop" else []


def detected(client):
    return i18n.language_from_primary(
        _native if _mode == "desktop" else _clients.get(client, [])
    )


def language(client=None):
    preference = get_language()
    if preference != "system":
        return preference
    if client is None:
        try:
            client = ui.context.client
        except RuntimeError:
            return "en"
    return detected(client)


def _serialize(self):
    result = _original_serialize(self)
    return i18n.render_value(result, language(self.client))


_original_serialize = Element._to_dict


def _marked(value):
    if isinstance(value, i18n.Message) or hasattr(value, "localized_html"):
        return True
    if isinstance(value, dict):
        return any(
            _marked(item)
            for key, item in value.items()
            if key not in {"rowData", "data", "model-value"}
        )
    if isinstance(value, (tuple, list)):
        return any(_marked(item) for item in value)
    return False


def _apply(client):
    selected = language(client)
    # AG Grid's ordinary update destroys the API. Translate only column captions
    # through its API; edited rows, selection, sort, filter and page remain mounted.
    for element in list(client.elements.values()):
        if element.is_deleted:
            continue
        if isinstance(element, ui.aggrid):
            columns = element.options.get("columnDefs", [])
            if _marked(columns):
                element.run_grid_method(
                    "setGridOption", "columnDefs", i18n.render_value(columns, selected)
                )
        elif _marked(getattr(element, "_text", None)) or _marked(element._props):
            element.update()
    if client.has_socket_connection:
        values = {
            key[5:]: value
            for key, value in i18n.catalog(selected).items()
            if key.startswith("grid.")
        }
        client.run_javascript(
            f"window.dbvSetLanguage?.({json.dumps(selected)}, {json.dumps(values)}, {json.dumps(str(i18n.t('common.ready').render(selected)))})"
        )
    selector = _selectors.get(client)
    if selector and not selector.is_deleted:
        selector.set_options(options(client), value=get_language())


def change(value):
    set_language(value)
    for client in list(_clients):
        with client:
            _apply(client)


def options(client):
    return {
        "system": i18n.t(
            "settings.language_system", language=i18n.LANGUAGES[detected(client)]
        ),
        **i18n.LANGUAGES,
    }


def selector():
    client = ui.context.client
    control = (
        ui.select(
            options(client),
            value=get_language(),
            label=i18n.t("settings.language"),
            on_change=lambda event: change(event.value),
        )
        .classes("w-full")
        .props('data-testid="language-selector"')
    )
    _selectors[client] = control
    ui.label(i18n.t("settings.language_description")).classes("text-sm")
    return control


JS = r"""
window.dbvLocale = {};
window.dbvSetLanguage = (language, messages, ready) => {
 document.documentElement.lang = language;
 window.dbvLocale = messages;
 if (window.dbvStatus) {window.dbvStatus.normal=ready;window.dbvStatus.pointer='';window.dbvStatus.focus='';window.dbvRenderStatus?.();}
 const apply = () => {if(document.documentElement.lang!==language)return;const locale=Quasar.lang[language==='en'?'enUS':language]; if(locale)Quasar.lang.set(locale);};
 if(language==='en')apply();
 else {const script=document.createElement('script');script.src=LANG_PATH+language+'.umd.prod.js';script.onload=apply;document.head.appendChild(script);}
 document.querySelectorAll('.nicegui-aggrid').forEach(el => {
   const api=getElement(Number(el.id.substring(1)))?.api;if(!api)return;
   api.refreshHeader();
   // AG Grid locale callbacks are dynamic. Refresh component chrome without
   // touching rows, cells, set-filter values or the grid's current view.
   const selectors='.ag-paging-panel *,.ag-overlay-no-rows-center,.ag-filter [data-ref],.ag-filter .ag-label,.ag-filter .ag-picker-field-display,.ag-menu-option-text';
   el.querySelectorAll(selectors).forEach(node=>{
     if(node.children.length || node.closest('.ag-set-filter-list,.ag-rich-select-list'))return;
     const key=node.dataset.dbvLocaleKey || window.dbvEnglishGrid?.[node.textContent.trim()];
     if(key){node.dataset.dbvLocaleKey=key;node.textContent=messages[key] || node.textContent;}
   });
 });
};
"""


def install():
    global _installed
    if not _installed:
        Element._to_dict = _serialize
        i18n._resolver = language
        original_init = ui.aggrid.__init__

        def grid_init(self, options, *args, **kwargs):
            options = dict(options)
            options.setdefault(
                ":getLocaleText", "p => window.dbvLocale?.[p.key] || p.defaultValue"
            )
            original_init(self, options, *args, **kwargs)

        ui.aggrid.__init__ = grid_init
        _installed = True
    client = ui.context.client
    if client in _clients:
        return
    request = client.request
    _clients[client] = i18n.browser_languages(
        request.headers.get("accept-language", "") if request else ""
    )
    from nicegui import __version__

    path = f"/_nicegui/{__version__}/static/lang/"
    english_grid = {
        value: key[5:]
        for key, value in i18n.catalog("en").items()
        if key.startswith("grid.")
    }
    ui.add_body_html(
        "<script>"
        + JS.replace("LANG_PATH", json.dumps(path))
        + "window.dbvEnglishGrid="
        + json.dumps(english_grid)
        + ";</script>"
    )

    async def connected():
        _apply(client)
        if _mode == "web":
            client.run_javascript(
                "emitEvent('dbv-browser-language', {languages:Array.from(navigator.languages||[navigator.language])})"
            )

    def browser(event):
        if _mode == "web":
            _clients[client] = event.args.get("languages", [])
            _apply(client)

    ui.on("dbv-browser-language", browser)
    client.on_connect(connected)
