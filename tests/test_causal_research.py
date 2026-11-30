import numpy as np
import pandas as pd
import pytest

from trader_engine.core.config import AppConfig
from trader_engine.core.models import AssetClass, UniverseMember
from trader_engine.research.context import ResearchContext
from trader_engine.workflows.research import ResearchWorkflow


MEMBER = UniverseMember("TEST", AssetClass.EQUITY)


def bars(n):
    close = np.arange(100.0, 100.0 + n)
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1,
         "close": close, "volume": 100_000.0},
        index=pd.date_range("2023-01-01", periods=n),
    )


def configuration(output, states, warmup=8):
    return AppConfig.model_validate({
        "storage": {"output_dir": str(output), "cache_dir": str(output / "cache")},
        "states": states, "signals": {"min_training_bars": warmup},
    })


def test_ordinary_research_labels_scores_and_artifacts_are_prefix_invariant(tmp_path, monkeypatch):
    snapshots = []
    for size in (14, 26):
        out = tmp_path / str(size)
        config = configuration(out, {"model_name": "feature_bins", "bin_features": ["close"], "bin_count": 2})
        workflow = ResearchWorkflow(config)
        monkeypatch.setattr(workflow.context, "load_raw_market_data", lambda: (
            {"TEST": MEMBER}, {"TEST": bars(size)}, {"skipped_symbols": 0}
        ))
        results = workflow.run()
        frame = pd.read_parquet(out / "symbols/TEST.parquet")
        edges = pd.read_csv(out / "state_diagnostics/TEST_bin_edges.csv")
        assert edges.iloc[0]["edges"] == "-inf, 103.5, inf"
        assert frame["state_calibration"].tolist() == [True] * 8 + [False] * (size - 8)
        assert frame["expected_return_est"].iloc[:8].isna().all()
        assert frame["signal"].iloc[:8].eq("flat").all()
        assert frame["signal_confidence"].iloc[8:].notna().all()
        assert results["opportunities"].iloc[0]["current_state"] == frame.iloc[-1]["state"]
        assert (out / "backtest/terminal_holdings.csv").exists()
        snapshots.append(frame)
    pd.testing.assert_frame_equal(snapshots[0], snapshots[1].loc[snapshots[0].index])


@pytest.mark.parametrize("states", [
    {"model_name": "kmeans", "cluster_features": ["close"], "cluster_count": 2, "cluster_min_size": 1},
    {"model_name": "hybrid_regime_kmeans", "cluster_features": ["close"], "hybrid_min_regime_samples": 2,
     "hybrid_cluster_count": 2, "cluster_min_size": 1},
    {"model_name": "rich_composite_rule", "rich_merge_sparse_states": True, "rich_min_state_observations": 2,
     "contextualize_states": True, "append_previous_state": True},
])
def test_other_fitted_models_keep_past_state_labels(tmp_path, states):
    context = ResearchContext(configuration(tmp_path, states))
    frames = [context.prepare_dataset({"TEST": MEMBER}, {"TEST": bars(n)}, calibrate_for_historical_signals=True)
              .classified_by_symbol["TEST"] for n in (14, 26)]
    pd.testing.assert_frame_equal(frames[0], frames[1].loc[frames[0].index])


def test_calibration_waits_for_a_real_feature_observation(tmp_path):
    context = ResearchContext(configuration(
        tmp_path, {"model_name": "feature_bins", "bin_features": ["ma_20"]}, warmup=0))
    for n in (18, 20):
        data = context.prepare_dataset({"TEST": MEMBER}, {"TEST": bars(n)}, calibrate_for_historical_signals=True)
        assert data.skipped_symbols == 1
    data = context.prepare_dataset({"TEST": MEMBER}, {"TEST": bars(24)}, calibrate_for_historical_signals=True)
    bundle = context.bundle_for(AssetClass.EQUITY)
    signals = bundle.signal_engine.generate_historical_signals(
        MEMBER, data.classified_by_symbol["TEST"], bundle.markov_analyzer)
    assert signals["state_calibration"].tolist() == [True] * 20 + [False] * 4
    assert signals["signal_confidence"].iloc[:20].isna().all()
    assert signals["signal_confidence"].iloc[20:].notna().all()


def test_fixed_rule_history_keeps_original_labels(tmp_path):
    context = ResearchContext(configuration(tmp_path, {"model_name": "composite_rule"}))
    inputs = {"TEST": MEMBER}, {"TEST": bars(24)}
    ordinary = context.prepare_dataset(*inputs, calibrate_for_historical_signals=True)
    original = context.prepare_dataset(*inputs)
    pd.testing.assert_frame_equal(
        ordinary.classified_by_symbol["TEST"], original.classified_by_symbol["TEST"])


@pytest.mark.parametrize(("states", "message"), [
    ({"model_name": "feature_bins", "bin_features": ["typo"]}, "No enabled bin_features"),
    ({"model_name": "feature_bins", "bin_features": ["close"],
      "bin_disabled_features": ["close"]}, "No enabled bin_features"),
    ({"model_name": "kmeans", "cluster_features": ["typo"]}, "No configured cluster_features"),
    ({"model_name": "hybrid_regime_kmeans", "cluster_features": ["typo"]}, "No configured cluster_features"),
])
def test_invalid_features_raise_instead_of_extending_calibration(tmp_path, states, message):
    context = ResearchContext(configuration(tmp_path, states))
    with pytest.raises(ValueError, match=message):
        context.prepare_dataset({"TEST": MEMBER}, {"TEST": bars(14)}, calibrate_for_historical_signals=True)
