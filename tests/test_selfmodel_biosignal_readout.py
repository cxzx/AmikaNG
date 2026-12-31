import math

import pytest

from amika_ng.selfmodel.biosignal_readout import (
    FEATURE_NAMES,
    BiosignalReadoutEncoder,
    RobustCalibrator,
    extract_biosignal_readout,
)


def _zero_window():
    return [[], [], [], []]


def _feature_readout(**overrides):
    base = {
        "log_spike_count": 0.0,
        "active_channel_ratio": 0.0,
        "temporal_concentration": 0.0,
        "cross_channel_entropy": 0.0,
    }
    base.update(overrides)
    return base


def test_all_zero_window_has_zero_readings_and_unverified_hardware_flag():
    readout = extract_biosignal_readout(_zero_window(), duration_s=1.0)
    assert readout["features"] == {name: 0.0 for name in FEATURE_NAMES}
    assert readout["raw_vector"] == [0.0, 0.0, 0.0, 0.0]
    assert readout["n_channels"] == 4
    assert readout["n_spikes"] == 0
    assert readout["ignored_out_of_window"] == 0

    encoder = BiosignalReadoutEncoder()
    encoded = encoder.encode_window(_zero_window(), calibrate=False)
    assert encoded["source_kind"] == "simulated"
    assert encoded["hardware_verified"] is False
    assert encoded["features_normalized"] is None
    assert encoded["calibrated"] is False


def test_basic_feature_math():
    channels = [[0.05, 0.15], [0.55], [], []]
    readout = extract_biosignal_readout(channels, duration_s=1.0, time_bins=10)
    f = readout["features"]
    assert readout["n_spikes"] == 3
    assert readout["selected_spike_count"] == 3
    assert f["log_spike_count"] == pytest.approx(math.log1p(3))
    assert f["active_channel_ratio"] == pytest.approx(0.5)
    assert f["temporal_concentration"] == pytest.approx(1.0 / 3.0)

    p0, p1 = 2.0 / 3.0, 1.0 / 3.0
    entropy = -(p0 * math.log(p0) + p1 * math.log(p1)) / math.log(4)
    assert f["cross_channel_entropy"] == pytest.approx(entropy)


def test_selected_channels_only_affect_log_spike_count():
    channels = [[0.05, 0.15], [0.55], [], []]
    readout = extract_biosignal_readout(
        channels, duration_s=1.0, time_bins=10, selected_channels=[2, 3]
    )
    assert readout["selected_spike_count"] == 0
    assert readout["features"]["log_spike_count"] == 0.0
    assert readout["features"]["active_channel_ratio"] == pytest.approx(0.5)
    assert readout["selected_channels"] == [2, 3]


def test_uniform_channel_distribution_gives_max_entropy():
    channels = [[0.05], [0.15], [0.25], [0.35]]
    readout = extract_biosignal_readout(channels, duration_s=1.0, time_bins=10)
    f = readout["features"]
    assert f["cross_channel_entropy"] == pytest.approx(1.0)
    assert f["temporal_concentration"] == pytest.approx(0.25)
    assert f["active_channel_ratio"] == pytest.approx(1.0)


def test_out_of_window_spikes_are_ignored_and_bad_inputs_rejected():
    readout = extract_biosignal_readout(
        [[-0.1, 0.2, 1.0], [0.0]], duration_s=1.0
    )
    assert readout["n_spikes"] == 2
    assert readout["ignored_out_of_window"] == 2

    with pytest.raises(ValueError):
        extract_biosignal_readout([[float("nan")]])
    with pytest.raises(ValueError):
        extract_biosignal_readout([])
    with pytest.raises(ValueError):
        extract_biosignal_readout([[]], duration_s=0.0)
    with pytest.raises(ValueError):
        extract_biosignal_readout([[]], time_bins=0)
    with pytest.raises(ValueError):
        extract_biosignal_readout([[]], selected_channels=[3])
    with pytest.raises(ValueError):
        extract_biosignal_readout([[]], selected_channels=[])


