"""#105 confirmed amount preview, statement NAV evidence, and explicit differences."""

from datetime import date
from decimal import Decimal

import pytest

from finance.mutual_fund_amounts import (
    ClassifiedAmountError,
    classified_fees,
    preview_confirmed_amount,
)
from market_data.models import AssetType, HistoricalPrice

URL = "/api/v1/nav/amount-preview"


def _body(**overrides):
    base = {
        "scheme_code": "120503",
        "nav_date": "2026-03-15",
        "investment_date": "2026-03-10",
        "units_allotted": "100",
        "paid_value": "4255.00",
        "type": "BUY",
    }
    base.update(overrides)
    return base


def test_preview_rounds_half_up_and_does_not_infer_a_fee():
    preview = preview_confirmed_amount(
        nav=Decimal("15.2885"),
        units=Decimal("65.4321"),
        paid_value=Decimal("1000"),
        txn_type="BUY",
        statement_nav=Decimal("15.30"),
    )
    assert preview["market_value"] == Decimal("1000.3587")
    assert preview["difference"] == Decimal("-0.3587")
    assert preview["direction"] == "payment_below_value"
    assert preview["charge_amount"] is None
    assert preview["classification_required"] is True
    assert preview["classes"] == ["charges", "tax", "rounding", "unresolved"]
    assert preview["statement_conflict"] is True
    assert preview["fees_inferred"] is False


def test_sell_gap_below_value_offers_a_positive_charge_only():
    preview = preview_confirmed_amount(
        nav=Decimal("42.5"),
        units=Decimal("10"),
        paid_value=Decimal("400"),
        txn_type="SELL",
    )
    assert preview["market_value"] == Decimal("425.0000")
    assert preview["difference"] == Decimal("-25.0000")
    assert preview["direction"] == "proceeds_below_value"
    assert preview["charge_amount"] == Decimal("25.0000")


@pytest.mark.django_db
def test_amount_preview_uses_exact_cache_and_keeps_statement_evidence(
    api_client, legacy_seeded, monkeypatch
):
    def boom(*_args, **_kwargs):
        raise AssertionError("NAV provider was called")

    monkeypatch.setattr(
        "market_data.providers.mutual_fund_nav_provider.AmfiNavProvider.get_latest_nav",
        boom,
    )
    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2026, 3, 15),
        close_price=Decimal("42.500000"),
        currency="INR",
    )
    before = list(HistoricalPrice.objects.values_list("close_price", flat=True))

    buy = api_client.post(URL, _body(statement_nav="42.62"), format="json")
    sell = api_client.post(
        URL, _body(type="SELL", paid_value="4300.00", statement_nav="42.50"), format="json"
    )
    missing = api_client.post(URL, _body(nav_date="2026-03-16"), format="json")
    other_day = api_client.post(URL, _body(nav_date="2026-03-14"), format="json")

    assert buy.status_code == 200, buy.json()
    assert buy.json()["status"] == "available"
    assert buy.json()["nav"] == "42.500000"
    assert buy.json()["market_value"] == "4250.0000"
    assert buy.json()["difference"] == "5.0000"
    assert buy.json()["direction"] == "payment_above_value"
    assert buy.json()["charge_amount"] == "5.0000"
    assert buy.json()["classification_required"] is True
    assert buy.json()["statement_conflict"] is True
    assert buy.json()["fees_inferred"] is False
    assert "fees" not in buy.json()
    assert sell.json()["direction"] == "proceeds_above_value"
    assert sell.json()["charge_amount"] is None
    assert sell.json()["statement_conflict"] is False
    assert missing.json()["status"] == "missing"
    assert missing.json()["market_value"] is None
    assert missing.json()["classification_required"] is False
    assert other_day.json()["status"] == "missing"
    assert list(HistoricalPrice.objects.values_list("close_price", flat=True)) == before


@pytest.mark.django_db
def test_amount_preview_rejects_bad_input_and_anonymous(api_client, anon_client, legacy_seeded):
    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2026, 3, 15),
        close_price=Decimal("42.5"),
        currency="INR",
    )
    denied = anon_client.post(URL, _body(), format="json")
    units = api_client.post(URL, _body(units_allotted="0"), format="json")
    paid = api_client.post(URL, _body(paid_value="-1"), format="json")
    assert denied.status_code in (401, 403)
    assert units.status_code == 400
    assert paid.status_code == 400


