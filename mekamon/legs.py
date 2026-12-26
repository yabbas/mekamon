"""Hand control of single legs: set a target pose and the legs ease towards it."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from . import protocol as p
from .motions import FPS, STANDING, Pose
from .robot import MekaMon

STEP = 2       # most a joint moves per frame, so its full range takes about a second
REPEAT = 10    # frames between repeats while still, in case one was lost


def with_leg(pose: Pose, leg: p.Leg, joints: p.Joints) -> Pose:
    """The same pose with one leg changed."""
    return pose[:leg] + (joints,) + pose[leg + 1:]


def step_towards(pose: Pose, target: Pose) -> Pose:
    def move(now: int, goal: int) -> int:
        return now + max(-STEP, min(STEP, goal - now))
    return tuple(replace(a, hip=move(a.hip, b.hip), knee=move(a.knee, b.knee),
                         thigh=move(a.thigh, b.thigh)) for a, b in zip(pose, target))


class LegControl:
    """Run run() as a task, assign to target at any time, and end with finish()."""

    def __init__(self, robot: MekaMon) -> None:
        self.robot = robot
        self.pose: Pose = STANDING    # the last pose sent
        self.target: Pose = STANDING
        self.ready = False            # the robot accepted joint control
        self.finished = False
        self._leaving = False
        self._done = asyncio.Event()

    def hold(self) -> None:
        """Stop the legs where they are."""
        self.target = self.pose

    async def run(self) -> None:
        """Raises RobotError if the robot does not accept joint control."""
        try:
            async with self.robot.joint_control():
                self.pose = self.target = await self.robot.current_pose()
                self.ready = True
                await self._follow(lambda: self._leaving)
                self.target = STANDING
                await self._follow(lambda: self.pose == self.target)
        finally:
            self.ready, self.finished = False, True
            self._done.set()

    async def finish(self) -> None:
        """Return to standing, hand the legs back to walking, and wait for that."""
        self._leaving = True
        await self._done.wait()

    async def _follow(self, ended) -> None:
        still = 0
        while self.robot.connected and not ended():
            pose = step_towards(self.pose, self.target)
            still = 0 if pose != self.pose else still + 1
            if still % REPEAT == 0:
                await self.robot.set_joints(pose)
                self.pose = pose
            await asyncio.sleep(1 / FPS)