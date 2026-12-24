from transactions.stock_price_views import StockPricePreviewView, StockPriceExceptionView, StockPriceFetchView
from market_data.views import StockSearchView
from django.urls import include, path

from api.views import HealthView
from portfolios.holdings_views import PortfolioAssetDetailView, PortfolioHoldingsView
from portfolios.allocation_history_views import PortfolioAllocationHistoryView
from portfolios.net_contributions_views import PortfolioNetContributionsView
from portfolios.reconciliation_views import (
    PortfolioReconciliationCheckpointSupersedeView,
    PortfolioReconciliationCheckpointView,
    PortfolioReconciliationConfirmView,
    PortfolioReconciliationEvidenceView,
    PortfolioReconciliationReportView,
)
from portfolios.dashboard_pair_views import (
    DashboardLinkedRangeView,
    DashboardValuationPairCheckView,
    DashboardValuationPairRetryView,
    DashboardValuationPairView,
)
from portfolios.performance_views import PortfolioPerformanceView
from portfolios.summary_views import PortfolioSummaryView
from portfolios.views import PortfolioDetailView, PortfolioListCreateView
from settings_app.views import SettingsView
from market_data.category_views import PersonalFundCategoryView
from market_data.views import (
    BenchmarkIndicesView,
    MutualFundSchemeSearchView,
    NavAmountPreviewView,
    NavFetchMissingView,
    NavLookupView,
    NavProvisionalPreviewView,
    NavRefreshView,
    PortfolioForceSyncView,
    PricesRefreshView,
)
from transactions.views import (
    BrokerStockImportApplyView,
    BrokerStockImportPreviewView,
    BrokerTransferComponentListView,
    BrokerTransferLinkView,
    MutualFundFolioSuggestionView,
    StatementCorrectionApplyView,
    StatementCorrectionCandidatesView,
    StatementCorrectionDetailView,
    StatementCorrectionPreviewView,
    TransactionCsvImportCashPreviewView,
    TransactionCsvImportView,
    TransactionDetailView,
    TransactionFilterOptionsView,
    TransactionListCreateView,
    PendingMutualFundPurchaseView,
    PendingMutualFundCompletionPreviewView,
    PendingMutualFundCompletionView,
    PendingMutualFundRedemptionView,
    PendingMutualFundRedemptionCorrectionView,
    PendingMutualFundRedemptionReceiptPreviewView,
    PendingMutualFundRedemptionReceiptView,
    PendingMutualFundRedemptionVerificationPreviewView,
    PendingMutualFundRedemptionVerificationView,
    TransactionReviewView,
)
from debt.report_views import (
    FixedDepositInterestReportExportView,
    FixedDepositInterestReportView,
    FixedDepositRenewalAuditReportView,
)

