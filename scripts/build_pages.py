"""Build the static CellGate site for GitHub Pages."""

from pathlib import Path
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    html = (ROOT / "index.html").read_text()
    html = html.replace(
        '<script src="cellgate.js"></script>',
        '<script src="pages-client.js"></script>\n    <script src="cellgate.js"></script>',
    )
    (output / "index.html").write_text(html)
    for name in ("cellgate.css", "cellgate.js", "scripts/pages-client.js", "scripts/pages-worker.js"):
        shutil.copy2(ROOT / name, output / Path(name).name)
    shutil.copy2(ROOT / "docs/CellGate - Teammate Guide.pdf", output / "CellGate-Teammate-Guide.pdf")
    (output / ".nojekyll").touch()
    with ZipFile(output / "cellgate-runtime.zip", "w", ZIP_DEFLATED) as archive:
        for name in ("engine.py", "scripts/cycler_stream.py", "scripts/pages_api.py"):
            archive.write(ROOT / name, name)
        for folder in ("cells", "cells_b4", "hust"):
            for path in sorted((ROOT / "data" / folder).glob("*.json")):
                archive.write(path, path.relative_to(ROOT))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
