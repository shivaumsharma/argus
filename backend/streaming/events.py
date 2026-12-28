"""
The event format on the Kafka topic, and how the existing CSV dataset becomes events.

Phone numbers and emails are left out on purpose: no feature uses them.
"""

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..pipeline.data_io import RAW_DIR

TOPIC = "argus.events"
COLUMNS = ["event_id", "event_type", "event_ts", "user_id", "device_id", "ip_address",
           "payment_id", "action_type", "order_value", "referrer_id"]
EVENT_TYPES = ("account_signup", "payment_added", "session", "order_placed", "referral")


class InvalidEvent(ValueError):
    pass


def events_from_csv(raw_dir: Path = None) -> list[dict]:
    """The five raw CSVs as one list of events, in time order."""
    raw_dir = Path(raw_dir or RAW_DIR)

    def table(name, event_type, id_col, id_prefix, columns):
        df = pd.read_csv(raw_dir / name, dtype=str)
        out = df[list(columns)].rename(columns=columns)
        out.insert(0, "event_type", event_type)
        out.insert(0, "event_id", id_prefix + df[id_col])
        return out

    frames = [
        table("accounts.csv", "account_signup", "user_id", "acct:", {
            "user_id": "user_id", "signup_date": "event_ts",
            "device_fingerprint_id": "device_id", "ip_address_at_signup": "ip_address"}),
        table("payment_instruments.csv", "payment_added", "user_id", "pay:", {
            "user_id": "user_id", "instrument_first_seen_date": "event_ts", "instrument_hash": "payment_id"}),
        table("sessions.csv", "session", "session_id", "sess:", {
            "user_id": "user_id", "timestamp": "event_ts", "device_fingerprint_id": "device_id",
            "ip_address": "ip_address", "action_type": "action_type"}),
        table("orders.csv", "order_placed", "order_id", "order:", {
            "user_id": "user_id", "order_date": "event_ts", "order_value": "order_value"}),
        table("referrals.csv", "referral", "referral_id", "ref:", {
            "referred_user_id": "user_id", "claim_date": "event_ts", "referrer_user_id": "referrer_id",
            "bonus_amount": "bonus_amount"}),
    ]
    events = []
    for df in frames:
        for row in df.to_dict("records"):
            event = {k: v for k, v in row.items() if isinstance(v, str)}  # drops missing values
            for field in ("order_value", "bonus_amount"):
                if field in event:
                    try:
                        event[field] = float(event[field])
                    except ValueError:
                        pass  # sent as it is, so the consumer rejects it with a reason
            events.append(event)
    # Date-only rows sort before the same day's sessions, so an account arrives before its activity.
    order = {t: i for i, t in enumerate(EVENT_TYPES)}
    events.sort(key=lambda e: (e.get("event_ts", ""), order[e["event_type"]], e.get("event_id", "")))
    return events


def _text(event: dict, field: str, required: bool = False):
    value = event.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise InvalidEvent(f"missing {field}")
        return None
    if not isinstance(value, str):
        raise InvalidEvent(f"{field} is not text")
    return value


def _amount(event: dict, field: str):
    value = event.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise InvalidEvent(f"missing, negative or non-numeric {field}")
    return float(value)


def parse_event(raw: bytes) -> tuple:
    """One Kafka message value -> a row for the events table. Raises InvalidEvent with the reason."""
    try:
        event = json.loads(raw)
    except (TypeError, ValueError) as e:  # ValueError covers bad JSON and bad UTF-8
        raise InvalidEvent("not valid JSON") from e
    if not isinstance(event, dict):
        raise InvalidEvent("not a JSON object")

    event_type = _text(event, "event_type", required=True)
    if event_type not in EVENT_TYPES:
        raise InvalidEvent(f"unknown event_type {event_type[:40]!r}")
    try:
        ts = datetime.fromisoformat(_text(event, "event_ts", required=True))
        if ts.tzinfo is not None:
            ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError) as e:
        if isinstance(e, InvalidEvent):
            raise
        raise InvalidEvent("unparseable event_ts") from e

    order_value = _amount(event, "order_value") if event_type == "order_placed" else None
    if event_type == "referral":
        _amount(event, "bonus_amount")
    return (
        _text(event, "event_id", required=True), event_type, ts, _text(event, "user_id", required=True),
        _text(event, "device_id"), _text(event, "ip_address"),
        _text(event, "payment_id", required=event_type == "payment_added"),
        _text(event, "action_type", required=event_type == "session"),
        order_value,
        _text(event, "referrer_id", required=event_type == "referral"),
    )
