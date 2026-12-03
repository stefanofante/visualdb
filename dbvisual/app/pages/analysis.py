"""The detached analysis page: a live analysis in its own window or tab.

``/analysis/<session id>`` shows the analysis of an open Sheet or Report. It is
a different browser client from the editor, subscribed to the same session, so
it follows the editor's edits, filters and selection without stealing its focus.

The session id is an unguessable token created when the editor opened the
analysis. The page also refuses to show data under another identity than the one
the session was opened with. When the editor closes, the page says that the
live link ended and how to reopen the saved analysis.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from nicegui import ui

from dbvisual.app.analysis.session import get_session
from dbvisual.app.components.analysis_view import AnalysisView
from dbvisual.app.identity import get_identity


@ui.page("/analysis/{session_id}")
def analysis_page(session_id: str) -> None:
    """Render the detached view of one live analysis."""
    ui.colors(primary="#2563eb")
    from dbvisual.app.appearance import install

    install()
    session = get_session(session_id)
    with ui.column().classes("w-full p-3 gap-2"):
        if session is None or session.ended:
            ui.label(tr("analysis.this_analysis_is_no_longer_live_e0edc9")).classes(
                "text-xl font-bold"
            )
            ui.label(tr("analysis.its_sheet_or_report_was_closed_or_b96c1b"))
            return
        if session.identity != get_identity():
            ui.label(
                tr("analysis.this_analysis_belongs_to_another_identity_df47ca")
            ).classes("text-xl font-bold")
            ui.label(
                tr("analysis.the_local_identity_changed_after_the_analysis_50be95")
            )
            return
        source = session.source
        with ui.row().classes("w-full items-center gap-3"):
            ui.label(source.title).classes("text-xl font-bold")
            ui.label(
                tr(
                    "analysis.live_analysis_of_this_source_kind_ab79c2",
                    source_kind=source.kind,
                )
            ).classes("text-sm text-gray-600")
        AnalysisView(session, detached=True)
