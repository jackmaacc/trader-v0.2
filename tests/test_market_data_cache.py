from dataclasses import replace

import pandas as pd
import pytest

from trader_engine.core.models import AssetClass, DataRequest, UniverseMember
from trader_engine.data.cache import MarketDataCache
from trader_engine.data.providers import MarketDataService


class RecordingProvider:
    def __init__(self):
        self.calls = 0
        self.frame = pd.DataFrame({"close": [100.0]}, index=pd.to_datetime(["2026-09-22"]))

    def fetch_bars(self, request):
        self.calls += 1
        return self.frame.copy()


REQUEST = DataRequest(UniverseMember("SPY", AssetClass.EQUITY), "2026-09-01", None, "1d", "fake")


def test_open_history_refreshes_across_runs_and_ignores_legacy_latest_file(tmp_path):
    provider = RecordingProvider()
    cache = MarketDataCache(tmp_path)
    cache.store(REQUEST, provider.frame)
    first = MarketDataService(provider, cache).load_history(REQUEST)
    provider.frame.loc[pd.Timestamp("2026-09-23"), "close"] = 101.0
    second = MarketDataService(provider, cache).load_history(REQUEST)

    assert provider.calls == 2
    assert first.index.max() == pd.Timestamp("2026-09-22")
    assert second.index.max() == pd.Timestamp("2026-09-23")


@pytest.mark.parametrize(("use_cache", "expected_calls"), [(True, 1), (False, 2)])
def test_bounded_history_respects_cache_setting(tmp_path, use_cache, expected_calls):
    provider = RecordingProvider()
    cache = MarketDataCache(tmp_path)
    bounded = replace(REQUEST, end="2026-09-23")
    first = MarketDataService(provider, cache, use_cache).load_history(bounded)
    second = MarketDataService(provider, cache, use_cache).load_history(bounded)

    pd.testing.assert_frame_equal(first, second)
    assert provider.calls == expected_calls
