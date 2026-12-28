"""Mixed scoring traffic: 4 in 5 requests score one account, 1 in 5 scores a group."""

import csv
import json
import random
from pathlib import Path

from locust import FastHttpUser, constant_throughput, events, task

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = [row["user_id"] for row in csv.DictReader(open(ROOT / "data" / "raw" / "accounts.csv", encoding="utf-8"))]
GROUPS = [c["members"] for c in json.loads((ROOT / "data" / "processed" / "clusters.json").read_text(encoding="utf-8"))]


@events.init_command_line_parser.add_listener
def _(parser):
    parser.add_argument("--rps-per-user", type=float, default=0, help="0 sends the next request at once")


class ScoringUser(FastHttpUser):
    def wait_time(self):
        rate = self.environment.parsed_options.rps_per_user
        return constant_throughput(rate)(self) if rate else 0

    @task(4)
    def account(self):
        self.client.get(f"/score/account/{random.choice(ACCOUNTS)}", name="account")

    @task(1)
    def ring(self):
        self.client.post("/score/ring", json={"account_ids": random.choice(GROUPS)}, name="ring")
