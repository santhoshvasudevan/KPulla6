from django.core.management.base import BaseCommand, CommandError

from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    require_saved_pair_runtime_before_write,
)
from portfolios.saved_dashboard_refresh import process_one_refresh


class Command(BaseCommand):
    help = (
        "Claim and publish one bounded saved Dashboard pair refresh. "
        "Refuses live, hosted, or unproven databases."
    )

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", default=True)
        parser.add_argument("--max-jobs", type=int, default=1)

    def handle(self, *args, **options):
        try:
            require_saved_pair_runtime_before_write()
        except SavedDashboardPairError as exc:
            raise CommandError(str(exc)) from exc
        max_jobs = max(1, min(int(options["max_jobs"]), 8))
        processed = 0
        published = 0
        while processed < max_jobs:
            try:
                result = process_one_refresh()
            except SavedDashboardPairError as exc:
                raise CommandError(str(exc)) from exc
            if result is None:
                break
            processed += 1
            if result.get("published"):
                published += 1
                self.stdout.write(
                    f"published version={result['version']} "
                    f"valuation_date={result['valuation_date']}"
                )
            else:
                self.stdout.write(f"refresh skipped reason={result.get('reason')}")
        if processed == 0:
            self.stdout.write("no refresh work")
        else:
            self.stdout.write(f"processed={processed} published={published}")
