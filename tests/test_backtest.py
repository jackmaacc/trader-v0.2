from __future__ import annotations

import pandas as pd
import pytest

from trader_engine.backtest.engine import BacktestEngine
from trader_engine.core.config import BacktestConfig, FeatureConfig, RiskConfig
from trader_engine.core.models import AssetClass, UniverseMember
from trader_engine.risk.engine import RiskManager


def test_backtest_engine_executes_next_bar_and_closes_on_signal_flip() -> None:
    index = pd.date_range("2024-01-01", periods=6, freq="D")
    frame = pd.DataFrame(
        {
            "open": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0],
            "high": [101.0, 102.0, 103.0, 104.0, 105.0, 106.0],
            "low": [99.0, 100.0, 101.0, 102.0, 103.0, 104.0],
            "close": [100.5, 101.5, 102.5, 103.5, 104.5, 105.5],
            "state": ["up"] * 6,
            "signal": ["flat", "long", "long", "flat", "flat", "flat"],
            "signal_score": [0.0, 1.0, 1.0, 0.0, 0.0, 0.0],
            "expected_value": [0.0, 0.02, 0.02, 0.0, 0.0, 0.0],
            "atr_14": [1.0] * 6,
        },
        index=index,
    )

    risk_manager = RiskManager(
        RiskConfig(
            initial_capital=10_000.0,
            max_position_pct=0.5,
            max_gross_exposure=1.0,
            max_concurrent_positions=1,
            stop_atr_multiple=10.0,
            max_daily_loss_pct=0.5,
        )
    )
    engine = BacktestEngine(
        config=BacktestConfig(
            hold_bars=10,
            exit_on_state_change=False,
            exit_on_signal_flip=True,
            commission_bps=0.0,
            slippage_bps_equity=0.0,
            slippage_bps_crypto=0.0,
            annualization_factor=252,
        ),
        risk_manager=risk_manager,
        feature_config=FeatureConfig(),
    )

    result = engine.run(
        frames_by_symbol={"TEST": frame},
        members_by_symbol={"TEST": UniverseMember(symbol="TEST", asset_class=AssetClass.EQUITY)},
        initial_capital=10_000.0,
    )

    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert pd.Timestamp(trade["entry_timestamp"]) == index[2]
    assert pd.Timestamp(trade["exit_timestamp"]) == index[4]
    assert trade["pnl"] > 0
    assert trade["mfe_pct"] > 0
    assert trade["mae_pct"] <= 0
    assert trade["holding_period_bucket"] in {"1", "2-3", "4-5", "6-10", "11+"}
    assert result.metrics["trade_count"] == 1


@pytest.mark.parametrize(("direction", "sign"), [("long", 1), ("short", -1)])
@pytest.mark.parametrize("max_positions", [1, 2])
def test_mixed_calendar_terminal_respects_real_bars_and_capacity(direction, sign, max_positions):
    days = pd.date_range("2025-05-29", periods=4, freq="D")  # Thursday to Sunday
    equity = pd.DataFrame(
        {"open": 100.0, "high": 105.0, "low": 99.0, "close": 105.0,
         "signal": direction, "state": "s"}, index=days[:2],
    )
    crypto = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
         "signal": ["flat", "long", "long", "long"], "state": "s"}, index=days,
    )
    engine = BacktestEngine(
        BacktestConfig(hold_bars=10, exit_on_state_change=False, exit_on_signal_flip=False,
                       use_atr_stop=False, commission_bps=10,
                       slippage_bps_equity=0, slippage_bps_crypto=0),
        RiskManager(RiskConfig(max_position_pct=0.25, max_concurrent_positions=max_positions)),
        FeatureConfig(),
    )
    result = engine.run(
        {"SPY": equity, "BTC": crypto},
        {"SPY": UniverseMember("SPY", AssetClass.EQUITY),
         "BTC": UniverseMember("BTC", AssetClass.CRYPTO)}, 10_000.0,
    )
    # A Friday fill remains invested through the weekend, with only its entry commission.
    spy_orders = result.orders[result.orders.symbol == "SPY"]
    assert list(zip(spy_orders.kind, spy_orders.timestamp)) == [("entry", days[1])]
    quantity = spy_orders.iloc[0].quantity
    assert len(result.terminal_holdings) == 1
    mark = result.terminal_holdings.iloc[0]
    assert (mark.symbol, mark.direction, mark.quantity, mark.mark_timestamp, mark.mark_price) == (
        "SPY", direction, quantity, days[1], 105.0,
    )
    assert mark.signed_market_value == pytest.approx(sign * quantity * 105)
    if max_positions == 1:
        assert result.trades.empty
        assert set(result.orders.loc[result.orders.symbol == "BTC", "status"]) == {"rejected"}
        realized_pnl = 0
    else:
        assert list(result.trades.symbol) == ["BTC"]
        trade = result.trades.iloc[0]
        assert trade.exit_timestamp == days[-1] and trade.exit_reason == "end_of_test"
        realized_pnl = trade.pnl

    end = result.equity_curve.iloc[-1]
    assert end.open_positions == 1
    assert end.cash == pytest.approx(10_000 - sign * quantity * 100 - quantity * 100 * 0.001 + realized_pnl)
    assert end.equity == pytest.approx(end.cash + mark.signed_market_value)
    assert end.gross_exposure == pytest.approx(abs(mark.signed_market_value) / end.equity)
    assert result.metrics["trade_count"] == len(result.trades)
