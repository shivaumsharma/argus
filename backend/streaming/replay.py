"""
Streams the existing synthetic dataset into Kafka, oldest event first.

Run: python -m backend.streaming.replay [--rate 2000]
Running it again is safe: event ids are fixed, so the consumer stores each event once.
"""

import argparse
import json
import os
import time

from .events import TOPIC, events_from_csv

PARTITIONS = 3


def ensure_topic(bootstrap: str, topic: str):
    from confluent_kafka import KafkaError, KafkaException
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})  # must outlive the request, so keep a name on it
    created = admin.create_topics([NewTopic(topic, num_partitions=PARTITIONS, replication_factor=1)], request_timeout=15)
    try:
        created[topic].result(timeout=20)
    except KafkaException as e:
        if e.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
            raise


def replay(events: list, producer, topic: str = TOPIC, rate: float = 0) -> int:
    """Sends every event, keyed by account so one account's events stay in order. rate is events
    per second, 0 means as fast as possible. Raises if any message was not delivered."""
    failures = []

    def on_delivery(err, _msg):
        if err is not None:
            failures.append(str(err))

    start = time.monotonic()
    for i, event in enumerate(events):
        value = json.dumps(event).encode()
        key = event.get("user_id", "").encode()
        while True:
            try:
                producer.produce(topic, key=key, value=value, on_delivery=on_delivery)
                break
            except BufferError:  # local send queue is full: let it drain, then retry
                producer.poll(0.5)
        producer.poll(0)
        if rate:
            ahead = (i + 1) / rate - (time.monotonic() - start)
            if ahead > 0:
                time.sleep(ahead)
    undelivered = producer.flush(60)
    if undelivered or failures:
        raise RuntimeError(f"{undelivered + len(failures)} event(s) not delivered: {failures[:1]}")
    return len(events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "127.0.0.1:19092"))
    parser.add_argument("--topic", default=TOPIC)
    parser.add_argument("--raw-dir", default=None)
    parser.add_argument("--rate", type=float, default=0, help="events per second (default: no limit)")
    args = parser.parse_args()

    from confluent_kafka import Producer
    ensure_topic(args.bootstrap, args.topic)
    producer = Producer({"bootstrap.servers": args.bootstrap, "enable.idempotence": True, "linger.ms": 20,
                         "compression.type": "lz4"})
    events = events_from_csv(args.raw_dir)
    start = time.monotonic()
    n = replay(events, producer, args.topic, args.rate)
    print(f"Replayed {n:,} events to {args.topic} in {time.monotonic() - start:.1f}s")


if __name__ == "__main__":
    main()
