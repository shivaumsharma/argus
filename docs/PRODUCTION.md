# Streaming, scoring and monitoring

How Argus runs as a service. The detector is the same one described in [ARCHITECTURE.md](ARCHITECTURE.md). The streaming path calls the same grouping code and the same rules, and a test checks that all 166 groups come out identical to the batch run, down to every feature value.

```mermaid
flowchart LR
    A[replay.py] -->|JSON events| B[Kafka topic<br/>argus.events]
    B --> C[consumer.py]
    C -->|events and offsets,<br/>one transaction| D[(DuckDB)]
    D -->|sql/features/*.sql| E[Features, groups, verdicts]
    E -->|read-only snapshot| F[Scoring API]
    D --> G[Drift report]
```

## Streaming features

`backend/streaming/replay.py` turns the five CSVs into 97,406 events and sends them in time order. Phone numbers and emails are left out because no feature uses them.

`backend/streaming/consumer.py` checks each event, stores it in DuckDB and rebuilds the features. The logic is plain SQL in [`sql/features/`](../sql/features):

| File | What it computes |
|---|---|
| `01_account_state.sql` | One row per account: first signup, first claim, latest device and payment method |
| `02_account_features.sql` | Shared device, shared payment and referral chain features, with window functions |
| `03_ring_features.sql` | Features for a whole group, matching `backend/pipeline/features.py` |
| `04_drift_features.sql` | Signup features for one week, for the drift report |

What happens when things go wrong:

- **The same event arrives twice.** It is stored once, because `event_id` is the primary key.
- **The consumer crashes.** Kafka offsets are saved in the same transaction as the events, so it picks up where the data ends.
- **Events arrive out of order.** Features are rebuilt from all stored events, so order does not matter.
- **An event is malformed.** It goes to the `dead_letters` table with the reason.
- **The API reads during an update.** The consumer writes a new file, then switches a pointer to it. The API never sees half a snapshot.

## Scoring API

| Request | Answer |
|---|---|
| `GET /score/account/{user_id}` | The verdict on the account's group, plus its own features |
| `POST /score/ring` | A verdict on any 2 to 500 accounts, scored as one group |
| `GET /score/ring/{ring_id}` | The stored verdict for a group Argus found |
| `GET /health`, `GET /ready` | Is the process up, and does it have data |

It only reports scores. Nothing in it bans, blocks or moves money. Load test numbers are in [RESULTS.md](RESULTS.md#scoring-api-load-test).

## Experiment tracking

`python -m backend.log_experiments` copies the stored results into MLflow. Nothing is retrained. Every run has a `flag_rule` tag, because the numbers do not all mean the same thing:

| Tag | Meaning |
|---|---|
| `rules` | The detector's own rules. Labels are never read. |
| `label_density` | A group counts as flagged when over half its members are labelled fraud. Precision is high by design, so these runs measure how clean the groups are. |
| `trained_model` | A classifier scored on data it was not trained on. |

The YelpChi 99.2% and Elliptic 72.0% precision figures are `label_density` runs. The YelpChi model that never sees test labels reaches 17.5% precision at 58.6% recall.

## Drift report

`python -m backend.drift_report` compares the latest week of signups with everything before it, using PSI. It runs every Monday in GitHub Actions and fails the job when a feature has drifted.

The usual PSI limits of 0.10 and 0.25 were too tight here. A week has about 140 signups and rings sign up in bursts, so ordinary weeks passed them often. Each limit is therefore raised to what past weeks normally reach. Checked on 24 weeks the baseline had not seen, 2 raised a false alarm.

## Known limits

- One consumer only. Rings cross partitions, so features need every event in one place.
- Features are rebuilt in full on each refresh. That takes about 3 seconds for 7,500 accounts and would need to become incremental at a much larger size.
- The API has no login. The compose file only opens its ports on the local machine.
- The scheduled drift job checks the dataset in the repo, because there is no live traffic.
- When a device or payment id is missing, the SQL treats it as not shared. `backend/pipeline/features.py` counts two missing ids as a match. The dataset has no missing ids, so the results are the same.
