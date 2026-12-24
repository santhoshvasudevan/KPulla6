from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    publish_saved_dashboard_pair,
    require_saved_pair_runtime_before_write,
)


class Command(BaseCommand):
    help = (
        "Publish one saved Summary and default 1Y Value History pair for a "
        "synthetic disposable owner. Refuses live, hosted, or unproven databases."
    )

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)

    def handle(self, *args, **options):
        try:
            require_saved_pair_runtime_before_write()
        except SavedDashboardPairError as exc:
            raise CommandError(str(exc)) from exc
        username = options["username"]
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError("owner not found")
        try:
            result = publish_saved_dashboard_pair(user)
        except SavedDashboardPairError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"published version={result['version']} valuation_date={result['valuation_date']}"
        )
