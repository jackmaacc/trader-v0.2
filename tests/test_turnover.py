import pandas as pd
import pytest

from trader_engine.analytics.metrics import compute_performance_metrics


def test_turnover_counts_open_entries_and_closed_round_trips_once():
    equity = pd.DataFrame(
        {"equity": [10_000.0, 10_100.0]}, index=pd.date_range("2024-01-01", periods=2)
    )
    trades = pd.DataFrame([{
        "entry_notional": 200.0, "exit_notional": 220.0,
        "pnl": 20.0, "return_pct": 0.1, "hold_bars": 1,
    }])
    orders = pd.DataFrame([
        ("filled", 100.0, 2),     # Entry and exit for the closed position
        ("filled", 110.0, 2),
        ("filled", 200.0, 3),     # Position still open
        ("risk_adjusted", 200.0, 3),
        ("rejected", 200.0, 3),
    ], columns=["status", "price", "quantity"])
    closed = compute_performance_metrics(equity, trades, 252)
    assert closed["turnover"] == pytest.approx(420.0 / 10_050.0)
    assert compute_performance_metrics(equity, trades, 252, orders=orders.iloc[:2]) == closed
    marked = compute_performance_metrics(equity, trades, 252, orders=orders)
    assert marked["turnover"] == pytest.approx(1_020.0 / 10_050.0)
    assert marked["trade_count"] == 1
