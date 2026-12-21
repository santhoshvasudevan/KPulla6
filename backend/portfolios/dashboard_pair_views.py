from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from portfolios.saved_dashboard_pair import lookup_saved_pair, saved_pair_runtime_allowed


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
