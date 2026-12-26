"""Tables taken from the MekaMon 2.3.0 app: built-in animations and gait presets."""

from __future__ import annotations

from .protocol import Gait, GaitType

ANIMATION_FPS = 50  # the app divides a built-in animation's frame count by this

# id: (name, length in frames)
ANIMATIONS: dict[int, tuple[str, int]] = {
    1: ("Power Down", 480), 2: ("Big Win", 250), 3: ("Death", 350), 4: ("Fire", 30),
    5: ("Hit 3", 100), 6: ("Offence Lunge", 230), 7: ("Hit Left Side", 130),
    8: ("Hit Right Side", 130), 9: ("Hit Turn Left", 100), 10: ("Hit Turn Right", 100),
    11: ("Idle Temper", 300), 12: ("Surprise", 205), 13: ("Yawn", 280),
    14: ("Front Legs Stomp", 300), 15: ("Push Ups", 450), 16: ("Stretch Leg", 150),
    17: ("Itchy", 360), 18: ("Bow", 150), 19: ("Stretch 2", 250), 20: ("Tail Wag", 300),
    21: ("Stomp Left", 100), 22: ("Stomp Right", 100), 23: ("Wiggle", 300),
    24: ("Anxious", 300), 25: ("Wag", 150), 26: ("React", 300), 27: ("Bow Right", 150),
    28: ("Itchy Right", 200), 29: ("Itchy Left", 200), 30: ("Fire Hydrant", 300),
    31: ("Kinetic Sentry Guns", 25), 32: ("Coup de Grace 1", 250),
    33: ("Coup de Grace 2", 250), 34: ("Kinetic Sentry Barrage", 50),
    35: ("Overdrive", 150), 36: ("Overload", 50), 37: ("Power Leech", 50),
    38: ("Rain Fury", 350), 39: ("Snipe", 50), 40: ("Nanite Repair", 150),
    41: ("Armour Repair", 50), 42: ("Bolster Plates", 50), 43: ("Heatsinks", 50),
    44: ("Hextech Diagnostic", 50), 45: ("Limb Shot", 150), 46: ("Overstrike", 50),
    47: ("Power Surge", 60), 48: ("Relentless Barrage", 250), 49: ("Reroute Power", 50),
    50: ("Rewire Systems", 50), 51: ("Testudo Stance", 150), 52: ("Basic Shield", 40),
    53: ("Reboot 2", 200), 54: ("Bow Greet", 150), 55: ("Missile", 200),
    56: ("Gun Spray", 90), 57: ("Back Fire", 350), 58: ("Reboot", 150),
    59: ("Big Cannon", 400), 60: ("Gun Blasts", 140), 61: ("Offence Lunge 2", 230),
    62: ("Wiggle Jump", 90), 63: ("Fire 2", 30), 64: ("Dramatic Death", 300),
    65: ("Front Legs Stomp 2", 300), 66: ("Stretch Leg 2", 150), 67: ("Silly Fall", 300),
    68: ("Full Flip Over", 300), 69: ("Sway Walk", 300), 70: ("Death Flip 1", 150),
    71: ("Death Flip 2", 150), 72: ("Death and Rise", 170), 73: ("Happy Prince", 300),
    74: ("Passive Greet", 150),
}

# Values are the app's 0..1 sliders. The first seven use the trot gait.
GAITS: dict[str, Gait] = {
    "default": Gait(0.5, 0.55, 0.5, 0.54, 0.74, 0.75, GaitType.TROT, 0.3),
    "battle": Gait(0.5, 0.55, 0.45, 0.54, 0.74, 0.75, GaitType.TROT, 0.3),
    "battle-fast": Gait(0.5, 0.55, 0.6, 0.54, 0.74, 0.75, GaitType.TROT, 0.3),
    "battle-boost": Gait(0.5, 0.55, 0.8, 0.54, 0.74, 0.75, GaitType.TROT, 0.3),
    "battle-no-move": Gait(0.5, 0.3, 0.1, 0.1, 0.1, 0.1, GaitType.TROT, 0.0),
    "battle-shutdown": Gait(0.5, 0.3, 0.4, 0.5, 0.85, 0.55, GaitType.TROT, 0.0),
    "carpet": Gait(0.5, 0.5, 0.4, 0.8, 0.4, 0.6, GaitType.CRAWL, 0.5),
    "laminate": Gait(0.5, 0.5, 0.5, 0.7, 0.5, 0.7, GaitType.CRAWL, 0.4),
    "tile": Gait(0.5, 0.5, 0.6, 0.6, 0.6, 0.8, GaitType.CRAWL, 0.3),
}


# Judged by name and by what the app uses them for; most are untested on a robot.
ROUGH_ANIMATIONS = frozenset({3, 62, 64, 67, 68, 70, 71, 72})


def animation_id(which: int | str) -> int:
    """Accept an ID, a name such as "push ups", or a number in a string."""
    if isinstance(which, int):
        return which
    text = which.strip().lower()
    if text.isdigit():
        return int(text)
    for number, (name, _) in ANIMATIONS.items():
        if name.lower() == text:
            return number
    raise ValueError(f"unknown animation {which!r}; see 'python -m mekamon animations'")


def animation_seconds(number: int) -> float | None:
    """Length of a built-in animation, or None if the app's table lacks it."""
    entry = ANIMATIONS.get(number)
    return entry[1] / ANIMATION_FPS if entry else None
