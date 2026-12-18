"""Render a chart with Queria's browser API, keeping the definition local."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.request import urlopen

RENDERER_URL = "https://queria.io/chart-image/v1.js"


def _script(renderer: Path | None) -> str:
    if renderer is not None:
        return renderer.read_text(encoding="utf-8")
    with urlopen(RENDERER_URL, timeout=30) as response:
        if response.url != RENDERER_URL:
            raise ValueError("Unexpected redirect for the chart renderer")
        return response.read().decode("utf-8")


_RENDER = """
async raw => {
    const blob = await Promise.race([
        window.QueriaChartImage.png(JSON.parse(raw)),
        new Promise((_, reject) =>
            setTimeout(() => reject(new Error("Chart rendering timed out")), 30000))
    ]);
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(reader.error);
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.readAsDataURL(blob);
    });
}
"""


def export_png(source: Path, output: Path, renderer: Path | None = None) -> None:
    if output.suffix.lower() != ".png":
        raise ValueError("Output path must end in .png")
    if output.exists() and (source.samefile(output) or (renderer and renderer.samefile(output))):
        raise ValueError("Output would overwrite the definition or renderer")
    raw = source.read_text(encoding="utf-8")
    if not isinstance(json.loads(raw), dict):
        raise ValueError("Expected a chart definition (JSON object)")
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Install chart support: pip install 'queria[chart]' && python -m playwright install chromium"
        ) from exc

    script = _script(renderer)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                context = browser.new_context(offline=True, service_workers="block")
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.add_script_tag(content=script)
                encoded = page.evaluate(_RENDER, raw)
            finally:
                browser.close()
    except Error as exc:
        raise RuntimeError(f"Cannot render chart: {exc}") from exc

    png = base64.b64decode(encoded, validate=True)
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Renderer did not return PNG data")
    output.write_bytes(png)
