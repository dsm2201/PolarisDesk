"""Weekly and one-time schedules evaluated by the Windows application."""
from datetime import date, datetime, timedelta
import uuid

from profiles import Profile
from syncleo import MODE, NIGHT, Request, heat_commands, validate_request

STOP, NIGHT_ON, NIGHT_OFF = 0, 7, 8


def make_rule(label: str, clock: str, days: list[int], mode: int, temperature: int,
              one_date: str | None, profile: Profile) -> dict:
    run_time = datetime.strptime(clock, "%H:%M").time()
    if one_date:
        when = datetime.combine(date.fromisoformat(one_date), run_time)
        if when <= datetime.now():
            raise ValueError("Для разового запуска выбери будущее время.")
    elif not days or any(day not in range(7) for day in days):
        raise ValueError("Выбери хотя бы один день.")
    rule = {
        "id": uuid.uuid4().hex,
        "label": label.strip() or "Чайник",
        "time": clock,
        "days": sorted(set(days)),
        "date": one_date,
        "mode": mode,
        "temperature": temperature,
        "enabled": True,
    }
    validate_request(profile, request_for(rule, profile))
    return rule


def due_rules(rules: list[dict], history: dict, now: datetime):
    occurrence = now.strftime("%Y-%m-%d %H:%M")
    for rule in rules:
        if not rule.get("enabled"):
            continue
        if rule.get("date"):
            if rule["date"] != occurrence[:10]:
                continue
        elif now.weekday() not in rule.get("days", []):
            continue
        if rule.get("time") != occurrence[-5:] or history.get(rule["id"], {}).get("at") == occurrence:
            continue
        yield rule, occurrence


def next_rule(rules: list[dict], now: datetime):
    candidates = []
    for rule in rules:
        if not rule.get("enabled"):
            continue
        clock = datetime.strptime(rule["time"], "%H:%M").time()
        if rule.get("date"):
            when = datetime.combine(date.fromisoformat(rule["date"]), clock)
            if when > now:
                candidates.append((when, rule["label"]))
            continue
        for offset in range(8):
            day = now.date() + timedelta(days=offset)
            when = datetime.combine(day, clock)
            if when > now and day.weekday() in rule.get("days", []):
                candidates.append((when, rule["label"]))
                break
    return min(candidates, default=None)


def request_for(rule: dict, profile: Profile) -> Request:
    mode = rule["mode"]
    if mode == STOP:
        commands = ((MODE, b"\x00"),)
    elif mode in (NIGHT_ON, NIGHT_OFF):
        commands = ((NIGHT, bytes([int(mode == NIGHT_ON)])),)
    else:
        commands = heat_commands(profile, mode, rule["temperature"])
    return Request(rule["label"], commands, rule["id"])
