from pathlib import Path

from cap_demo_runtime import simulator_producer


def test_producer_publishes_before_signaling_readiness(
    monkeypatch, tmp_path: Path
) -> None:
    published: list[bool] = []
    monkeypatch.setattr(
        simulator_producer,
        "_publish_initial_physical_cut",
        lambda **kwargs: published.append(kwargs["force_refresh"]),
    )
    marker = tmp_path / "producer.ready"
    monkeypatch.setattr(simulator_producer, "READY_MARKER", marker)

    simulator_producer.produce_once()

    assert published == [True]
    assert marker.is_file()
