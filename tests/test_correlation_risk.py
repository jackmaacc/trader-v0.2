import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError
from trader_engine.risk.engine import RiskManager
from trader_engine.core.config import RiskConfig,BacktestConfig,FeatureConfig
from trader_engine.backtest.engine import BacktestEngine
from trader_engine.core.models import AssetClass,UniverseMember


def histories():
    index=pd.bdate_range('2024-01-01',periods=12)
    a=pd.Series(100*np.cumprod(1+np.array([0,.01,-.02,.015,-.005,.03,-.01,.02,.005,-.015,.01,.02])),index=index)
    return {'A':a,'B':2*a},index


def test_guard_uses_signal_time_not_future_prices():
    h,index=histories();risk=RiskManager(RiskConfig(max_pairwise_correlation=.6,correlation_lookback_bars=5))
    positions={'A':{'direction':'long'}}
    reason=risk.correlation_rejection('B','long',positions,h,index[6]);assert reason
    h['B'].loc[index[7]:]=[400,20,500,10,1000]
    assert risk.correlation_rejection('B','long',positions,h,index[6])==reason


def test_guard_defaults_off_and_hedge_direction_is_respected():
    h,index=histories();positions={'A':{'direction':'long'}}
    assert RiskManager(RiskConfig()).correlation_rejection('B','long',positions,h,index[6]) is None
    risk=RiskManager(RiskConfig(max_pairwise_correlation=.6,correlation_lookback_bars=5))
    assert risk.correlation_rejection('B','short',positions,h,index[6]) is None
    assert risk.correlation_rejection('B','long',{},h,index[1]) is None


def test_insufficient_history_fails_closed():
    h,index=histories();risk=RiskManager(RiskConfig(max_pairwise_correlation=.6,correlation_lookback_bars=5))
    assert 'Insufficient' in risk.correlation_rejection('B','long',{'A':{'direction':'long'}},h,index[2])


def test_engine_rejects_same_batch_correlated_entry_but_keeps_exit():
    h,index=histories();frames={}
    for symbol,close in h.items():
        f=pd.DataFrame({'open':close,'high':close*1.01,'low':close*.99,'close':close,'volume':1000000,'signal':'flat','signal_score':2 if symbol=='A' else 1,'atr_14':1.},index=index)
        f.loc[index[6],'signal']='long';frames[symbol]=f.loc[index[6]:]
    engine=BacktestEngine(BacktestConfig(use_atr_stop=False,exit_on_state_change=False,exit_on_signal_flip=True),RiskManager(RiskConfig(max_pairwise_correlation=.6,correlation_lookback_bars=5)),FeatureConfig())
    result=engine.run(frames,{s:UniverseMember(s,AssetClass.EQUITY) for s in frames},100000,risk_history_by_symbol=h)
    assert set(result.trades.symbol)=={'A'}
    assert result.trades.iloc[0].exit_reason=='signal_flip'
    assert result.orders.notes.fillna('').str.contains('Exposure correlation').any()


@pytest.mark.parametrize('fields',[{'max_pairwise_correlation':1.1},{'max_pairwise_correlation':-.1},{'correlation_lookback_bars':1}])
def test_invalid_correlation_config_rejected(fields):
    with pytest.raises(ValidationError):RiskConfig(**fields)


@pytest.mark.parametrize('as_of', ['2024-02-02', '2024-02-03', '2024-02-04'])
@pytest.mark.parametrize('candidate,held', [('CRYPTO', 'STOCK'), ('STOCK', 'CRYPTO')])
def test_mixed_calendar_returns_use_shared_endpoints(as_of, candidate, held):
    equity_dates = pd.bdate_range(end='2024-02-02', periods=21)
    all_dates = pd.date_range(equity_dates[0], '2024-02-04')
    equity = pd.Series(100 + np.arange(21) + np.sin(np.arange(21)), index=equity_dates)
    # Wild weekend moves reverse before Monday's close. Both symbols have
    # exactly the same returns between each pair of common closes.
    crypto = pd.Series(5.0, index=all_dates)
    crypto.loc[equity_dates] = 2 * equity
    history = {'STOCK': equity, 'CRYPTO': crypto}
    risk = RiskManager(RiskConfig(max_pairwise_correlation=.99, correlation_lookback_bars=20))
    positions = {held: {'direction': 'long'}}
    assert 'exceeds' in risk.correlation_rejection(candidate, 'long', positions, history, as_of)
    assert risk.correlation_rejection(candidate, 'short', positions, history, as_of) is None
    assert 'Insufficient' in risk.correlation_rejection(candidate, 'long', positions, history, equity_dates[-2])


@pytest.mark.parametrize('invalid', [float('nan'), float('inf'), 0.0])
def test_common_window_does_not_skip_invalid_closes_or_include_older_returns(invalid):
    history, dates = histories()
    risk = RiskManager(RiskConfig(max_pairwise_correlation=.6, correlation_lookback_bars=5))
    positions = {'A': {'direction': 'long'}}
    history['B'].iloc[0] = float('nan')  # Outside the last six common closes.
    assert 'exceeds' in risk.correlation_rejection('B', 'long', positions, history, dates[-1])
    history['B'].iloc[-6] = invalid
    assert 'invalid history' in risk.correlation_rejection('B', 'long', positions, history, dates[-1])
