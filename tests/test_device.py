"""G502 device logic against a fake mouse (no hardware)."""

from contextlib import nullcontext

import pytest

from g502hub import device
from g502hub.device import G502, MODE_HOST, MODE_ONBOARD
from g502hub.hidpp import HidppError
from g502hub.onboard import Directory, DirEntry


class FakeG502(G502):
    """Answers like the G502 HERO: disabled slots can't be selected."""

    model = "G502 HERO"

    def __init__(self, enabled):
        self.directory = Directory([DirEntry(n, on) for n, on in enumerate(enabled, 1)])
        self.current, self.dpi_index, self.calls = 2, 1, []

    def exclusive(self, timeout=10.0):
        return nullcontext()

    def read_directory(self):
        return self.directory

    def get_current_profile(self):
        return self.current

    def get_current_dpi_index(self):
        return self.dpi_index

    def set_current_profile(self, sector):
        if not self.directory.entries[sector - 1].enabled:
            raise HidppError(0x02, 12, 3)
        self.calls.append(("profile", sector))
        self.current = sector

    def set_mode(self, mode):
        self.calls.append(("mode", mode))

    def set_current_dpi_index(self, index):
        self.calls.append(("dpi", index))

    def read_profile(self, sector):
        return type("P", (), {"dpi_levels": lambda self: [(0, 800), (1, 1600)]})()


def test_reload_hops_through_an_enabled_slot():
    dev = FakeG502([False, True, False, True, True])
    dev.reload_current_profile()
    assert dev.calls == [("profile", 4), ("profile", 2), ("dpi", 1)]


@pytest.mark.parametrize("enabled", [[False, True, False, False, False], [True]])
def test_reload_with_no_other_enabled_slot_leaves_host_mode(enabled):
    dev = FakeG502(enabled)
    dev.current = 1 if len(enabled) == 1 else 2
    dev.reload_current_profile(dpi_index=0)
    assert dev.calls == [("mode", MODE_HOST), ("mode", MODE_ONBOARD), ("dpi", 0)]


def test_lightspeed_with_no_other_enabled_slot_does_nothing():
    """The LIGHTSPEED applies writes to the active profile by itself."""
    dev = FakeG502([False, True, False, False, False])
    dev.model = "G502 LIGHTSPEED"
    dev.reload_current_profile(dpi_index=0)
    assert dev.calls == []


# ------------------------------------------------------------ the mat behind the receiver (Windows)

class FakeSlot:
    """A receiver slot: empty (times out), a mouse, or the POWERPLAY mat."""
    devices = {}
    opened = []

    def __init__(self, path, index=0xFF, any_index=False):
        self.path, self.index, self.any_index = path, index, any_index
        self.kind = self.devices.get(index)
        self.closed = False
        self._features = {}
        FakeSlot.opened.append(index)

    def close(self):
        self.closed = True

    def request(self, feature_index, function, params=b"", timeout=1.0, retries=2):
        if self.kind is None:
            raise TimeoutError("empty slot")
        if feature_index == 0 and function == 1:
            return bytes([4, 2]) + bytes(14)
        if feature_index == 9:  # the name feature
            name = {"mat": b"POWERPLAY Wireless Charging System", "candy": b"Candy companion chip"}.get(
                self.kind, b"G502 LIGHTSPEED Wireless Gaming Mouse")
            return bytes([len(name)]) + bytes(15) if function == 0 else name[params[0]:params[0] + 16].ljust(16, b"\0")
        raise AssertionError((feature_index, function))

    def feature_index(self, feature_id):
        return 9 if feature_id == device.DEVICE_NAME else None


def test_mat_found_in_a_receiver_slot(monkeypatch):
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    FakeSlot.devices, FakeSlot.opened = {1: "mouse", 3: "mat"}, []
    mat = device.PowerPlay.on_receiver("rx", skip=(1,))
    assert mat is not None and mat.hidpp.index == 3
    assert 1 not in FakeSlot.opened  # the mouse's own slot isn't asked


def test_no_mat_on_the_receiver(monkeypatch):
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    FakeSlot.devices, FakeSlot.opened = {1: "mouse", 2: "mouse"}, []
    assert device.PowerPlay.on_receiver("rx", skip=(1,)) is None
    assert sorted(FakeSlot.opened) == [2, 3, 4, 5, 6, 7]


def test_mouse_through_the_receiver_finds_the_mat(monkeypatch):
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    monkeypatch.setattr(device, "find_hidraw", lambda vid, pid: None)  # no logitech-dj child node
    FakeSlot.devices = {1: "mouse", 7: "mat"}
    dev = device.G502("rx", wireless=True, index=device.WIRELESS_INDEX)
    assert dev.powerplay().hidpp.index == 7


def test_missing_mat_isnt_asked_for_again_right_away(monkeypatch):
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    monkeypatch.setattr(device, "find_hidraw", lambda vid, pid: None)
    FakeSlot.devices = {1: "mouse"}
    dev = device.G502("rx", wireless=True, index=device.WIRELESS_INDEX)
    FakeSlot.opened = []
    assert dev.powerplay() is None
    asked = len(FakeSlot.opened)
    assert dev.powerplay() is None and len(FakeSlot.opened) == asked


def test_corded_mouse_doesnt_probe_slots(monkeypatch):
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    monkeypatch.setattr(device, "find_hidraw", lambda vid, pid: None)
    FakeSlot.devices = {}
    dev = device.G502("usb")
    FakeSlot.opened = []
    assert dev.powerplay() is None and FakeSlot.opened == []


def test_mat_answers_as_its_lighting_chip(monkeypatch):
    """What a real POWERPLAY answered in slot 7 on Windows."""
    monkeypatch.setattr(device, "Hidpp", FakeSlot)
    FakeSlot.devices, FakeSlot.opened = {1: "mouse", 7: "candy"}, []
    mat = device.PowerPlay.on_receiver("rx", skip=(1,))
    assert mat is not None and mat.hidpp.index == 7
    assert FakeSlot.opened == [7]  # slot 7 is asked first