@pytest.mark.django_db
def test_write_keeps_cached_nav_and_statement_units(
    api_client, legacy_seeded
):
    from tests.test_cash_aware_transactions_api import _mf_payload

    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2023, 1, 20),
        close_price=Decimal("15.288500"),
        currency="INR",
    )
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            investment_date="2023-01-20",
            nav_date="2023-01-20",
            nav="15.228500",
            units_allotted="65",
            paid_value="1000.00",
            market_value="989.8525",
            fees="0",
            statement_nav="15.228500",
            amount_difference_class="rounding",
        ),
        format="json",
    )
    assert created.status_code == 201, created.json()
    body = created.json()
    assert body["nav"] == body["price_per_share"] == 15.2885
    assert body["statement_nav"] == 15.2285
    assert body["amount_difference_class"] == "rounding"
    assert body["units_allotted"] == 65
    assert body["paid_value"] == 1000
    assert body["market_value"] == 989.8525
    assert body["fees"] == 0
    stored = HistoricalPrice.objects.get(asset_symbol="120503", date=date(2023, 1, 20))
    assert stored.close_price == Decimal("15.288500")

    omitted = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            investment_date="2023-01-20",
            nav_date="2023-01-20",
            nav="15.288500",
            units_allotted="1",
            paid_value="20",
            market_value="15.2885",
            folio_number="OTHER",
        ),
        format="json",
    )
    assert omitted.status_code == 201, omitted.json()
    assert omitted.json()["fees"] == 4.7115
    assert omitted.json()["statement_nav"] is None
    assert omitted.json()["amount_difference_class"] == ""


def test_classified_non_charge_keeps_a_missing_or_zero_fee():
    shared = dict(
        nav=Decimal("42.5"),
        units=Decimal("100"),
        paid_value=Decimal("4255"),
        txn_type="BUY",
    )
    assert classified_fees(**shared, amount_class="tax", fees=None) == Decimal("0.0000")
    assert classified_fees(**shared, amount_class="rounding", fees=Decimal("0")) == Decimal("0.0000")
    with pytest.raises(ClassifiedAmountError, match="not stored as a fee"):
        classified_fees(**shared, amount_class="unresolved", fees=Decimal("5"))


def test_classified_charges_require_the_current_positive_gap():
    shared = dict(nav=Decimal("42.5"), units=Decimal("100"), txn_type="BUY")
    assert classified_fees(
        **shared, paid_value=Decimal("4255"), amount_class="charges", fees=Decimal("5")
    ) == Decimal("5.0000")
    with pytest.raises(ClassifiedAmountError, match="fees is required"):
        classified_fees(
            **shared, paid_value=Decimal("4255"), amount_class="charges", fees=None
        )
    with pytest.raises(ClassifiedAmountError, match="does not match the charge"):
        classified_fees(
            **shared, paid_value=Decimal("4255"), amount_class="charges", fees=Decimal("0")
        )
    with pytest.raises(ClassifiedAmountError, match="do not apply"):
        classified_fees(
            **shared, paid_value=Decimal("4200"), amount_class="charges", fees=Decimal("50")
        )
    with pytest.raises(ClassifiedAmountError, match="do not apply"):
        classified_fees(
            nav=Decimal("42.5"),
            units=Decimal("10"),
            paid_value=Decimal("430"),
            txn_type="SELL",
            amount_class="charges",
            fees=Decimal("5"),
        )


def test_classified_charge_fails_when_the_cached_nav_changes():
    with pytest.raises(ClassifiedAmountError, match="Preview the amount again"):
        classified_fees(
            nav=Decimal("42.55"),
            units=Decimal("100"),
            paid_value=Decimal("4255"),
            txn_type="BUY",
            amount_class="charges",
            fees=Decimal("5"),
        )


