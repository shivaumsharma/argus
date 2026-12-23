"""
Builds data/app.db from the stored results in data/frozen_snapshot/, for a fresh checkout or a hosted demo.

data/app.db is not in git, so without this step the dashboard opens with no clusters. The saved case
writeups are loaded as they are: no LLM is called and nothing else in data/ is touched.

Run: python -m backend.build_demo_db
"""

import json

from . import db
from .llm_investigate import build_prompt
from .snapshot import SNAPSHOT_DIR


def build(verbose: bool = True) -> dict:
    processed = SNAPSHOT_DIR / "processed"
    clusters = json.loads((processed / "clusters.json").read_text(encoding="utf-8"))
    cases = json.loads((processed / "cases.json").read_text(encoding="utf-8"))

    db.DB_PATH.unlink(missing_ok=True)
    db.write_clusters(clusters)
    by_id = {c["cluster_id"]: c for c in clusters}
    for case in cases:
        result = {k: v for k, v in case.items() if k not in ("cluster_id", "mode")}
        db.write_llm_result(case["cluster_id"], build_prompt(by_id[case["cluster_id"]]), result, case["mode"])

    counts = {"clusters": len(clusters), "flagged": sum(c["flagged"] for c in clusters), "cases": len(cases)}
    if verbose:
        print(f"Built {db.DB_PATH}: {counts}")
    return counts


if __name__ == "__main__":
    build()
