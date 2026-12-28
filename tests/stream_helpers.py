"""Event builders and stand-ins for the Kafka client."""

import json

from backend.streaming.events import TOPIC, parse_event


def event(event_type="account_signup", **fields):
    base = {"event_id": f"{event_type}:U1", "event_type": event_type, "event_ts": "2026-03-01", "user_id": "U1"}
    return {**base, **fields}


def signup(user_id, ts="2026-03-01", **fields):
    return event(event_id=f"acct:{user_id}", user_id=user_id, event_ts=ts, **fields)


def parse(e):
    return parse_event(json.dumps(e).encode())


class _Error:
    def __init__(self, fatal):
        self._fatal = fatal

    def fatal(self):
        return self._fatal


class _Message:
    def __init__(self, value, offset):
        self._value, self._offset = value, offset

    def error(self):
        return _Error(self._value[1]) if isinstance(self._value, tuple) else None

    def value(self):
        return self._value

    def topic(self):
        return TOPIC

    def partition(self):
        return 0

    def offset(self):
        return self._offset


class FakeConsumer:
    """Hands out the given batches one by one, then stays silent."""

    def __init__(self, batches, after=None):
        self.batches, self.after, self.offset = list(batches), after, 0

    def consume(self, num_messages, timeout):
        if not self.batches:
            return []
        out = []
        for value in self.batches.pop(0):
            out.append(_Message(value, self.offset))
            self.offset += 1
        if not self.batches and self.after:
            self.after()
        return out


class FakeProducer:
    def __init__(self, full_first=0, fail=False):
        self.full, self.fail, self.sent = full_first, fail, []

    def produce(self, topic, key, value, on_delivery):
        if self.full:
            self.full -= 1
            raise BufferError
        self.sent.append((topic, key, value))
        on_delivery("broker down" if self.fail else None, None)

    def poll(self, _timeout):
        return 0

    def flush(self, _timeout):
        return 0
