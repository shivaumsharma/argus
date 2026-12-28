"""
Compares the latest week of signups with the training baseline and writes a short report.

The measure is PSI (population stability index) on the features from sql/features/. The usual cut-offs
are 0.10 (watch) and 0.25 (drift). They are not enough here: a week has about 140 signups and rings
sign up in bursts, so ordinary weeks can pass them. The baseline therefore also stores how far past
weeks moved. "Watch" must beat 95% of them and "drift" must beat all of them.

python -m backend.drift_report                    compare, write drift_report.html
python -m backend.drift_report --write-baseline   rebuild data/baseline/feature_baseline.json
"""

import argparse
import html
import json
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from .pipeline.data_io import RAW_DIR, ROOT
from .streaming.events import InvalidEvent, events_from_csv, parse_event
from .streaming.store import FeatureStore, read_sql

BASELINE_PATH = ROOT / "data" / "baseline" / "feature_baseline.json"
WATCH, DRIFT = 0.10, 0.25
MIN_ACCOUNTS = 50
WINDOW_DAYS = 7
SETTLE = timedelta(days=1)  # newer signups have not had their full first day yet

# Counts get one bin per value. Continuous features get five equal-sized bins from the baseline.
COUNT_EDGES = {
    "payment_accounts_7d": [1.5, 2.5],
    "device_accounts_7d": [1.5, 2.5, 4.5],
    "subnet_accounts_7d": [1.5, 2.5, 4.5],
    "referral_chain_depth": [0.5, 1.5],
}
EXPLAIN = ("PSI measures how far this week has moved from the baseline. The two limits come from how much "
           "past weeks normally moved.")
LABELS = {
    "payment_accounts_7d": "Accounts on the same payment method, past 7 days",
    "device_accounts_7d": "Accounts on the same device, past 7 days",
    "subnet_accounts_7d": "Accounts on the same network, past 7 days",
    "referral_chain_depth": "Position in the referral chain",
    "first_day_claim_hours": "Hours from signup to bonus claim, first day only",
}


def store_from_csv(raw_dir=None) -> FeatureStore:
    rows = []
    for event in events_from_csv(raw_dir or RAW_DIR):
        try:
            rows.append(parse_event(json.dumps(event).encode()))
        except InvalidEvent as e:
            print(f"  skipped {event.get('event_id')}: {e}")
    store = FeatureStore()
    store.write_batch(rows)
    store.build_account_features()
    return store


def cohort(con, start: datetime, end: datetime) -> dict:
    cursor = con.execute(read_sql("04_drift_features.sql"), {"start_ts": start, "end_ts": end})
    names = [d[0] for d in cursor.description]
    rows = cursor.fetchall()
    return {name: [row[i] for row in rows] for i, name in enumerate(names)}


def latest_week_end(con) -> datetime:
    latest = con.execute("SELECT MAX(event_ts) FROM events").fetchone()[0]
    if latest is None:
        raise SystemExit("No events in this dataset, nothing to compare.")
    return latest - SETTLE


def bin_counts(values: list, edges: list) -> list[int]:
    """Accounts in each bin. The last bin holds accounts with no value."""
    present = np.array([v for v in values if v is not None and not math.isnan(v)], dtype=float)
    counts = np.bincount(np.searchsorted(edges, present, side="left"), minlength=len(edges) + 1).tolist()
    return counts + [len(values) - len(present)]


def psi(expected: list, actual: list) -> float:
    """PSI from two lists of bin counts. Half an account is added to each bin, so a rare bin that
    happens to be empty this week does not blow the number up."""
    bins = [(e + 0.5, a + 0.5) for e, a in zip(expected, actual, strict=True) if e or a]
    n_e, n_a = sum(e for e, _ in bins), sum(a for _, a in bins)
    return sum((a / n_a - e / n_e) * math.log((a / n_a) / (e / n_e)) for e, a in bins)


