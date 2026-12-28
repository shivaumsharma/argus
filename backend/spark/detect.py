"""
Runs the existing detector on Spark's features.

The grouping and the rules are the unchanged functions in backend/pipeline/. The graph input and
the rounding are the unchanged helpers in backend/streaming/detect.py. Grouping runs in one Python
process, because Louvain needs the whole graph.
"""

from pyspark.sql import DataFrame, SparkSession

from ..pipeline.clustering import dedupe_candidates, stage2_hard_clusters, stage3_soft_clusters
from ..pipeline.confounder_filter import evaluate_cluster
from ..pipeline.graph_build import build_graph, hard_signal_subgraph
from ..streaming.detect import graph_input, ring_features
from .features import build_ring_features


class _Result:
    def __init__(self, df: DataFrame):
        self.description = [(name,) for name in df.columns]
        self._df = df

    def fetchall(self):
        return [tuple(row) for row in self._df.collect()]


class _SparkConnection:
    """The small part of a DuckDB connection that graph_input() uses."""

    def __init__(self, spark: SparkSession):
        self._spark = spark

    def execute(self, sql: str) -> _Result:
        return _Result(self._spark.sql(sql))


class _RingRows:
    """Hands Spark's group features to ring_features(), in place of its own DuckDB query."""

    def __init__(self, df: DataFrame):
        self._df = df

    def execute(self, _sql: str) -> _Result:
        return _Result(self._df)


def find_groups(con) -> list:
    """Stages 1 to 3 on anything graph_input() can read."""
    G = build_graph(graph_input(con))
    return dedupe_candidates(stage2_hard_clusters(hard_signal_subgraph(G)), stage3_soft_clusters(G))


def group_rows(candidates: list) -> list[tuple]:
    return [(f"C{i + 1:04d}", user) for i, (group, _) in enumerate(candidates) for user in sorted(group)]


def detect(spark: SparkSession) -> list[dict]:
    """Groups and verdicts, in the same shape as clusters.json. Needs the views from build_account_features()."""
    candidates = find_groups(_SparkConnection(spark))
    ring_input = spark.createDataFrame(group_rows(candidates), "ring_id STRING, user_id STRING")
    features = ring_features(_RingRows(build_ring_features(spark, ring_input)))
    results = []
    for i, (group, stage) in enumerate(candidates):
        ring_id = f"C{i + 1:04d}"
        verdict = evaluate_cluster(features[ring_id])
        results.append({
            "cluster_id": ring_id, "detection_stage": stage, "members": sorted(group),
            "features": features[ring_id], "flagged": verdict["flagged"], "filter_reason": verdict["reason"],
            "organic_score": verdict["organic_score"], "suspicion_score": verdict["suspicion_score"],
        })
    return results
