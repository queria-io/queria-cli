"""CLI contract for local chart export."""

import pytest

from queria import cli


@pytest.mark.parametrize(
    ("raw", "name", "message"),
    [
        ("[]", "output.png", "JSON object"),
        ("{", "output.png", "Expecting"),
        ("{}", "input.json", "must end in .png"),
    ],
)
def test_reject_before_download(tmp_path, raw, name, message):
    source = tmp_path / "input.json"
    source.write_text(raw)
    with pytest.raises(SystemExit, match=message):
        cli.main(["chart", "image", str(source), "-o", str(tmp_path / name)])
    assert source.read_text() == raw


def test_local_renderer(tmp_path):
    pytest.importorskip("playwright.sync_api")
    source = tmp_path / "chart.json"
    source.write_text('{"title":"試験"}', encoding="utf-8")
    renderer = tmp_path / "renderer.js"
    renderer.write_text(
        """
        window.QueriaChartImage = {
            async png(definition) {
                if (navigator.onLine || definition.title !== "試験") throw Error("bad input");
                const canvas = document.createElement("canvas");
                canvas.width = 64;
                canvas.height = 32;
                return new Promise(resolve => canvas.toBlob(resolve));
            }
        };
        """,
        encoding="utf-8",
    )
    output = tmp_path / "image.png"
    args = ["chart", "image", str(source), "-o", str(output), "--renderer", str(renderer)]
    cli.main(args)
    data = output.read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert data[16:24] == bytes.fromhex("00000040 00000020")
    source.write_text("{}")
    with pytest.raises(SystemExit, match="bad input"):
        cli.main(args)
    assert output.read_bytes() == data
