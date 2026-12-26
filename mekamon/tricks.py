"""Moves for firmware 1.10. Most are homemade from driving and body height;
gyrate is a mode built into the robot."""

from __future__ import annotations

import asyncio

from . import protocol as p
from .robot import MekaMon

BEAT = 0.4        # seconds; every pause and move is a multiple of this
LOW = 15          # lowest body height tried on a real robot
TURN = 20         # gentle: the app's own limits are 24 for turning, 80 for walking
STEP = 40


async def _height(robot: MekaMon, value: int) -> None:
    await robot.request(p.body_height(value))


async def _dip(robot: MekaMon, normal: int) -> None:
    middle = (LOW + normal) // 2
    for height in (middle, LOW, middle, normal):
        await _height(robot, height)
        await asyncio.sleep(BEAT)


async def _greet(robot: MekaMon, normal: int) -> None:
    await _dip(robot, normal)
    for turn in (TURN, -TURN, -TURN, TURN):  # right, back, left, back
        await robot.move(turn=turn, seconds=BEAT * 1.5)


async def _dance(robot: MekaMon, normal: int) -> None:
    for side in (1, -1):
        await robot.move(strafe=STEP * side, seconds=BEAT * 2)
        await _dip(robot, normal)
        await robot.move(strafe=-STEP * side, seconds=BEAT * 2)
        await robot.move(turn=TURN * side, seconds=BEAT * 3)
    await _dip(robot, normal)


async def _pushups(robot: MekaMon, normal: int) -> None:
    for _ in range(4):
        await _dip(robot, normal)


async def _gyrate(robot: MekaMon, _normal: int) -> None:
    """The robot's own Gyrate mode; walking resumes only once KINEMATIC is restored."""
    try:
        await robot.request(p.stance(p.Stance.GYRATE))
        await asyncio.sleep(BEAT * 10)
    finally:
        if robot.connected:
            await robot.request(p.stance(p.Stance.KINEMATIC))


TRICKS = {"greet": _greet, "dance": _dance, "pushups": _pushups, "gyrate": _gyrate}


async def perform(robot: MekaMon, name: str) -> None:
    """Do a trick, then stop and restore the original height, even if cancelled."""
    if name not in TRICKS:
        raise ValueError(f"unknown trick {name!r}; choose from {', '.join(TRICKS)}")
    normal = p.gait_byte(p.GaitParam.BODY_HEIGHT, (await robot.get_gait()).body_height)
    try:
        await TRICKS[name](robot, normal)
    finally:
        if robot.connected:
            await robot.stop()
            await _height(robot, normal)
