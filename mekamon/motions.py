"""Reads the app's joint-animation files (mekamotion.json). No I/O to the robot here."""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import dataclass
from pathlib import Path

from .protocol import Joints, joint_angles

FPS = 50  # the app sends one frame every 0.02 s

Pose = tuple[Joints, Joints, Joints, Joints]  # front left, front right, back left, back right
STANDING: Pose = (Joints(hip=150, knee=180, thigh=125),) * 4


@dataclass(frozen=True)
class Motion:
    title: str
    frames: tuple[Pose, ...]

    def __post_init__(self) -> None:
        if not self.frames:
            raise ValueError(f"motion {self.title!r} has no frames")
        for pose in self.frames:
            joint_angles(*pose)  # reject unsafe angles before anything moves

    @property
    def seconds(self) -> float:
        return len(self.frames) / FPS


def blend(start: Pose, end: Pose, amount: float) -> Pose:
    """Linear blend between two poses; amount 0 is start and 1 is end."""
    def mix(a: int, b: int) -> int:
        return round(a + (b - a) * amount)
    return tuple(Joints(mix(a.hip, b.hip), mix(a.knee, b.knee), mix(a.thigh, b.thigh))
                 for a, b in zip(start, end))


def _fill(keys: dict[int, Joints], count: int) -> list[Joints]:
    """Expand one leg's keyframes to every frame, holding the ends."""
    if not keys:
        raise ValueError("a leg has no keyframes")
    times = sorted(keys)
    out = [keys[times[0]]] * (times[0] + 1)
    for a, b in zip(times, times[1:]):
        for t in range(a + 1, b + 1):
            out.append(blend((keys[a],), (keys[b],), (t - a) / (b - a))[0])
    out += [keys[times[-1]]] * (count - len(out))
    return out[:count]


def decode_motion(title: str, data: str) -> Motion:
    """data is base64(4-byte length + gzip(JSON)), as stored by the app."""
    document = json.loads(gzip.decompress(base64.b64decode(data)[4:]))
    keys: list[dict[int, Joints]] = [{}, {}, {}, {}]
    for index, frame in enumerate(document["Frames"]):
        for leg in range(4):
            angles = frame["Legs"][leg]
            if angles["HasValue"]:
                keys[leg][index] = Joints(angles["Hip"], angles["Knee"], angles["Thigh"])
    count = len(document["Frames"])
    return Motion(title, tuple(zip(*(_fill(k, count) for k in keys))))


def load_motions(path: str | Path) -> list[Motion]:
    """Load every motion in a mekamotion.json file."""
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    return [decode_motion(entry["title"], entry["data"]) for entry in entries]


def find_motion(motions: list[Motion], title: str) -> Motion:
    for motion in motions:
        if motion.title.lower() == title.strip().lower():
            return motion
    raise ValueError(f"no motion called {title!r}")
