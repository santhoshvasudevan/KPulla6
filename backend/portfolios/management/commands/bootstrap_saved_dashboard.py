from django.core.management.base import BaseCommand, CommandError

from portfolios.saved_dashboard_bootstrap import bootstrap_saved_dashboard
from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    require_saved_pair_runtime_before_write,
)


class Command(BaseCommand):
    help = (
        "Derive saved Dashboard defaults for a bounded owner batch. "
        "Never writes source ledgers. Refuses live, hosted, or unproven databases."
    )

    def add_arguments(self, parser):
        parser.add_argument("--max-owners", type=int, default=1)
        parser.add_argument("--after-user-id", type=int, default=None)

    def handle(self, *args, **options):
        try:
            require_saved_pair_runtime_before_write()
            result = bootstrap_saved_dashboard(
                max_owners=options["max_owners"],
                after_user_id=options["after_user_id"],
            )
        except SavedDashboardPairError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            "processed={processed} published={published} failed={failed} "
            "last_user_id={last_user_id} remaining={remaining} status={status}".format(
                **result
            )
        )
        if result["failed"]:
            raise CommandError(result["error"] or "bootstrap failed")