@pytest.mark.django_db
def test_classified_write_does_not_infer_a_non_charge_and_rejects_a_bad_charge(
    api_client, legacy_seeded
):
    from tests.test_cash_aware_transactions_api import _mf_payload

    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2026, 3, 15),
        close_price=Decimal("42.500000"),
        currency="INR",
    )
    missing = api_client.post(
        "/api/v1/transactions",
        _mf_payload(amount_difference_class="tax"),
        format="json",
    )
    assert missing.status_code == 201, missing.json()
    assert missing.json()["fees"] == 0
    assert missing.json()["amount_difference_class"] == "tax"
    assert missing.json()["paid_value"] == 4255

    zero = api_client.post(
        "/api/v1/transactions",
        _mf_payload(folio_number="ZERO", amount_difference_class="charges", fees="0"),
        format="json",
    )
    assert zero.status_code == 400
    assert "does not match the charge" in str(zero.json())

    wrong = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            folio_number="LOW",
            paid_value="4200.00",
            amount_difference_class="charges",
            fees="50",
        ),
        format="json",
    )
    assert wrong.status_code == 400
    assert "do not apply" in str(wrong.json())

    charged = api_client.post(
        "/api/v1/transactions",
        _mf_payload(folio_number="FEE", amount_difference_class="charges", fees="5"),
        format="json",
    )
    assert charged.status_code == 201, charged.json()
    assert charged.json()["fees"] == 5


@pytest.mark.django_db
def test_legacy_edit_keeps_evidence_until_the_scheme_date_changes_and_nav_change_fails(
    api_client, legacy_seeded
):
    from tests.test_cash_aware_transactions_api import _mf_payload

    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2026, 3, 15),
        close_price=Decimal("42.500000"),
        currency="INR",
    )
    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date(2026, 3, 16),
        close_price=Decimal("42.500000"),
        currency="INR",
    )
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            statement_nav="42.620000",
            amount_difference_class="rounding",
            fees="0",
        ),
        format="json",
    )
    assert created.status_code == 201, created.json()
    txn_id = created.json()["id"]

    kept = api_client.put(
        f"/api/v1/transactions/{txn_id}",
        _mf_payload(folio_number="F2"),
        format="json",
    )
    assert kept.status_code == 200, kept.json()
    assert kept.json()["folio_number"] == "F2"
    assert kept.json()["statement_nav"] == 42.62
    assert kept.json()["amount_difference_class"] == "rounding"
    assert kept.json()["fees"] == 0
    assert kept.json()["units_allotted"] == 100
    assert kept.json()["paid_value"] == 4255

    moved = api_client.put(
        f"/api/v1/transactions/{txn_id}",
        _mf_payload(folio_number="F2", nav_date="2026-03-16", fees="0"),
        format="json",
    )
    assert moved.status_code == 200, moved.json()
    assert moved.json()["nav_date"] == "2026-03-16"
    assert moved.json()["statement_nav"] is None
    assert moved.json()["amount_difference_class"] == ""

    charged = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            folio_number="CHARGE",
            nav_date="2026-03-15",
            amount_difference_class="charges",
            fees="5",
        ),
        format="json",
    )
    assert charged.status_code == 201, charged.json()
    charge_id = charged.json()["id"]
    price = HistoricalPrice.objects.get(asset_symbol="120503", date=date(2026, 3, 15))
    price.close_price = Decimal("42.550000")
    price.save(update_fields=["close_price"])

    rejected = api_client.put(
        f"/api/v1/transactions/{charge_id}",
        _mf_payload(
            folio_number="CHARGE",
            nav_date="2026-03-15",
            amount_difference_class="charges",
            fees="5",
        ),
        format="json",
    )
    assert rejected.status_code == 400
    assert "Preview the amount again" in str(rejected.json())
    from transactions.models import Transaction

    stored = Transaction.objects.get(id=charge_id)
    assert stored.fees == Decimal("5.0000")
    assert stored.mutual_fund_detail.amount_difference_class == "charges"
    assert stored.mutual_fund_detail.nav == Decimal("42.500000")
    assert HistoricalPrice.objects.get(
        asset_symbol="120503", date=date(2026, 3, 15)
    ).close_price == Decimal("42.550000")
