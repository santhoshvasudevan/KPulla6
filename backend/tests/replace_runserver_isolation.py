"""Test-only process-table filter for disposable backup/replace success paths.

Production replacement still enumerates the real host process table and refuses
any visible ``manage.py runserver``. Tests that must exercise restore while a
maintainer dev server stays up hide only the runserver PIDs that were already
visible when the test invocation started. A runserver that appears later stays
visible, so the real refusal still fires. This module is not imported by
production commands.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = REPO_ROOT / "scripts" / "acceptance"
if str(ACCEPTANCE) not in sys.path:
    sys.path.insert(0, str(ACCEPTANCE))

from supabase_backup_replace_lib import (  # noqa: E402
    is_django_runserver_arg_line,
    list_host_process_arg_rows,
)


def visible_runserver_pids() -> set[int]:
    return {
        pid
        for pid, args in list_host_process_arg_rows()
        if is_django_runserver_arg_line(args)
    }


def process_rows_hiding_pids(hidden_pids: set[int]):
    hidden = set(hidden_pids)

    def _list() -> list[tuple[int, str]]:
        rows = list_host_process_arg_rows()
        return [(pid, args) for pid, args in rows if pid not in hidden]

    return _list


def install_preexisting_runserver_filter() -> set[int]:
    """Patch the imported replace library inside this test process only."""
    import supabase_backup_replace_lib as lib

    hidden = visible_runserver_pids()
    lib.list_host_process_arg_rows = process_rows_hiding_pids(hidden)
    return hidden


def install_preexisting_runserver_filter_for_synthetic_fixture(monkeypatch) -> set[int]:
    """Hide preexisting runserver PIDs only for an invoked synthetic fixture."""
    import supabase_backup_replace_lib as lib

    hidden = visible_runserver_pids()
    monkeypatch.setattr(
        lib,
        "list_host_process_arg_rows",
        process_rows_hiding_pids(hidden),
    )
    return hidden
