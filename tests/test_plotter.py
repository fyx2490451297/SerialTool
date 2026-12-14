import pytest

from serialtool.core.plot.parser import PlotPoint, PlotStreamParser, parse_plot_line


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (">ch1:1.2,ch2:3.4", [PlotPoint("ch1", 1.2), PlotPoint("ch2", 3.4)]),
        (
            "  > ch1 : -1.5 , ch2 : 2.5e-2  ",
            [PlotPoint("ch1", -1.5), PlotPoint("ch2", 0.025)],
        ),
        (">temp:25.6", [PlotPoint("temp", 25.6)]),
        (">temp:1700000:25.6", [PlotPoint("temp", 25.6, x=1700000.0)]),
        (">temp:25.6§C|g", [PlotPoint("temp", 25.6)]),
        (">1.2,3.4,-5.6", [PlotPoint("ch1", 1.2), PlotPoint("ch2", 3.4), PlotPoint("ch3", -5.6)]),
        (">ch1:1.0,bad:abc,ch2:2.0", [PlotPoint("ch1", 1.0), PlotPoint("ch2", 2.0)]),
        ("normal log without prefix ch1:1.2", []),
        ("> help", []),
        ("> error: timeout", []),
        (">ch1:nan,ch2:inf,ch3:-inf", []),
        (">", []),
        ("", []),
    ],
)
def test_parse_plot_line_cases(line: str, expected: list[PlotPoint]) -> None:
    assert parse_plot_line(line) == expected


def test_plot_stream_parser_reassembles_split_chunks_and_crlf() -> None:
    parser = PlotStreamParser()

    assert parser.feed(b">ch1:1.") == []
    assert parser.feed(b"25,ch2:-3") == []
    points = parser.feed(b".5\r\n>ch1:2.0\r>ch2:4.0")

    assert points == [
        PlotPoint("ch1", 1.25),
        PlotPoint("ch2", -3.5),
        PlotPoint("ch1", 2.0, frame=1),
    ]
    assert parser.flush() == [PlotPoint("ch2", 4.0, frame=2)]


def test_plot_stream_parser_decodes_multibyte_channel_names_across_chunks() -> None:
    parser = PlotStreamParser("utf-8")
    raw = ">温度:36.5\n".encode()

    assert parser.feed(raw[:2]) == []
    points = parser.feed(raw[2:])

    assert points == [PlotPoint("温度", 36.5)]


def test_plot_stream_parser_discards_oversized_unterminated_line_and_recovers() -> None:
    parser = PlotStreamParser(max_line_length=32)

    assert parser.feed(b">" + b"a" * 50) == []
    assert parser.feed(b":1.0\n>ok:42\n") == [PlotPoint("ok", 42.0)]


def test_plot_stream_parser_reset_clears_partial_buffer() -> None:
    parser = PlotStreamParser()
    assert parser.feed(b">ch1:99") == []

    parser.reset("utf-8")

    assert parser.flush() == []
    assert parser.feed(b">ch2:7\n") == [PlotPoint("ch2", 7.0)]


def test_frame_id_is_independent_of_chunking_and_missing_channels():
    raw = b">rpm:1000,iq:1\r\nlog\n\n>bad:x\n>iq:2\n>rpm:1100,iq:3\n>t:77:8"
    for size in range(1, len(raw) + 1):
        parser = PlotStreamParser()
        points = []
        for start in range(0, len(raw), size):
            points.extend(parser.feed(raw[start : start + size]))
        points.extend(parser.flush())
        assert [p.frame for p in points] == [0, 0, 1, 2, 2, 3]
        assert points[-1].x == 77
        parser.reset()
        assert parser.feed(b">a:1\n")[0].frame == 0