urlpatterns = [
    path("transactions/<int:transaction_id>/stock-price/exception", StockPriceExceptionView.as_view()),
    path("transactions/stock-price/fetch", StockPriceFetchView.as_view()),
    path("transactions/stock-price/preview", StockPricePreviewView.as_view(), name="stock-price-preview"),
    path("stocks/search", StockSearchView.as_view(), name="stock-search"),
    path("portfolio/fund-categories/<str:scheme_code>", PersonalFundCategoryView.as_view()),
    path("auth/", include("accounts.urls")),
    path("cash/", include("cash.urls")),
    path("", include("debt.urls")),
    path("analytics/", include("analytics.urls")),
    path("health", HealthView.as_view(), name="health"),
    path("settings", SettingsView.as_view(), name="settings"),
    path("portfolios", PortfolioListCreateView.as_view(), name="portfolio-list-create"),
    path(
        "portfolios/<int:portfolio_id>",
        PortfolioDetailView.as_view(),
        name="portfolio-detail",
    ),
    path(
        "portfolio/holdings",
        PortfolioHoldingsView.as_view(),
        name="portfolio-holdings",
    ),
    path(
        "portfolio/summary",
        PortfolioSummaryView.as_view(),
        name="portfolio-summary",
    ),
    path(
        "portfolio/performance",
        PortfolioPerformanceView.as_view(),
        name="portfolio-performance",
    ),
    path(
        "portfolio/dashboard-valuation-pair",
        DashboardValuationPairView.as_view(),
        name="portfolio-dashboard-valuation-pair",
    ),
    path(
        "portfolio/dashboard-valuation-pair/check",
        DashboardValuationPairCheckView.as_view(),
        name="portfolio-dashboard-valuation-pair-check",
    ),
    path(
        "portfolio/dashboard-valuation-pair/retry",
        DashboardValuationPairRetryView.as_view(),
        name="portfolio-dashboard-valuation-pair-retry",
    ),
    path(
        "portfolio/dashboard-linked-range",
        DashboardLinkedRangeView.as_view(),
        name="portfolio-dashboard-linked-range",
    ),
    path(
        "portfolio/allocation-history",
        PortfolioAllocationHistoryView.as_view(),
        name="portfolio-allocation-history",
    ),
    path(
        "portfolio/net-contributions",
        PortfolioNetContributionsView.as_view(),
        name="portfolio-net-contributions",
    ),
    path(
        "portfolio/reconciliation-report",
        PortfolioReconciliationReportView.as_view(),
        name="portfolio-reconciliation-report",
    ),
    path(
        "portfolio/reconciliation/checkpoints",
        PortfolioReconciliationCheckpointView.as_view(),
        name="portfolio-reconciliation-checkpoint",
    ),
    path(
        "portfolio/reconciliation/checkpoints/<int:checkpoint_id>/supersede",
        PortfolioReconciliationCheckpointSupersedeView.as_view(),
        name="portfolio-reconciliation-checkpoint-supersede",
    ),
    path(
        "portfolio/reconciliation/evidence",
        PortfolioReconciliationEvidenceView.as_view(),
        name="portfolio-reconciliation-evidence",
    ),
    path(
        "portfolio/reconciliation/confirm",
        PortfolioReconciliationConfirmView.as_view(),
        name="portfolio-reconciliation-confirm",
    ),
    path(
        "portfolio/assets/<str:asset_symbol>",
        PortfolioAssetDetailView.as_view(),
        name="portfolio-asset-detail",
    ),
    path("transactions", TransactionListCreateView.as_view(), name="transaction-list-create"),
    path(
        "transactions/pending-purchases",
        PendingMutualFundPurchaseView.as_view(),
        name="transaction-pending-purchases",
    ),
    path(
        "transactions/pending-purchases/<int:purchase_id>/completion-preview",
        PendingMutualFundCompletionPreviewView.as_view(),
        name="transaction-pending-purchase-completion-preview",
    ),
    path(
        "transactions/pending-purchases/<int:purchase_id>/complete",
        PendingMutualFundCompletionView.as_view(),
        name="transaction-pending-purchase-complete",
    ),
    path(
        "transactions/pending-redemptions",
        PendingMutualFundRedemptionView.as_view(),
        name="transaction-pending-redemptions",
    ),
    path(
        "transactions/pending-redemptions/<int:redemption_id>/correct",
        PendingMutualFundRedemptionCorrectionView.as_view(),
        name="transaction-pending-redemption-correct",
    ),
    path(
        "transactions/pending-redemptions/<int:redemption_id>/receipt-preview",
        PendingMutualFundRedemptionReceiptPreviewView.as_view(),
        name="transaction-pending-redemption-receipt-preview",
    ),
    path(
        "transactions/pending-redemptions/<int:redemption_id>/receipt",
        PendingMutualFundRedemptionReceiptView.as_view(),
        name="transaction-pending-redemption-receipt",
    ),
    path(
        "transactions/pending-redemptions/<int:redemption_id>/verification-preview",
        PendingMutualFundRedemptionVerificationPreviewView.as_view(),
        name="transaction-pending-redemption-verification-preview",
    ),
    path(
        "transactions/pending-redemptions/<int:redemption_id>/verify",
        PendingMutualFundRedemptionVerificationView.as_view(),
        name="transaction-pending-redemption-verify",
    ),
    path(
        "transactions/review",
        TransactionReviewView.as_view(),
        name="transaction-review",
    ),
    path(
        "transactions/filter-options",
        TransactionFilterOptionsView.as_view(),
        name="transaction-filter-options",
    ),
    path(
        "transactions/import-csv/preview-cash",
        TransactionCsvImportCashPreviewView.as_view(),
        name="transaction-import-csv-preview-cash",
    ),
    path(
        "transactions/import-csv",
        TransactionCsvImportView.as_view(),
        name="transaction-import-csv",
    ),
    path(
        "transactions/broker-stock-import/preview",
        BrokerStockImportPreviewView.as_view(),
        name="transaction-broker-stock-import-preview",
    ),
    path(
        "transactions/broker-stock-import/apply",
        BrokerStockImportApplyView.as_view(),
        name="transaction-broker-stock-import-apply",
    ),
    path(
        "transactions/broker-stock-import/transfer-components",
        BrokerTransferComponentListView.as_view(),
        name="transaction-broker-transfer-components",
    ),
    path(
        "transactions/broker-stock-import/transfer-links",
        BrokerTransferLinkView.as_view(),
        name="transaction-broker-transfer-link",
    ),
    path(
        "statement-corrections/candidates",
        StatementCorrectionCandidatesView.as_view(),
        name="statement-correction-candidates",
    ),
    path(
        "statement-corrections/preview",
        StatementCorrectionPreviewView.as_view(),
        name="statement-correction-preview",
    ),
    path(
        "statement-corrections/apply",
        StatementCorrectionApplyView.as_view(),
        name="statement-correction-apply",
    ),
    path(
        "statement-corrections/<int:proposal_id>",
        StatementCorrectionDetailView.as_view(),
        name="statement-correction-detail",
    ),
    path(
        "transactions/<int:transaction_id>",
        TransactionDetailView.as_view(),
        name="transaction-detail",
    ),
    path("prices/refresh", PricesRefreshView.as_view(), name="prices-refresh"),
    path("nav/refresh", NavRefreshView.as_view(), name="nav-refresh"),
    path("nav/lookup", NavLookupView.as_view(), name="nav-lookup"),
    path(
        "mutual-funds/schemes",
        MutualFundSchemeSearchView.as_view(),
        name="mutual-fund-scheme-search",
    ),
    path(
        "mutual-funds/folios",
        MutualFundFolioSuggestionView.as_view(),
        name="mutual-fund-folio-suggestions",
    ),
    path("nav/fetch-missing", NavFetchMissingView.as_view(), name="nav-fetch-missing"),
    path(
        "nav/provisional-preview",
        NavProvisionalPreviewView.as_view(),
        name="nav-provisional-preview",
    ),
    path(
        "nav/amount-preview",
        NavAmountPreviewView.as_view(),
        name="nav-amount-preview",
    ),
    path("benchmarks/indices", BenchmarkIndicesView.as_view(), name="benchmark-indices"),
    path("portfolio/force-sync", PortfolioForceSyncView.as_view(), name="portfolio-force-sync"),
    path(
        "reports/fixed-deposit-interest",
        FixedDepositInterestReportView.as_view(),
        name="fixed-deposit-interest-report",
    ),
    path(
        "reports/fixed-deposit-interest/export.csv",
        FixedDepositInterestReportExportView.as_view(),
        name="fixed-deposit-interest-report-export",
    ),
    path(
        "reports/fixed-deposit-renewal-audit",
        FixedDepositRenewalAuditReportView.as_view(),
        name="fixed-deposit-renewal-audit-report",
    ),
]
