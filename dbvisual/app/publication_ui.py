"""Link saved Python results to existing editors, without starting Python."""

from __future__ import annotations

from nicegui import ui, run

from dbvisual.app.definitions import validated_json
from dbvisual.app.form_service import FormSpec, FormElement
from dbvisual.app.notebook_store import notebook_url
from dbvisual.app.publications import reference, locate, identity, resolve, check
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.state import get_state
from dbvisual.app.workspace import navigate
from dbvisual.i18n import t


def msg(key):
    return t("workspace.output_" + key)


def linked_report(state, ref, base=None):
    """Make a report from the saved copy, rejecting incomplete or obsolete output."""
    from dbvisual.app.notebook_runtime import published_plot

    _, book, _, payload = locate(ref, base)
    item = identity(state, book)
    check(item, "missing")
    row, source, _, _ = item
    resolve(ref, row["id"], state=state, base=base)
    plot = published_plot(payload)
    report = ReportSpec(
        connection_id=row["id"],
        source="notebook",
        output=ref,
        analyses=[plot.analysis] if plot else [],
    )
    return source, report


def dashboard(state, report, definition_id, metric="", aggregation="sum", base=None):
    _, book, _, _ = locate(report.output, base)
    _, _, spec, _ = identity(state, book)
    check(spec.get("spec"), "missing")
    common = dict(source_definition_id=definition_id)
    blocks = []
    if metric:
        check(metric in report.output.fields, "type")
        unit = report.output.units.get(metric, "")
        blocks.append(
            FormElement(
                id="metric",
                kind="summary",
                label=f"{metric} {unit}".strip(),
                field=metric,
                aggregation=aggregation,
                indicator={"display":"kpi","unit":unit},
                row=len(blocks),
                **common,
            )
        )
    for analysis in report.analyses:
        blocks.append(
            FormElement(
                id="chart" + analysis.id,
                kind="chart",
                label=analysis.name,
                row=len(blocks),
                analysis_id=analysis.id,
                **common,
            )
        )
    blocks.append(FormElement(id="data", kind="table", row=len(blocks), **common))
    return FormSpec(
        connection_id=report.connection_id,
        spec=spec["spec"],
        mode="results",
        layout=blocks,
    )


def publication_controls(runtime, cell, payload):
    meta = payload.get("publication") or {}
    if not meta.get("id"):
        return
    try:
        ref = reference(runtime.notebook, cell, payload)
        details = " · ".join(
            f"{key} ({value}) {ref.units.get(key, '')}"
            for key, value in ref.fields.items()
        )
        ui.label(details).classes("text-xs")
        revisions = [
            f"{item['scope']} #{item['revision']}" for item in meta.get("inputs", [])
        ]
        ui.label(" · ".join([str(meta["time"]), *revisions])).classes("text-xs")
    except (ValueError, TypeError, KeyError):
        return

    def link():
        with ui.dialog() as dialog, ui.card().classes("w-[540px] max-w-full"):
            ui.label(msg("link")).classes("font-semibold")
            name = ui.input(t("designer.label"), value=payload["name"]).classes(
                "w-full"
            )
            ui.label(msg("inert")).classes("text-sm")
            error = ui.label().classes("text-negative")

            async def save():
                try:
                    check(name.value.strip(), "missing")
                    check(not runtime.running_cell and not runtime.is_stale(cell.id))
                    runtime.save()
                    state = runtime.app_state
                    source, report = await run.io_bound(linked_report, state, ref)
                    saved = validated_json(
                        "report", report.model_dump(mode="json"), state.store
                    )
                    did = state.store.create_definition_in(
                        source["app_id"], "report", name.value.strip(), saved
                    )
                except (ValueError, LookupError) as exc:
                    error.set_text(str(exc))
                    return
                except Exception:
                    error.set_text(msg("save_error"))
                    return
                dialog.close()
                navigate(f"/reports/{did}")

            with ui.row():
                ui.button(t("common.save"), on_click=save).props(
                    "data-testid=output-save"
                )
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()

    ui.button(msg("link"), icon="link", on_click=link).props(
        "dense flat no-caps data-testid=output-link"
    )


def report_controls(report, definition):
    ref = report.output
    state = get_state()
    try:
        name, book, cell, payload = locate(ref)
        item = identity(state, book)
        check(
            item
            and item[0]["id"] == report.connection_id
            and item[0]["resource_id"] == ref.resource
        )
    except Exception:
        ui.label(msg("missing")).classes("text-negative")
        return
    with ui.row().classes("items-center gap-2"):
        ui.button(
            f"{name} · {book.cells.index(cell) + 1} · {payload['name']}",
            icon="code",
            on_click=lambda: navigate(notebook_url(name) + "?cell=" + cell.id),
        ).props("flat dense no-caps")
        ui.label(payload["publication"].get("time", "")).classes("text-xs")
        if not item[2].get("spec"):
            return

        def create():
            with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full"):
                label = ui.input(
                    t("designer.label"),
                    value=definition["name"] + " · " + str(t("workspace.output_dashboard")),
                ).classes("w-full")
                metric = ui.select(
                    list(ref.fields),
                    label=t("editor_query.field_c326a4"),
                    clearable=True,
                    value="value" if ref.kind == "scalar" else None,
                ).classes("w-full")
                aggregation = ui.select(
                    ["sum", "avg", "min", "max", "count"],
                    value="sum",
                    label=t("workspace.mcp_aggregate"),
                )
                error = ui.label().classes("text-negative")

                async def save():
                    try:
                        check(label.value.strip(), "missing")
                        await run.io_bound(resolve, ref, report.connection_id)
                        model = dashboard(
                            state,
                            report,
                            definition["id"],
                            metric.value,
                            aggregation.value,
                        )
                        saved = validated_json(
                            "form", model.model_dump(mode="json"), state.store
                        )
                        did = state.store.create_definition_in(
                            definition["app_id"], "form", label.value.strip(), saved
                        )
                    except (ValueError, LookupError) as exc:
                        error.set_text(str(exc))
                        return
                    except Exception:
                        error.set_text(msg("save_error"))
                        return
                    dialog.close()
                    navigate(f"/forms/{did}")

                with ui.row():
                    ui.button(t("common.save"), on_click=save)
                    ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
            dialog.open()

        ui.button(t("workspace.output_dashboard"), icon="dashboard", on_click=create).props(
            "flat dense no-caps data-testid=output-dashboard"
        )
