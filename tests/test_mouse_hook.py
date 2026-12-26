from __future__ import annotations

import ctypes

from selectgo.win import mouse_hook as mh


class Harness:
    def __init__(self) -> None:
        self.drags: list[tuple] = []
        self.downs: list[tuple[int, int]] = []
        self.listener = mh.MouseHookListener()
        self.listener.drag_finished.connect(lambda *a: self.drags.append(a))
        self.listener.pointer_down.connect(lambda x, y: self.downs.append((x, y)))

    def call(self, message: int, x: int, y: int, *, n_code: int = mh.HC_ACTION) -> None:
        info = mh.MSLLHOOKSTRUCT()
        info.pt.x = x
        info.pt.y = y
        self.listener._hook_proc(n_code, message, ctypes.addressof(info))


def fake_clock(monkeypatch, values):
    it = iter(values)
    monkeypatch.setattr(mh.time, "monotonic", lambda: next(it))


def test_drag_emits_after_threshold_and_min_duration(monkeypatch) -> None:
    fake_clock(monkeypatch, [10.0, 10.06])  # 按下时刻、抬起时刻
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 100, 200)
    h.call(mh.WM_MOUSEMOVE, 103, 203)  # 移动 3px，低于阈值
    assert h.drags == []
    h.call(mh.WM_MOUSEMOVE, 120, 205)  # 超过阈值
    h.call(mh.WM_LBUTTONUP, 125, 206)
    assert h.drags == [(100, 200, 125, 206, 60)]
    assert h.downs == [(100, 200)]


def test_plain_click_does_not_trigger(monkeypatch) -> None:
    fake_clock(monkeypatch, [10.0])
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 50, 60)
    h.call(mh.WM_MOUSEMOVE, 52, 61)  # 仅抖动 2px
    h.call(mh.WM_LBUTTONUP, 52, 61)
    assert h.drags == []
    assert h.downs == [(50, 60)]


def test_too_fast_drag_is_ignored(monkeypatch) -> None:
    fake_clock(monkeypatch, [10.0, 10.03])
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 10, 10)
    h.call(mh.WM_MOUSEMOVE, 40, 10)
    h.call(mh.WM_LBUTTONUP, 40, 10)
    assert h.drags == []


def test_drag_only_emitted_once_per_press(monkeypatch) -> None:
    fake_clock(monkeypatch, [10.0, 10.2, 10.4, 10.6])
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 1, 1)
    h.call(mh.WM_MOUSEMOVE, 20, 1)
    h.call(mh.WM_LBUTTONUP, 20, 1)
    h.call(mh.WM_LBUTTONUP, 30, 30)  # 多余的抬起不应再触发
    assert len(h.drags) == 1
    # 第二次正常点击/拖动
    h.call(mh.WM_LBUTTONDOWN, 5, 5)
    h.call(mh.WM_MOUSEMOVE, 15, 8)
    h.call(mh.WM_LBUTTONUP, 16, 9)
    assert len(h.drags) == 2
    assert h.drags[-1][0:4] == (5, 5, 16, 9)


def test_buttons_emit_pointer_down_but_wheel_does_not() -> None:
    h = Harness()
    h.call(mh.WM_RBUTTONDOWN, 11, 22)
    h.call(mh.WM_MBUTTONDOWN, 12, 23)
    h.call(mh.WM_XBUTTONDOWN, 55, 66)
    # 滚轮（纵向/横向）不是点击，不能触发“点击外部收起浮窗”
    h.call(mh.WM_MOUSEWHEEL, 33, 44)
    h.call(mh.WM_MOUSEHWHEEL, 35, 46)
    assert h.downs == [(11, 22), (12, 23), (55, 66)]
    assert h.drags == []


def test_wheel_during_press_does_not_dismiss_or_drag(monkeypatch) -> None:
    fake_clock(monkeypatch, [10.0, 10.08])
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 10, 20)
    h.call(mh.WM_MOUSEWHEEL, 30, 30)
    h.call(mh.WM_MOUSEHWHEEL, 30, 30)
    h.call(mh.WM_MOUSEMOVE, 11, 21)
    h.call(mh.WM_LBUTTONUP, 11, 21)
    assert h.downs == [(10, 20)]
    assert h.drags == []


def test_non_action_code_is_passed_through() -> None:
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 1, 2, n_code=-1)
    h.call(mh.WM_RBUTTONDOWN, 3, 4, n_code=-1)
    assert h.downs == []
    assert h.drags == []


def test_threshold_is_five_pixels_in_any_direction(monkeypatch) -> None:
    fake_clock(monkeypatch, [1.0, 1.1, 2.0, 2.1])
    h = Harness()
    h.call(mh.WM_LBUTTONDOWN, 100, 100)
    h.call(mh.WM_MOUSEMOVE, 100, 95)  # 垂直 5px 达标
    h.call(mh.WM_LBUTTONUP, 100, 95)
    assert len(h.drags) == 1
    h.call(mh.WM_LBUTTONDOWN, 100, 100)
    h.call(mh.WM_MOUSEMOVE, 104, 100)  # 水平 4px 不达标
    h.call(mh.WM_LBUTTONUP, 104, 100)
    assert len(h.drags) == 1