def build_baseline(store: FeatureStore, end: datetime = None) -> dict:
    """Everything before the latest week, so the week being checked is never part of its own baseline."""
    week = timedelta(days=WINDOW_DAYS)
    end = end or latest_week_end(store.con) - week
    values = cohort(store.con, datetime.min, end)
    n = len(values["device_accounts_7d"])
    if n < MIN_ACCOUNTS:
        raise SystemExit(f"Only {n} accounts before the latest week, too few for a baseline.")
    first = store.con.execute("SELECT MIN(signup_ts) FROM account_features").fetchone()[0]
    past_weeks = []
    while end - week * (len(past_weeks) + 1) >= first:
        until = end - week * len(past_weeks)
        past_weeks.append(cohort(store.con, until - week, until))

    features = {}
    for name in LABELS:
        edges = COUNT_EDGES.get(name)
        if edges is None:
            present = [v for v in values[name] if v is not None]
            edges = sorted({round(float(q), 4) for q in np.quantile(present, [0.2, 0.4, 0.6, 0.8])}) if present else [0.0]
        counts = bin_counts(values[name], edges)
        normal = [psi(counts, bin_counts(w[name], edges)) for w in past_weeks if len(w[name]) >= MIN_ACCOUNTS]
        features[name] = {
            "edges": edges, "counts": counts,
            "watch_at": round(max([WATCH, *(np.quantile(normal, [0.95]).tolist() if normal else [])]), 4),
            "drift_at": round(max([DRIFT, *normal]), 4),
        }
    return {"accounts": n, "past_weeks": len(past_weeks), "signups_until": end.isoformat(), "features": features}


def compare(baseline: dict, store: FeatureStore, end: datetime = None) -> dict:
    end = end or latest_week_end(store.con)
    start = end - timedelta(days=WINDOW_DAYS)
    values = cohort(store.con, start, end)
    n = len(values["device_accounts_7d"])
    report = {"from": start.isoformat(sep=" "), "to": end.isoformat(sep=" "), "accounts": n,
              "baseline_accounts": baseline["accounts"], "features": []}
    if n < MIN_ACCOUNTS:
        report["status"] = "not enough data"
        return report
    for name, base in baseline["features"].items():
        now = bin_counts(values[name], base["edges"])
        value = psi(base["counts"], now)
        report["features"].append({
            "feature": name, "psi": round(value, 4), "watch_at": base["watch_at"], "drift_at": base["drift_at"],
            "status": "drift" if value > base["drift_at"] else "watch" if value > base["watch_at"] else "stable",
            "edges": base["edges"], "baseline": [c / baseline["accounts"] for c in base["counts"]],
            "current": [c / n for c in now],
        })
    found = {f["status"] for f in report["features"]}
    report["status"] = "drift" if "drift" in found else "watch" if "watch" in found else "stable"
    return report


def _bin_names(edges: list, whole_numbers: bool) -> list[str]:
    if whole_numbers:
        lows = [None] + [math.ceil(e) for e in edges]
        highs = [math.floor(e) for e in edges] + [None]
        names = [f"{hi} or less" if lo is None else f"{lo} or more" if hi is None else str(lo) if lo == hi
                 else f"{lo} to {hi}" for lo, hi in zip(lows, highs)]
    else:
        names = [f"up to {edges[0]:g}"] + [f"{a:g} to {b:g}" for a, b in zip(edges, edges[1:])] + [f"over {edges[-1]:g}"]
    return names + ["none"]


def _headline(report: dict) -> str:
    if report["status"] == "not enough data":
        return f"Not enough data: {report['accounts']} signups this week, {MIN_ACCOUNTS} needed."
    moved = [LABELS[f["feature"]] for f in report["features"] if f["status"] == report["status"]]
    return {"stable": "Stable: no feature has moved away from the baseline.",
            "watch": "Worth watching: " + "; ".join(moved) + ".",
            "drift": "Drift found: " + "; ".join(moved) + "."}[report["status"]]


def to_markdown(report: dict) -> str:
    lines = ["# Argus weekly drift report", "", f"**{_headline(report)}**", "",
             f"{report['accounts']:,} signups from {report['from'][:16]} to {report['to'][:16]}, compared with "
             f"{report['baseline_accounts']:,} baseline accounts.", ""]
    if report["features"]:
        lines += ["| Feature | PSI | Watch above | Drift above | Status |", "|---|---|---|---|---|"]
        lines += [f"| {LABELS[f['feature']]} | {f['psi']:.3f} | {f['watch_at']:.3f} | {f['drift_at']:.3f} | {f['status']} |"
                  for f in report["features"]]
        lines += ["", EXPLAIN]
    return "\n".join(lines) + "\n"


