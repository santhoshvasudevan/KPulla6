"""Run contribution-review contention tests on an explicitly isolated PostgreSQL DB.

Uses KPULLA6_REVIEW_DATABASE_URL only; never falls back to the development .env.
See docs/workflows.md for the disposable Docker setup.
"""

import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse


def main():
    url = os.environ.get("KPULLA6_REVIEW_DATABASE_URL", "")
    parsed = urlparse(url)
    name = parsed.path.lstrip("/")
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or parsed.port != 15439
        or parsed.username != "acceptance"
        or not re.fullmatch(r"kpulla6_acceptance_[A-Za-z0-9_]+", name)
    ):
        raise SystemExit(
            "Set KPULLA6_REVIEW_DATABASE_URL to the disposable acceptance server: "
            "acceptance@127.0.0.1:15439/kpulla6_acceptance_<suffix>. "
            "Development database settings are not accepted."
        )

    backend = Path(__file__).resolve().parents[2] / "backend"
    sys.path.insert(0, str(backend))
    os.chdir(backend)
    os.environ["DATABASE_URL"] = url
    os.environ["DJANGO_TEST_USE_SQLITE"] = "0"
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    sys.dont_write_bytecode = True

    from django.conf import settings

    database = settings.DATABASES["default"]
    assert database["ENGINE"] == "django.db.backends.postgresql"
    assert database["HOST"] in {"127.0.0.1", "localhost"}
    assert str(database["PORT"]) == "15439"
    assert database["NAME"] == name and database["USER"] == "acceptance"
    database["TEST"] = {"NAME": f"test_{name}"}
    database["OPTIONS"] = {
        "connect_timeout": 3,
        "options": "-c statement_timeout=8000 -c lock_timeout=6000",
    }

    import django

    django.setup()
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user")
        assert cursor.fetchone() == (name, "acceptance")
    connection.close()
    print(f"Verified isolated acceptance database {name} on port 15439", flush=True)

    import pytest

    return pytest.main([
        "-p", "no:cacheprovider", str(backend / "tests/test_review_scope_concurrency_pg.py"),
        str(backend / "tests/test_savings_funding_concurrency_pg.py"),
        "-q", "--tb=short",
    ])


if __name__ == "__main__":
    raise SystemExit(main())
