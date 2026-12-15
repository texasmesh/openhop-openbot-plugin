"""Channel utilization from the frames the radio hears, and the budget factor."""

import pytest

from openhop_openbot.mesh.congestion import MIN_SPAN_S, WINDOW_S, ChannelLoad, curve


def test_nothing_heard_is_an_idle_channel():
    load = ChannelLoad(0.0)
    assert load.utilization(1000.0) == 0.0
    assert load.factor(0.25, 1000.0) == 1.0


def test_utilization_is_the_share_of_the_window_on_air():
    load = ChannelLoad(0.0)
    for i in range(60):
        load.heard(1.0, 1000.0 + i)
    assert load.utilization(1100.0) == pytest.approx(60 / WINDOW_S)


def test_old_frames_leave_the_window():
    load = ChannelLoad(0.0)
    load.heard(30.0, 1000.0)
    load.heard(6.0, 1500.0)
    assert load.utilization(1000.0 + WINDOW_S + 1) == pytest.approx(6 / WINDOW_S)


def test_a_short_uptime_divides_by_the_time_running():
    load = ChannelLoad(100.0)
    load.heard(30.0, 200.0)
    assert load.utilization(200.0) == pytest.approx(30 / 100)      # running 100 s
    load2 = ChannelLoad(100.0)
    load2.heard(6.0, 110.0)
    assert load2.utilization(110.0) == pytest.approx(6 / MIN_SPAN_S)


def test_utilization_is_at_most_one():
    load = ChannelLoad(0.0)
    load.heard(5000.0, 1000.0)
    assert load.utilization(1000.0) == 1.0


@pytest.mark.parametrize("util, want", [(0.05, 1.0), (0.10, 1.0), (0.20, 0.625),
                                        (0.30, 0.25), (0.50, 0.25)])
def test_curve(util, want):
    assert curve(util, 0.25) == pytest.approx(want)


def test_floor_zero_goes_silent_on_a_congested_mesh():
    assert curve(0.30, 0.0) == 0.0
    assert curve(0.20, 0.0) == pytest.approx(0.5)


def test_negative_airtime_is_ignored():
    load = ChannelLoad(0.0)
    load.heard(-3.0, 1000.0)
    assert load.utilization(1000.0) == 0.0
