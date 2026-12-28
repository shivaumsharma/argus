"""
Reads events from Kafka into DuckDB, recomputes the features and publishes a snapshot for the API.

Offsets are saved in DuckDB with the events, so a crash between two batches loses nothing and
counts nothing twice. Run one consumer: rings cross partitions, so features need all the events.

Run: python -m backend.streaming.consumer [--until-idle 10]
"""

import argparse
import os
import signal
import threading
import time

from .detect import refresh
from .events import TOPIC, InvalidEvent, parse_event
from .store import STORE_DIR, FeatureStore

BATCH_SIZE = 5000


def consume_batch(consumer, store: FeatureStore, timeout: float = 1.0) -> tuple[int, int]:
    """Handles one batch. Returns (messages read, new events stored)."""
    messages = consumer.consume(num_messages=BATCH_SIZE, timeout=timeout)
    rows, rejected, offsets = [], [], {}
    for msg in messages:
        if msg.error():
            if msg.error().fatal():
                raise RuntimeError(f"Kafka error: {msg.error()}")
            print(f"  [kafka] {msg.error()}")
            continue
        where = (msg.topic(), msg.partition())
        try:
            rows.append(parse_event(msg.value()))
        except InvalidEvent as e:
            raw = (msg.value() or b"")[:2000].decode("utf-8", "replace")
            rejected.append((f"{where[0]}/{where[1]}/{msg.offset()}", str(e), raw))
        offsets[where] = msg.offset() + 1
    if not offsets:
        return 0, 0
    stored = store.write_batch(rows, rejected, offsets)
    return len(rows) + len(rejected), stored


def run(consumer, store: FeatureStore, serving_dir, refresh_seconds: float = 30, until_idle: float = 0,
        stop: threading.Event = None, clock=time.monotonic) -> dict:
    """Consumes until `stop` is set, or until no message has arrived for `until_idle` seconds."""
    stop = stop or threading.Event()
    totals = {"read": 0, "stored": 0, "snapshots": 0}
    last_message = last_refresh = clock()
    pending = store.event_count() > 0  # a crash may have saved events that were never published

    def publish():
        started = time.monotonic()
        rings = refresh(store)
        version = store.publish(serving_dir)
        totals["snapshots"] += 1
        print(f"Snapshot {version}: {store.event_count():,} events, {len(rings)} groups, "
              f"{sum(r['flagged'] for r in rings)} flagged ({time.monotonic() - started:.1f}s)", flush=True)

    while not stop.is_set():
        read, stored = consume_batch(consumer, store)
        now = clock()
        totals["read"] += read
        totals["stored"] += stored
        pending = pending or stored > 0
        if read:
            last_message = now
        idle = until_idle and now - last_message >= until_idle
        if pending and (idle or now - last_refresh >= refresh_seconds):
            publish()
            pending, last_refresh = False, clock()
        if idle:
            break
    if pending:
        publish()
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "127.0.0.1:19092"))
    parser.add_argument("--topic", default=TOPIC)
    parser.add_argument("--store", default=str(STORE_DIR / "features.duckdb"))
    parser.add_argument("--serving-dir", default=os.environ.get("ARGUS_SERVING_DIR", str(STORE_DIR / "serving")))
    parser.add_argument("--refresh-seconds", type=float, default=30)
    parser.add_argument("--until-idle", type=float, default=0, help="stop after this many quiet seconds")
    args = parser.parse_args()

    from confluent_kafka import Consumer
    from .replay import ensure_topic

    store = FeatureStore(args.store)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    ensure_topic(args.bootstrap, args.topic)
    consumer = Consumer({"bootstrap.servers": args.bootstrap, "group.id": "argus-features",
                         "enable.auto.commit": False, "auto.offset.reset": "earliest"})

    def resume(consumer, partitions):
        for p in partitions:
            saved = store.next_offset(p.topic, p.partition)
            if saved is not None:
                p.offset = saved
        consumer.assign(partitions)

    consumer.subscribe([args.topic], on_assign=resume)
    try:
        totals = run(consumer, store, args.serving_dir, args.refresh_seconds, args.until_idle, stop)
        print(f"Read {totals['read']:,} messages, stored {totals['stored']:,} new events")
    finally:
        consumer.close()
        store.close()


if __name__ == "__main__":
    main()
