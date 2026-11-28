"""The G502's HID++ features: onboard profiles, DPI, report rate, LEDs, button spy, battery.

Function numbers and payloads come from docs/protocol.md.
"""

import functools
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass

from . import onboard
from .hidpp import CORDED, ERR_BUSY, ERR_HARDWARE, ERR_INVALID_ARGUMENT, Hidpp, HidppError, find_hidraw

VID, PID = 0x046D, 0xC08B
# (product id, wireless) in lookup order: the HERO, then the LIGHTSPEED through its
# receiver (the logitech-dj child node), then the LIGHTSPEED on its charging cable
PRODUCTS = ((0xC08B, False), (0x407F, True), (0xC08D, False))
LIGHTSPEED = (0x407F, 0xC08D)
POWERPLAY_PID = 0x405F  # the mat's own device, next to the mouse on its receiver
# Without logitech-dj child nodes (Windows, or Linux without hid-logitech-dj) the mouse
# is reached as device 1 on the receiver's own HID++ interface
RECEIVER_PIDS = (0xC539, 0xC53A, 0xC53F, 0xC547)
WIRELESS_INDEX = 1
# The mat is a paired device on the receiver too; without child nodes it's found by
# asking the receiver's other slots (logitech-dj puts it at 7, so that one first)
POWERPLAY_SLOTS = (7, 2, 3, 4, 5, 6)
POWERPLAY_RETRY = 30  # seconds before asking the receiver's slots again when no mat answered


def find_mouse():
    """(path, device index, wireless, product id) of the first G502 found, or Nones."""
    for pid, wireless in PRODUCTS:
        if path := find_hidraw(VID, pid):
            return path, CORDED, wireless, pid
    for pid in RECEIVER_PIDS:
        if path := find_hidraw(VID, pid):
            return path, WIRELESS_INDEX, True, None
    return None, None, False, None

ROOT, FEATURE_SET, FW_VERSION, DEVICE_NAME = 0x0000, 0x0001, 0x0003, 0x0005
BATTERY_VOLTAGE, ADJUSTABLE_DPI, REPORT_RATE = 0x1001, 0x2201, 0x8060
COLOR_LED_EFFECTS, ONBOARD_PROFILES, BUTTON_SPY = 0x8070, 0x8100, 0x8110

MODE_ONBOARD, MODE_HOST = 1, 2
ROM = 0x0100  # memory type 1 = read-only factory profiles
MIN_WRITE_BATTERY = 10  # % below which a wireless mouse may drop out mid-write

# Battery voltage (mV) to charge (%) for the LIGHTSPEED's Li-ion cell, interpolated
BATTERY_CURVE = ((4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60), (3811, 50),
                 (3778, 40), (3751, 30), (3717, 20), (3671, 10), (3646, 5), (3579, 2), (3500, 0))


if sys.platform == "win32":
    import msvcrt

    def _lock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)


class DeviceNotFound(Exception):
    pass


class NoPermission(DeviceNotFound):
    """The mouse is there but this user may not open it (the udev rule is missing)."""


class DeviceAsleep(DeviceNotFound):
    """The receiver is there but the wireless mouse doesn't answer (asleep or switched off)."""


