"""Reads an Xbox-style controller through Windows' own XInput library."""

from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass

BUTTONS = {"up": 0x0001, "down": 0x0002, "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000}
DEADZONE = 0.25        # worn sticks rarely rest at exactly zero
RESCAN_SECONDS = 2.0   # asking about empty slots is slow, so do it rarely


@dataclass(frozen=True)
class PadState:
    """Axes are -1..1, positive forward, right and clockwise."""
    forward: float = 0.0
    strafe: float = 0.0
    turn: float = 0.0
    buttons: frozenset[str] = frozenset()

    @property
    def centred(self) -> bool:
        return not (self.forward or self.strafe or self.turn)

    def vector(self, walk: int, turn: int) -> tuple[int, int, int]:
        return (round(self.forward * walk), round(self.strafe * walk),
                round(self.turn * turn))


def axis(raw: int) -> float:
    """Scale a stick reading to -1..1, with a dead centre and no jump at its edge."""
    value = max(-1.0, raw / 32767)
    if abs(value) <= DEADZONE:
        return 0.0
    size = (abs(value) - DEADZONE) / (1 - DEADZONE)
    return size if value > 0 else -size


class _XInputState(ctypes.Structure):
    _fields_ = [("packet", ctypes.c_uint32), ("buttons", ctypes.c_uint16),
                ("left_trigger", ctypes.c_uint8), ("right_trigger", ctypes.c_uint8),
                ("lx", ctypes.c_int16), ("ly", ctypes.c_int16),
                ("rx", ctypes.c_int16), ("ry", ctypes.c_int16)]


def _load_xinput():
    if not hasattr(ctypes, "WinDLL"):
        return None  # not Windows
    for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
        try:
            return ctypes.WinDLL(name)
        except OSError:
            continue
    return None


class Gamepad:
    """Finds the first connected controller and follows it if it is replugged."""

    def __init__(self) -> None:
        self._dll = _load_xinput()
        self._slot: int | None = None
        self._next_scan = 0.0

    def _query(self, slot: int) -> PadState | None:
        raw = _XInputState()
        if self._dll.XInputGetState(slot, ctypes.byref(raw)) != 0:
            return None
        return PadState(axis(raw.ly), axis(raw.lx), axis(raw.rx),
                        frozenset(n for n, bit in BUTTONS.items() if raw.buttons & bit))

    def read(self) -> PadState | None:
        """The controller's current state, or None if there is none."""
        if self._dll is None:
            return None
        if self._slot is not None:
            state = self._query(self._slot)
            if state:
                return state
            self._slot = None
        if time.monotonic() < self._next_scan:
            return None
        self._next_scan = time.monotonic() + RESCAN_SECONDS
        for slot in range(4):
            state = self._query(slot)
            if state:
                self._slot = slot
                return state
        return None
