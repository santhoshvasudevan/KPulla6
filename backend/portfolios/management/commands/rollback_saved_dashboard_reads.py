from django.core.management.base import BaseCommand, CommandError

from portfolios.saved_dashboard_bootstrap import rollback_saved_dashboard_reads
from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    require_saved_pair_runtime_before_write,
)


class Command(BaseCommand):
    help = (
        "Disable saved Dashboard reads so clients fall back independently. "
        "Does not edit source ledgers. Refuses live, hosted, or unproven databases."
    )

    def handle(self, *args, **options):
        try:
            require_saved_pair_runtime_before_write()
            result = rollback_saved_dashboard_reads()
        except SavedDashboardPairError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"serving_enabled={result['serving_enabled']} "
            f"disabled_sets={result['disabled_sets']}"
        )