def _exclusive(method):
    """Run a multi-request device method under G502.exclusive()."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self.exclusive():
            return method(self, *args, **kwargs)
    return wrapper


def parse_dpi_list(payload):
    """(min, max, step) from a 0x2201 DPI list: BE16 values where 0xE000|step
    marks a range between its neighbours, terminated by 0."""
    values = [int.from_bytes(payload[i:i + 2], "big") for i in range(0, len(payload) - 1, 2)]
    values = values[:values.index(0)] if 0 in values else values
    steps = [v & 0x1FFF for v in values if v >> 13 == 0b111]
    plain = [v for v in values if v >> 13 != 0b111]
    return min(plain), max(plain), (steps[0] if steps else 1)


def battery_percent(mv):
    """Rough charge estimate from the cell voltage."""
    if mv >= BATTERY_CURVE[0][0]:
        return 100
    for (hi_mv, hi), (lo_mv, lo) in zip(BATTERY_CURVE, BATTERY_CURVE[1:]):
        if mv >= lo_mv:
            return round(lo + (hi - lo) * (mv - lo_mv) / (hi_mv - lo_mv))
    return 0


@dataclass
class Battery:
    millivolts: int
    percent: int | None  # None while charging: the charger lifts the voltage, so it would read high
    charging: bool
    full: bool


@dataclass
class OnboardInfo:
    memory_model: int
    profile_format: int
    macro_format: int
    profile_count: int
    rom_profile_count: int
    button_count: int
    sector_count: int
    sector_size: int
    mechanical_layout: int
    various_info: int

    @property
    def has_gshift(self):
        return self.mechanical_layout & 0x03 == 2

    @property
    def has_dpi_shift(self):
        return (self.mechanical_layout & 0x0C) >> 2 == 2


@dataclass
class LedZone:
    index: int
    location: int
    effects: dict  # effect id -> effect index in this zone

    @property
    def name(self):
        return {1: "primary", 2: "logo"}.get(self.location, f"location-{self.location}")


class _LedDevice:
    """What the G502 and the POWERPLAY mat share: HID++ calls and 0x8070 lighting."""

    _zones = None

    def close(self):
        self.hidpp.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _call(self, feature_id, function, params=b"", **kw):
        idx = self.hidpp.feature_index(feature_id)
        if idx is None:
            raise HidppError(0x09, feature_id, function)
        return self.hidpp.request(idx, function, params, **kw)

    def led_zones(self):
        if self._zones is None:
            self._zones = []
            for z in range(self._call(COLOR_LED_EFFECTS, 0)[0]):
                zi = self._call(COLOR_LED_EFFECTS, 1, [z])
                effects = {}
                for e in range(zi[3]):
                    ei = self._call(COLOR_LED_EFFECTS, 2, [z, e])
                    effects[int.from_bytes(ei[2:4], "big")] = e
                self._zones.append(LedZone(z, int.from_bytes(zi[1:3], "big"), effects))
        return self._zones

    def set_led(self, zone, effect, persistence=0):
        """Show an LedEffect on a zone right now. persistence 0 = RAM only."""
        z = self.led_zones()[zone]
        if effect.effect not in z.effects:
            raise ValueError(f"zone {zone} has no effect 0x{effect.effect:02X}")
        params = effect.encode()[1:]
        if effect.effect == 0x01:
            params = params[:3] + b"\x02" + params[4:]  # no ramp, as G HUB does for live colors
        self._call(COLOR_LED_EFFECTS, 3, bytes([zone, z.effects[effect.effect]]) + params + bytes([persistence]))


class PowerPlay(_LedDevice):
    """The POWERPLAY mat's own device on the receiver; all it offers is its logo light."""

    def __init__(self, path, hidpp=None):
        self.hidpp = hidpp or Hidpp(path, any_index=True)
        self.path = path

    @classmethod
    def on_receiver(cls, path, skip=()):
        """The mat as one of the receiver's paired slots, reached through the receiver's own
        HID++ interface (Windows has no logitech-dj child nodes), or None."""
        for index in POWERPLAY_SLOTS:
            if index in skip:
                continue
            try:
                hidpp = Hidpp(path, index)
            except OSError:
                return None
            if _is_powerplay(hidpp):
                return cls(path, hidpp)
            hidpp.close()
        return None

    def get_led(self, zone=0):
        """The effect the zone shows now (getEffectSettings from RAM; the mat
        can't do getZoneEffect)."""
        r = self._call(COLOR_LED_EFFECTS, 9, [zone, 0])
        ids = {i: e for e, i in self.led_zones()[zone].effects.items()}
        return onboard.LedEffect.decode(bytes([ids.get(r[1], 0)]) + r[2:12])


# What the mat calls itself over HID++: on Windows it answers in slot 7 as its
# lighting chip, "Candy companion chip" (Logitech's codename), not as POWERPLAY
POWERPLAY_NAMES = (b"POWERPLAY", b"CANDY")


def _is_powerplay(hidpp):
    """Whether the device behind this slot is the mat: its name says so, or (if it has
    no name feature) it has lights and no DPI, unlike any mouse."""
    try:
        hidpp.request(0, 1, [0, 0, 0x5A], timeout=0.3, retries=0)  # an empty slot doesn't answer
        if (name_idx := hidpp.feature_index(DEVICE_NAME)) is not None:
            length = hidpp.request(name_idx, 0)[0]
            name = b""
            while len(name) < length:
                name += hidpp.request(name_idx, 1, [len(name)])
            return any(n in name[:length].upper() for n in POWERPLAY_NAMES)
        return hidpp.feature_index(COLOR_LED_EFFECTS) is not None and hidpp.feature_index(ADJUSTABLE_DPI) is None
    except (TimeoutError, HidppError, OSError):
        return False


