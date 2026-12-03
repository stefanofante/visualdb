DBVisual keeps application text in six UTF-8 JSON catalogs. Keys are stable and
parameters use named Python format fields. Use `t(key, **parameters)` for owned
text; leave database identifiers, records, expressions and user-authored labels as
ordinary strings. Source-text lookup is restricted to explicitly marked text.

`Message` retains its key and parameters until the UI serializes it for a client.
`join_text` preserves these markers through composed captions. `HelpHTML` translates
whole paragraphs, headings, list items and table cells. Keep inline links, formatting
and code samples in their named placeholders. Each translation can move those
placeholders to fit the sentence. Neither calls a network
service. Run `python scripts/check_translations.py` and the localization tests after
editing catalogs. Every language must have the same keys and named parameters.

Grid strings are adapted from the AG Grid community locale package, retrieved
2026-12-03 from https://github.com/ag-grid/ag-grid/tree/latest/community-modules/locale/src.
Its MIT license is included in AG-GRID-LICENSE.txt. DBVisual retains its fixed
numeric separators and ISO date hints independently of the selected UI language.
