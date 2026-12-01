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
            ui.label("This analysis is no longer live").classes("text-xl font-bold")
            ui.label(
                "Its sheet or report was closed, or DBVisual was restarted. Open the "
                "sheet or report again and choose the saved analysis under Analyze."
            )
            return
        if session.identity != get_identity():
            ui.label("This analysis belongs to another identity").classes(
                "text-xl font-bold"
            )
            ui.label(
                "The local identity changed after the analysis was opened. Reopen it "
                "from its sheet or report."
            )
            return
        source = session.source
        with ui.row().classes("w-full items-center gap-3"):
            ui.label(source.title).classes("text-xl font-bold")
            ui.label(f"Live analysis of this {source.kind}").classes(
                "text-sm text-gray-600"
            )
        AnalysisView(session, detached=True)