def test_robust_calibrator_uses_median_mad_and_clips_outlier():
    windows = [
        _feature_readout(log_spike_count=x, active_channel_ratio=x / 10.0)
        for x in (0.0, 2.0, 4.0, 6.0, 8.0)
    ]
    calibrator = RobustCalibrator.fit(windows, clip=4.0)
    assert calibrator.fitted is True
    # median=4, deviations median=(4,2,0,2,4)->2
    normalized = calibrator.normalize(
        _feature_readout(log_spike_count=100.0, active_channel_ratio=10.0)
    )
    assert normalized["log_spike_count"] == pytest.approx(4.0)
    assert normalized["active_channel_ratio"] == pytest.approx(4.0)
    assert calibrator.normalize(_feature_readout(log_spike_count=4.0))[
        "log_spike_count"
    ] == pytest.approx(0.0)
    assert calibrator.normalize(_feature_readout(log_spike_count=8.0))[
        "log_spike_count"
    ] == pytest.approx(2.0)


def test_calibrator_constant_feature_uses_fallback_scale_and_stays_bounded():
    windows = [_feature_readout(active_channel_ratio=0.25) for _ in range(4)]
    calibrator = RobustCalibrator.fit(windows, clip=3.0, fallback_scale=2.0)
    normalized = calibrator.normalize(
        _feature_readout(active_channel_ratio=0.75)
    )
    assert normalized["active_channel_ratio"] == pytest.approx(0.25)
    huge = calibrator.normalize(_feature_readout(active_channel_ratio=1e9))
    assert huge["active_channel_ratio"] == pytest.approx(3.0)


def test_unfitted_calibrator_rejects_normalize_and_encoder_requires_calibration():
    calibrator = RobustCalibrator()
    with pytest.raises(RuntimeError):
        calibrator.normalize(_feature_readout())

    encoder = BiosignalReadoutEncoder(duration_s=1.0, clip=2.0)
    with pytest.raises(RuntimeError):
        encoder.encode_window(_zero_window(), calibrate=True)
    ok = encoder.encode_window([[0.1]], calibrate=False)
    assert ok["raw_vector"][0] == pytest.approx(math.log1p(1))

    windows = [
        [[0.1]],
        [[0.2, 0.3]],
        [[0.05], [0.95]],
        [[0.4]],
    ]
    encoder.calibrate_from_windows(windows)
    encoded = encoder.encode_window([[0.1, 0.2]], calibrate=True)
    assert encoded["features_normalized"] is not None
    assert len(encoded["normalized_vector"]) == 4
    assert all(-2.0 <= v <= 2.0 for v in encoded["normalized_vector"])
    assert encoded["hardware_verified"] is False


def test_encoder_serialization_roundtrip(tmp_path):
    encoder = BiosignalReadoutEncoder(
        duration_s=2.0, time_bins=5, clip=3.0, source_kind="cl1_simulator"
    )
    encoder.calibrate_from_windows(
        [
            [[0.1], [0.2]],
            [[0.5, 1.0], []],
            [[], [1.5]],
            [[0.25], [0.75]],
        ]
    )
    data = encoder.to_dict()
    restored = BiosignalReadoutEncoder.from_dict(data)
    assert restored.duration_s == 2.0
    assert restored.time_bins == 5
    assert restored.source_kind == "cl1_simulator"
    assert restored.calibrated is True
    first = encoder.encode_window([[0.2], [0.8]], calibrate=True)
    second = restored.encode_window([[0.2], [0.8]], calibrate=True)
    assert first["features_raw"] == second["features_raw"]
    assert first["normalized_vector"] == second["normalized_vector"]
    assert second["hardware_verified"] is False


def test_calibrator_validation_and_bad_readouts():
    with pytest.raises(ValueError):
        RobustCalibrator.fit([])
    with pytest.raises(ValueError):
        RobustCalibrator.fit([{"log_spike_count": 1.0}])
    with pytest.raises(ValueError):
        RobustCalibrator.fit([_feature_readout()], clip=0.0)
    with pytest.raises(ValueError):
        RobustCalibrator.fit([_feature_readout()], fallback_scale=-1.0)
