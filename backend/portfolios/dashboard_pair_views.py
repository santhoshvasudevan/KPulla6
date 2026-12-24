from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from portfolios.saved_dashboard_linked_ranges import (
    attach_linked_range,
    lookup_saved_linked_range,
)
from portfolios.saved_dashboard_pair import lookup_saved_pair, saved_pair_runtime_allowed
from portfolios.saved_dashboard_patch import attach_chart_delivery
from portfolios.saved_dashboard_refresh import retry_failed_refresh


def _private_no_store(response: Response) -> Response:
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    return response


class DashboardValuationPairView(APIView):
    """Authenticated paired read. Misses fall back; this GET never builds."""

    def get(self, request):
        if not saved_pair_runtime_allowed():
            return _private_no_store(
                Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
            )
        pair = lookup_saved_pair(request.user, request.query_params)
        if pair is None:
            return _private_no_store(
                Response({"status": "unavailable"}, status=status.HTTP_200_OK)
            )
        return _private_no_store(Response(pair))


class DashboardValuationPairCheckView(APIView):
    """Version-aware pair check. Never builds, writes, or enqueues."""

    def post(self, request):
        if not saved_pair_runtime_allowed():
            return _private_no_store(
                Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
            )
        query = request.data if isinstance(request.data, dict) else {}
        pair = lookup_saved_pair(request.user, query)
        if pair is None:
            return _private_no_store(
                Response({"status": "unavailable"}, status=status.HTTP_200_OK)
            )
        held = query.get("held_version")
        try:
            held_version = int(held) if held not in (None, "") else None
        except (TypeError, ValueError):
            held_version = None
        pair["held_version"] = held_version
        pair["replaced"] = bool(
            held_version is not None and pair.get("version") != held_version
        )
        pair = attach_linked_range(request.user, query, pair)
        pair = attach_chart_delivery(request.user, query, pair)
        return _private_no_store(Response(pair))


class DashboardLinkedRangeView(APIView):
    """Authenticated linked-range read. Misses fall back; this GET never builds."""

    def get(self, request):
        if not saved_pair_runtime_allowed():
            return _private_no_store(
                Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
            )
        linked = lookup_saved_linked_range(request.user, request.query_params)
        if linked is None:
            return _private_no_store(
                Response({"status": "unavailable"}, status=status.HTTP_200_OK)
            )
        return _private_no_store(Response(linked))


class DashboardValuationPairRetryView(APIView):
    """Explicit retry of failed refresh work. Does not compute on the read path."""

    def post(self, request):
        if not saved_pair_runtime_allowed():
            return _private_no_store(
                Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
            )
        retried = retry_failed_refresh(request.user)
        return _private_no_store(
            Response({"status": "queued" if retried else "unavailable"})
        )
