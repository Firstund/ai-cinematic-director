from cinematic_director.spans import coverage, position_spans


def test_t0_samples_are_not_gameplay_spans():
    spans = position_spans(
        [
            {"t": 0, "x": 1},
            {"t": 500, "x": 2},
            {"t": 1500, "x": 3},
            {"t": 4000, "x": 4},
        ]
    )
    assert [item["startMs"] for item in spans] == [500, 4000]
    assert spans[0]["endMs"] == 1500
    assert spans[0]["grouping"] == "inferred_gap"


def test_coverage_blocks_a_gap_and_warns_on_a_partial_section():
    spans = position_spans([{"t": 500}, {"t": 1500}, {"t": 8000}])
    assert coverage(0, 9809, spans) == "partial"
    assert coverage(500, 1500, spans) == "full"
    assert coverage(2000, 3000, spans) == "none"
    assert coverage(8000, 9000, spans) == "partial"
