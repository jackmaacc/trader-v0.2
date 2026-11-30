from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import yfinance as yf

from trader_engine.core.models import DataRequest, UniverseMember
from trader_engine.data.base import HistoricalDataProvider, LiveDataProvider, normalize_ohlcv
from trader_engine.data.cache import MarketDataCache

LOGGER = logging.getLogger(__name__)


class YFinanceHistoricalProvider(HistoricalDataProvider):
    name = "yfinance"

    def fetch_bars(self, request: DataRequest) -> pd.DataFrame:
        frame = yf.download(
            tickers=request.member.market_symbol,
            start=request.start,
            end=request.end,
            interval=request.interval,
            auto_adjust=request.adjust_prices,
            progress=False,
            threads=False,
        )
        if frame.empty:
            raise ValueError(f"No market data returned for {request.member.symbol}")
        return normalize_ohlcv(frame)


class DailyCSVProvider(HistoricalDataProvider):
    """Read a local OHLCV snapshot with one ISO date per daily bar."""

    name = "daily_csv"

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def fetch_bars(self, request: DataRequest) -> pd.DataFrame:
        symbol = request.member.market_symbol
        if Path(symbol).name != symbol or "\\" in symbol:
            raise ValueError(f"Map {symbol!r} to a filename-safe provider symbol")
        path = self.directory / f"{symbol}.csv"
        frame = pd.read_csv(path, dtype={"date": str})
        if "date" not in frame:
            raise ValueError(f"{path} requires a date column")
        frame.index = pd.to_datetime(frame.pop("date"), format="%Y-%m-%d")
        bars = normalize_ohlcv(frame)
        bars = bars.loc[bars.index >= pd.Timestamp(request.start)]
        if request.end:
            bars = bars.loc[bars.index < pd.Timestamp(request.end)]
        return bars


class YFinanceLiveDataProvider(LiveDataProvider):
    name = "yfinance"

    def fetch_latest_bar(self, member: UniverseMember, interval: str) -> pd.Series:
        history = yf.Ticker(member.market_symbol).history(period="5d", interval=interval, auto_adjust=True)
        if history.empty:
            raise ValueError(f"No live market data returned for {member.symbol}")
        normalized = normalize_ohlcv(history)
        return normalized.iloc[-1]


class MockLiveDataProvider(LiveDataProvider):
    name = "mock"

    def fetch_latest_bar(self, member: UniverseMember, interval: str) -> pd.Series:
        raise NotImplementedError("Mock live provider is a placeholder for future feed adapters.")


class MarketDataService:
    def __init__(
        self,
        provider: HistoricalDataProvider,
        cache: MarketDataCache | None = None,
        use_cache: bool = True,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.use_cache = use_cache

    def load_history(self, request: DataRequest) -> pd.DataFrame:
        # An open-ended range can acquire or revise bars every time it is requested.
        if not self.use_cache or self.cache is None or not request.end:
            return self.provider.fetch_bars(request)

        cached = self.cache.load(request)
        if cached is not None:
            LOGGER.debug("Cache hit for %s", request.member.symbol)
            return cached

        frame = self.provider.fetch_bars(request)
        self.cache.store(request, frame)
        return frame


def build_historical_provider(name: str, csv_dir: Path | None = None) -> HistoricalDataProvider:
    if name == "yfinance":
        return YFinanceHistoricalProvider()
    if name == "daily_csv":
        if csv_dir is None:
            raise ValueError("daily_csv requires a CSV directory")
        return DailyCSVProvider(csv_dir)
    raise ValueError(f"Unsupported historical provider: {name}")


def build_live_provider(name: str) -> LiveDataProvider:
    if name == "yfinance":
        return YFinanceLiveDataProvider()
    if name == "mock":
        return MockLiveDataProvider()
    raise ValueError(f"Unsupported live provider: {name}")


def build_data_service(
    cache_dir: Path, provider_name: str, use_cache: bool, csv_dir: Path | None = None
) -> MarketDataService:
    return MarketDataService(
        provider=build_historical_provider(provider_name, csv_dir),
        cache=None if provider_name == "daily_csv" else MarketDataCache(cache_dir),
        use_cache=use_cache,
    )