class G502(_LedDevice):
    def __init__(self, path=None, wireless=False, index=CORDED):
        pid = None
        if not path:
            path, index, wireless, pid = find_mouse()
        if not path:
            raise DeviceNotFound("G502 not found (is it plugged in, or its receiver?)")
        try:
            # A logitech-dj child node answers with its receiver slot whatever index we send
            self.hidpp = Hidpp(path, index, any_index=wireless and index == CORDED)
        except PermissionError:
            raise NoPermission(f"no permission on {path}: " + ("quit Logitech G HUB" if sys.platform == "win32"
                               else "install udev/70-g502-hub.rules")) from None
        self.path = path
        self.wireless = wireless
        self.model = "G502 LIGHTSPEED" if wireless or pid in LIGHTSPEED else "G502 HERO"
        self._onboard_info = None
        self._powerplay = None
        self._powerplay_tried = None  # when the receiver's slots last had no mat
        self._lock_fd = None
        self._lock_depth = 0

    def close(self):
        if self._powerplay is not None:
            self._powerplay.close()
        super().close()

    def powerplay(self):
        """The POWERPLAY mat, or None when there's none."""
        if self._powerplay is None and (path := find_hidraw(VID, POWERPLAY_PID)):
            self._powerplay = PowerPlay(path)
        if self._powerplay is None and self.hidpp.index != CORDED and not self.hidpp.any_index:
            # The mouse goes through the receiver's own interface, so the mat does too
            now = time.monotonic()
            if self._powerplay_tried is None or now - self._powerplay_tried >= POWERPLAY_RETRY:
                self._powerplay = PowerPlay.on_receiver(self.path, skip=(self.hidpp.index,))
                self._powerplay_tried = None if self._powerplay else now
        return self._powerplay

    # ------------------------------------------------------------ identity

    def ping(self, timeout=0.5):
        """Raise DeviceAsleep unless the mouse answers quickly; the receiver can't
        tell us whether it is awake, so ask the mouse itself. Once more after a miss:
        over the radio a reply now and then comes late or not at all."""
        try:
            self.hidpp.request(0, 1, [0, 0, 0x5A], timeout=timeout, retries=1)
        except (TimeoutError, HidppError):
            raise DeviceAsleep(f"{self.model} is asleep or switched off. Move it to wake it up.") from None

    def features(self):
        """[(index, feature id, type flags, version)] for every feature."""
        count = self._call(FEATURE_SET, 0)[0]
        out = [(0, ROOT, 0, 0)]
        for i in range(1, count + 1):
            r = self._call(FEATURE_SET, 1, [i])
            out.append((i, int.from_bytes(r[0:2], "big"), r[2], r[3]))
        return out

    def name(self):
        length = self._call(DEVICE_NAME, 0)[0]
        name = b""
        while len(name) < length:
            name += self._call(DEVICE_NAME, 1, [len(name)])
        return name[:length].decode(errors="replace")

    def firmware(self):
        entities = []
        for e in range(self._call(FW_VERSION, 0)[0]):
            r = self._call(FW_VERSION, 1, [e])
            prefix = r[1:4].decode(errors="replace").strip("\0 ")
            entities.append((r[0] & 0x0F, f"{prefix} {r[4]:02X}.{r[5]:02X}.B{int.from_bytes(r[6:8], 'big'):04X}"))
        return entities

    def battery(self):
        """The Battery, or None on a corded mouse without one."""
        if self.hidpp.feature_index(BATTERY_VOLTAGE) is None:
            return None
        r = self._call(BATTERY_VOLTAGE, 0)
        mv, flags = int.from_bytes(r[0:2], "big"), r[2]
        # flags bit 7: external power; bits 0-2 then 0 = charging, 1 = full, 2 = slow charging
        charging = bool(flags & 0x80) and flags & 0x07 in (0, 2)
        full = bool(flags & 0x80) and flags & 0x07 == 1
        return Battery(mv, 100 if full else None if charging else battery_percent(mv), charging, full)

    # ------------------------------------------------------------ onboard profiles

    def onboard_info(self):
        if self._onboard_info is None:
            r = self._call(ONBOARD_PROFILES, 0)
            self._onboard_info = OnboardInfo(
                r[0], r[1], r[2], r[3], r[4], r[5], r[6],
                int.from_bytes(r[7:9], "big"), r[9], r[10])
        return self._onboard_info

    def get_mode(self):
        return self._call(ONBOARD_PROFILES, 2)[0]

    def set_mode(self, mode):
        if mode not in (MODE_ONBOARD, MODE_HOST):
            raise ValueError("mode must be 1 (onboard) or 2 (host)")
        self._call(ONBOARD_PROFILES, 1, [mode])

    def get_current_profile(self):
        """The active profile's sector, e.g. 0x0002 for user profile 2."""
        r = self._call(ONBOARD_PROFILES, 4)
        return r[0] << 8 | r[1]

    def set_current_profile(self, sector):
        self._call(ONBOARD_PROFILES, 3, sector.to_bytes(2, "big"))

    @contextmanager
    def exclusive(self, timeout=10.0):
        """Keep other programs off the mouse during a multi-request sequence.

        Memory reads and writes are several requests long; another program
        talking to the mouse in between can break them.
        """
        if self._lock_depth == 0:
            if self._lock_fd is None:
                runtime = os.environ.get("XDG_RUNTIME_DIR") or os.path.join(tempfile.gettempdir(), "g502-hub")
                os.makedirs(runtime, exist_ok=True)
                self._lock_fd = os.open(os.path.join(runtime, "g502-hub.lock"), os.O_RDWR | os.O_CREAT, 0o600)
            deadline = time.monotonic() + timeout
            while True:
                try:
                    _lock(self._lock_fd)
                    break
                except (BlockingIOError, PermissionError):  # Windows says PermissionError when it's held
                    if time.monotonic() > deadline:
                        raise IOError("another program is busy with the mouse; try again") from None
                    time.sleep(0.02)
        self._lock_depth += 1
        try:
            yield
        finally:
            self._lock_depth -= 1
            if self._lock_depth == 0:
                _unlock(self._lock_fd)

    @_exclusive
    def reload_current_profile(self, dpi_index=None):
        """Make the firmware re-read the active profile after it was rewritten.

        Selecting the profile that is already active does nothing, so hop to
        another enabled slot and straight back (disabled slots and factory
        profiles can't be selected). With no other enabled slot, as G HUB often
        leaves the mouse, leave host mode instead: that reloads it too.
        Afterwards go to DPI level `dpi_index`, or back to the one the user was on.

        The LIGHTSPEED refuses to select disabled slots, but applies writes to the
        active profile by itself, so with no other enabled slot there is nothing to do.
        """
        current = self.get_current_profile()
        if dpi_index is None:
            dpi_index = self.get_current_dpi_index()
        others = [e.sector for e in self.read_directory().entries if e.sector != current and e.enabled]
        if others:
            self.set_current_profile(others[0])
            self.set_current_profile(current)
        elif self.model == "G502 LIGHTSPEED":
            return
        else:
            self.set_mode(MODE_HOST)
            self.set_mode(MODE_ONBOARD)
        # Loading resets to the default DPI level; keep the one the user was on
        if dpi_index < len(self.read_profile(current).dpi_levels()):
            self.set_current_dpi_index(dpi_index)

    def get_current_dpi_index(self):
        return self._call(ONBOARD_PROFILES, 11)[0]

    def set_current_dpi_index(self, index):
        if not 0 <= index <= 4:
            raise ValueError("DPI index must be 0-4")
        self._call(ONBOARD_PROFILES, 12, [index])

    @_exclusive
    def read_sector(self, sector):
        size = self.onboard_info().sector_size
        data = bytearray(size)
        for off in range(0, size, 16):
            start = min(off, size - 16)  # the firmware rejects offsets past size-16
            r = self._call(ONBOARD_PROFILES, 5, sector.to_bytes(2, "big") + start.to_bytes(2, "big"))
            data[start:start + 16] = r[:16]
        return bytes(data)

    @_exclusive
    def write_sector(self, sector, data, allow_bad_crc=False):
        """Write a full sector and verify it by reading it back.

        Refuses ROM and out-of-range sectors. A sector with a bad CRC (such as
        an erased one) is only written with allow_bad_crc: the firmware stores
        it, answers HARDWARE_ERROR and then ignores the sector.
        """
        info = self.onboard_info()
        if sector >= ROM or sector >= info.sector_count:
            raise ValueError(f"sector 0x{sector:04X} is not writable")
        if len(data) != info.sector_size:
            raise ValueError(f"sector data must be {info.sector_size} bytes")
        sealed = onboard.crc_ok(data)
        if not sealed and not allow_bad_crc:
            raise ValueError("refusing to write a sector with a bad CRC")
        if self.wireless:
            # A mouse that dies or drops off the receiver mid-write leaves a half-written sector
            bat = self.battery()
            if bat and not (bat.charging or bat.full) and bat.percent < MIN_WRITE_BATTERY:
                raise IOError(f"battery at {bat.percent}%: charge the mouse before writing to it")
        # A whole-sector write is safe to repeat, so a busy or silent mouse gets two more tries
        for attempt in range(3):
            try:
                self._write_once(sector, data, sealed)
                break
            except (TimeoutError, HidppError) as e:
                if attempt == 2 or (isinstance(e, HidppError) and e.code != ERR_BUSY):
                    raise
                time.sleep(0.05)
        if self.read_sector(sector) != bytes(data):
            raise IOError(f"read-back of sector 0x{sector:04X} does not match what was written")

    def _write_once(self, sector, data, sealed):
        self._call(ONBOARD_PROFILES, 6, sector.to_bytes(2, "big") + b"\0\0" +
                   len(data).to_bytes(2, "big"), retries=0)
        for off in range(0, len(data), 16):
            self._call(ONBOARD_PROFILES, 7, data[off:off + 16].ljust(16, b"\xff"), retries=0)
        try:
            self._call(ONBOARD_PROFILES, 8, retries=0)
        except HidppError as e:
            if e.code != ERR_HARDWARE:
                raise
            if sealed:
                raise IOError(f"mouse rejected the CRC of sector 0x{sector:04X}") from e

    def read_directory(self):
        """The user profile directory, or the ROM one if the user one was never written."""
        user = onboard.Directory.decode(self.read_sector(0x0000))
        return user or onboard.Directory.decode(self.read_sector(ROM))

    def read_profile(self, sector):
        return onboard.Profile.decode(self.read_sector(sector))

    def write_profile(self, sector, profile):
        self.write_sector(sector, profile.encode())

    # ------------------------------------------------------------ DPI and report rate

    def dpi_range(self, sensor=0):
        """(min, max, step) from the sensor's DPI list."""
        return parse_dpi_list(self._call(ADJUSTABLE_DPI, 1, [sensor])[1:])

    def get_dpi(self, sensor=0):
        r = self._call(ADJUSTABLE_DPI, 2, [sensor])
        return int.from_bytes(r[1:3], "big")

    def set_dpi(self, dpi, sensor=0):
        """Temporary in onboard mode: the next profile or DPI change overrides it."""
        self._call(ADJUSTABLE_DPI, 3, bytes([sensor]) + dpi.to_bytes(2, "big"))

    def report_intervals(self):
        """Supported report intervals in ms."""
        mask = self._call(REPORT_RATE, 0)[0]
        return [n + 1 for n in range(8) if mask & (1 << n)]

    def get_report_interval(self):
        return self._call(REPORT_RATE, 1)[0]

    def set_report_interval(self, ms):
        self._call(REPORT_RATE, 2, [ms])

    # ------------------------------------------------------------ LEDs

    def set_led_software_control(self, on):
        self._call(COLOR_LED_EFFECTS, 8, [1, 1] if on else [0, 0])

    # ------------------------------------------------------------ button spy

    def spy_button_count(self):
        return self._call(BUTTON_SPY, 0)[0]

    def spy_start(self):
        self._call(BUTTON_SPY, 1)

    def spy_stop(self):
        self._call(BUTTON_SPY, 2)

    def spy_mapping(self):
        return list(self._call(BUTTON_SPY, 3)[:self.spy_button_count()])

    def spy_events(self, timeout):
        """Yield (mask) for each button-state report within `timeout` seconds."""
        idx = self.hidpp.feature_index(BUTTON_SPY)
        for ev in self.hidpp.read_events(timeout):
            if ev.feature_index == idx and ev.event_id == 0:
                yield int.from_bytes(ev.params[0:2], "big")
