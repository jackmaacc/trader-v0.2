from dataclasses import replace

import pandas as pd
import pytest

from trader_engine.core.models import AssetClass, DataRequest, UniverseMember
from trader_engine.data.providers import build_data_service


def test_local_replay_obeys_bounds_and_rereads_changed_bars(tmp_path):
    path = tmp_path / "BTC-USD.csv"
    header = "date,open,high,low,close,volume\n"
    rows = "2024-01-01,1,2,1,2,4\n2024-01-02,2,4,2,3,5\n2024-01-03,3,5,3,4,6\n"
    path.write_text(header + rows)
    member = UniverseMember("BTC/USD", AssetClass.CRYPTO, provider_symbol="BTC-USD")
    request = DataRequest(member, "2024-01-02", "2024-01-03", "1d", "daily_csv", adjust_prices=False)
    service = build_data_service(tmp_path / "cache", "daily_csv", use_cache=True, csv_dir=tmp_path)
    initial = service.load_history(request)
    assert initial.index.tolist() == [pd.Timestamp("2024-01-02")]
    assert initial.close.tolist() == [3]
    path.write_text(header + rows.replace("2,4,2,3,5", "2,4,2,4,5"))
    assert service.load_history(request).close.tolist() == [4]
    with pytest.raises(ValueError, match="filename-safe"):
        service.load_history(replace(request, member=UniverseMember("../other", AssetClass.CRYPTO)))


def test_missing_configured_csv_aborts_replay(tmp_path):
    from trader_engine.core.config import AppConfig
    from trader_engine.research.context import ResearchContext

    config = AppConfig.model_validate({
        "universe": {"equities": ["MISSING"]},
        "data": {"historical_provider": "daily_csv", "csv_dir": tmp_path, "adjust_prices": False},
    })
    with pytest.raises(ValueError, match="Could not replay MISSING"):
        ResearchContext(config).load_raw_market_data()
