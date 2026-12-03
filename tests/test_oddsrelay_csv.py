from io import StringIO

import pytest

from app.providers.oddsrelay_csv import import_oddsrelay_csv


HEADER = (
    "last_update,event_id,sport_key,commence_time,event,market,outcome,"
    "venue,side,price,available\n"
)


def test_import_groups_event_market_and_outcomes_without_inventing_ids():
    csv_text = HEADER + (
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Home,footballcom_ng,back,2.1,\n"
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Draw,footballcom_ng,back,3.2,\n"
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Away,footballcom_ng,back,3.4,\n"
    )
    result = import_oddsrelay_csv(StringIO(csv_text))
    assert result["status"] == "review"
    assert result["row_count"] == 3
    assert result["event_count"] == 1
    assert result["market_observation_count"] == 1
    assert result["selection_count"] == 3
    market = result["events"][0]["markets"][0]
    assert market["source_book_id"] == "footballcom_ng"
    assert market["source_market_id"] == "h2h"
    assert [item["name"] for item in market["selections"]] == ["Home", "Draw", "Away"]
    assert all(item["source_selection_id"] is None for item in market["selections"])
    assert all(item["available"] is None for item in market["selections"])
    assert {item["code"] for item in result["findings"]} == {"availability_missing"}


def test_import_preserves_explicit_availability():
    csv_text = HEADER + (
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Home,footballcom_ng,back,2.1,true\n"
    )
    result = import_oddsrelay_csv(StringIO(csv_text))
    assert result["status"] == "pass"
    assert result["events"][0]["markets"][0]["selections"][0]["available"] is True


@pytest.mark.parametrize("price", ["1.0", "0.9", "nan", "inf", "not-a-price"])
def test_import_rejects_invalid_decimal_prices(price):
    csv_text = HEADER + (
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        f"Home v Away,h2h,Home,footballcom_ng,back,{price},true\n"
    )
    with pytest.raises(ValueError, match="price"):
        import_oddsrelay_csv(StringIO(csv_text))


def test_import_rejects_naive_timestamps():
    csv_text = HEADER + (
        "2026-12-03T16:39:16,e1,soccer_test,2026-12-03T19:30:00,"
        "Home v Away,h2h,Home,footballcom_ng,back,2.1,true\n"
    )
    with pytest.raises(ValueError, match="timezone"):
        import_oddsrelay_csv(StringIO(csv_text))


def test_import_rejects_conflicting_event_metadata():
    csv_text = HEADER + (
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Home,footballcom_ng,back,2.1,true\n"
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T20:30:00Z,"
        "Home v Away,h2h,Draw,footballcom_ng,back,3.2,true\n"
    )
    with pytest.raises(ValueError, match="conflicting event metadata"):
        import_oddsrelay_csv(StringIO(csv_text))


def test_import_rejects_duplicate_price_observations():
    row = (
        "2026-12-03T16:39:16Z,e1,soccer_test,2026-12-03T19:30:00Z,"
        "Home v Away,h2h,Home,footballcom_ng,back,2.1,true\n"
    )
    with pytest.raises(ValueError, match="duplicate price observation"):
        import_oddsrelay_csv(StringIO(HEADER + row + row))


def test_import_rejects_missing_required_columns():
    with pytest.raises(ValueError, match="missing required columns"):
        import_oddsrelay_csv(StringIO("event_id,event\ne1,Home v Away\n"))
