from modules.device_fabric.stream_bridge import RegexScalarParser, ThresholdEpisode


def test_regex_scalar_parser_ignores_noise_and_reads_sensor_value() -> None:
    parser = RegexScalarParser(r"proximity:(?P<value>[-+]?\d+(?:\.\d+)?)")

    assert parser.parse("timestamp:123") is None
    assert parser.parse("proximity:5.000000") == 5.0


def test_threshold_episode_emits_once_until_endpoint_exits() -> None:
    episode = ThresholdEpisode(
        enter_below_or_equal=5,
        exit_above_or_equal=10,
        enter_samples=3,
        exit_samples=3,
    )

    assert [episode.observe(value) for value in (10, 20, 10, 20)] == [None] * 4
    assert [episode.observe(value) for value in (5, 5, 5)] == [None, None, "entered"]
    assert [episode.observe(value) for value in (1, 5, 1, 5)] == [None] * 4
    assert [episode.observe(value) for value in (10, 10, 10)] == [None, None, "exited"]
    assert [episode.observe(value) for value in (5, 5, 5)] == [None, None, "entered"]
