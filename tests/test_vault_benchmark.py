from scripts.vault_benchmark import report_latency


def test_nearest_rank_at_limits():
    for label, limit in (("seal", 20), ("verify", 10)):
        assert report_latency(64, label, [100] * 10 + [limit] * 190)
        assert not report_latency(64, label, [limit] * 189 + [limit + 0.0001] * 11)
