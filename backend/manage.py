#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys

# Commands that touch the selected application database before meaningful work.
_DB_BANNER_COMMANDS = {
    "runserver",
    "migrate",
    "makemigrations",
    "showmigrations",
    "sqlmigrate",
    "dbshell",
    "shell",
    "seed_initial_data",
    "sync_prices",
    "sync_benchmarks",
    "sync_fx_rates",
    "sync_mutual_fund_navs",
    "sync_market_data",
}


def _maybe_print_db_target_banner(argv: list[str]) -> None:
    if len(argv) < 2:
        return
    command = argv[1]
    if command not in _DB_BANNER_COMMANDS:
        return
    if os.environ.get("DJANGO_TEST_USE_SQLITE") == "1":
        return
    if os.environ.get("KPULLA6_SUPPRESS_DB_TARGET_BANNER") == "1":
        return
    try:
        from django.conf import settings

        if not settings.configured:
            return
        banner = getattr(settings, "KPULLA6_DB_TARGET_BANNER", "")
        mode = getattr(settings, "KPULLA6_DB_TARGET_MODE", "")
        if banner and mode != "sqlite":
            print(banner, flush=True)
    except Exception:
        # Banner is operator UX; never block command dispatch if settings are mid-load.
        return


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc

    # Import settings early so invalid targets fail before command bodies run,
    # and so the credential-safe banner can print for DB-touching commands.
    import django

    django.setup()
    _maybe_print_db_target_banner(sys.argv)
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
