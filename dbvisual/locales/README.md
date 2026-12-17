DBVisual stores interface text and offline Help in six UTF-8 JSON catalogs.
Use `t(key, **parameters)` for application text. Keep database identifiers,
records, expressions and user-entered labels as ordinary strings.

A `Message` stores its translation key and named parameters until the UI
renders it. Use `join_text` to combine messages without losing their keys.
`HelpHTML` looks up each English paragraph, heading, list item and table cell
as a unit. When editing a Help block, update both its English source and the
matching catalog entry. Keep links, markup and code in their named placeholders.
Translations may move these placeholders to suit the sentence.

Run `python scripts/check_translations.py` and the localization tests after
editing. All six catalogs must contain the same keys and named parameters.

Grid strings are adapted from the AG Grid community locale package, retrieved
2026-12-03 from https://github.com/ag-grid/ag-grid/tree/latest/community-modules/locale/src.
Its MIT license is included in AG-GRID-LICENSE.txt. DBVisual retains its fixed
numeric separators and ISO date hints independently of the selected UI language.
