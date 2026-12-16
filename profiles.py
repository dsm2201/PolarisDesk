"""Polaris kettle capabilities keyed by the Syncleo device type."""
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Profile:
    name: str
    modes: dict[int, tuple[int, int, int]]
    features: frozenset[str]


def lookup(device_type: int | None) -> Profile:
    return PROFILES.get(device_type, UNKNOWN)


UNKNOWN = Profile("Polaris IQ Home", {}, frozenset())
PROFILES = {
    int(device_type): Profile(data["name"],
                              {int(mode): tuple(limits) for mode, limits in data["modes"].items()},
                              frozenset(data["features"]))
    for device_type, data in json.loads(
        Path(__file__).with_name("profiles.json").read_text(encoding="utf-8")).items()
}
