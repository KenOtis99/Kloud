"""Bake snapshot.json (or sample-snapshot.json if there is none) into index.html as preview.html (opens anywhere, no server needed)."""
import json
from pathlib import Path
here = Path(__file__).parent
source = here / "snapshot.json"
if not source.exists():
    source = here / "sample-snapshot.json"
snap = json.dumps(json.loads(source.read_text())).replace("<", "\\u003c")
html = (here / "index.html").read_text(encoding="utf-8")
tag = '<script id="snap" type="application/json">'
(here / "preview.html").write_text(html.replace(tag + "null", tag + snap), encoding="utf-8")