_STYLE = """
:root{color-scheme:light dark;--bg:#fff;--text:#1d2430;--dim:#5b6472;--line:#dfe3e8;--base:#9aa5b4;--now:#2563eb;
--stable:#17713f;--watch:#8a5a00;--drift:#b42318}
@media(prefers-color-scheme:dark){:root{--bg:#12161c;--text:#e6e9ee;--dim:#a0a9b6;--line:#2b323c;--base:#66717f;
--now:#6b9bff;--stable:#5fd08f;--watch:#f0b648;--drift:#ff8a7d}}
*{box-sizing:border-box}body{margin:0 auto;padding:32px 20px 48px;max-width:860px;background:var(--bg);color:var(--text);
font:16px/1.5 system-ui,sans-serif}h1{font-size:24px;margin:0 0 8px}p{margin:0 0 12px}.dim{color:var(--dim);font-size:14px}
.stable{color:var(--stable)}.watch{color:var(--watch)}.drift{color:var(--drift)}.headline{font-weight:600}
section{border-top:1px solid var(--line);padding:20px 0 8px;margin-top:20px}
h2{font-size:17px;margin:0 0 4px}.row{display:grid;grid-template-columns:130px 1fr 110px;gap:12px;align-items:center;
font-size:14px;margin:8px 0;font-variant-numeric:tabular-nums}.bar{height:8px;margin:2px 0;border-radius:2px}
.base{background:var(--base)}.now{background:var(--now)}.key{display:inline-block;width:12px;height:8px;border-radius:2px;
margin-right:6px}@media(max-width:520px){.row{grid-template-columns:92px 1fr 92px;gap:8px;font-size:13px}}
"""


def to_html(report: dict) -> str:
    parts = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
             f"content='width=device-width,initial-scale=1'><title>Argus drift report</title><style>{_STYLE}</style></head>"
             f"<body><main><h1>Argus weekly drift report</h1>"
             f"<p class='headline {report['status'].split()[0]}'>{html.escape(_headline(report))}</p>"
             f"<p>{report['accounts']:,} signups from {report['from'][:16]} to {report['to'][:16]}, compared with "
             f"{report['baseline_accounts']:,} baseline accounts.</p>"]
    if report["features"]:
        parts.append(f"<p class='dim'><span class='key base'></span>Baseline &nbsp; <span class='key now'></span>This week"
                     f"</p><p class='dim'>{EXPLAIN}</p>")
    for f in report["features"]:
        parts.append(f"<section><h2>{html.escape(LABELS[f['feature']])}</h2><p class='dim'>PSI {f['psi']:.3f}, "
                     f"<b class='{f['status']}'>{f['status']}</b>. Watch above {f['watch_at']:.3f}, drift above "
                     f"{f['drift_at']:.3f}.</p>")
        for name, b, c in zip(_bin_names(f["edges"], f["feature"] in COUNT_EDGES), f["baseline"], f["current"]):
            if b or c:
                parts.append(f"<div class='row'><span>{name}</span><span><div class='bar base' style='width:{b:.2%}'></div>"
                             f"<div class='bar now' style='width:{c:.2%}'></div></span><span>{b:.1%} / {c:.1%}</span></div>")
        parts.append("</section>")
    return "".join(parts) + "</main></body></html>\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw-dir", default=None, help="folder with the five CSVs (default: data/raw)")
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--out", type=Path, default=Path("drift_report.html"), help=".html or .md")
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--fail-on-drift", action="store_true", help="exit with code 1 when a feature has drifted")
    args = parser.parse_args(argv)

    store = store_from_csv(args.raw_dir)
    if args.write_baseline:
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(build_baseline(store), indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.baseline}")
        return 0
    if not args.baseline.exists():
        raise SystemExit(f"No baseline at {args.baseline}. Run with --write-baseline first.")

    report = compare(json.loads(args.baseline.read_text(encoding="utf-8")), store)
    render = to_markdown if args.out.suffix == ".md" else to_html
    args.out.write_text(render(report), encoding="utf-8")
    print(to_markdown(report))
    print(f"Wrote {args.out}")
    return 1 if args.fail_on_drift and report["status"] == "drift" else 0


if __name__ == "__main__":
    sys.exit(main())
