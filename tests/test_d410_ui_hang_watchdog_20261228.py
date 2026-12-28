"""قبول تهنيجة الواجهة: كشف تعليق خيط الواجهة وتسجيل stack بدليل."""
from utils.ui_watchdog import UiHangWatchdog


def test_watchdog_records_stack_when_heartbeat_stalls():
    dumps = []
    watchdog = UiHangWatchdog(
        stall_seconds=5.0,
        dump=lambda reason: dumps.append(reason),
    )
    watchdog.beat(now=100.0)
    assert watchdog.check(now=104.0) is False
    assert dumps == []
    assert watchdog.check(now=106.0) is True
    assert len(dumps) == 1
    assert "6.0" in dumps[0]


def test_watchdog_does_not_repeat_same_stall():
    dumps = []
    watchdog = UiHangWatchdog(
        stall_seconds=5.0,
        dump=lambda reason: dumps.append(reason),
    )
    watchdog.beat(now=100.0)
    assert watchdog.check(now=106.0) is True
    assert watchdog.check(now=120.0) is False
    assert len(dumps) == 1
    watchdog.beat(now=121.0)
    assert watchdog.check(now=127.0) is True
    assert len(dumps) == 2
