"""Build the browser-only portfolio from the same storefront, with no server credentials."""
import argparse
import base64
import json
import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[1]
web = root / "web"
out = root / "dist"
parser = argparse.ArgumentParser()
parser.add_argument("--single", type=Path, help="Also export one self-contained HTML file")
args = parser.parse_args()

out.mkdir(exist_ok=True)
(out / "assets").mkdir(exist_ok=True)
files = ["studio.js", "theme.css", "icon.svg"]
for name in files:
    shutil.copyfile(web / name, out / name)
shutil.copyfile(root / "demo/standalone.js", out / "standalone.js")
manifest = json.loads((web / "assets/manifest.json").read_text())
for group in manifest["groups"]:
    for item in group["items"]:
        name = item["name"] + ".webp"
        assert Path(name).name == name
        shutil.copyfile(web / "assets" / name, out / "assets" / name)
html = (web / "index.html").read_text()
script = '<script defer src="studio.js"></script>'
(out / "index.html").write_text(html.replace(script, '<script defer src="standalone.js"></script>'+script))
(out / "404.html").write_text('<!doctype html><meta charset="utf-8"><title>未找到页面</title><p>未找到页面。请返回上一级。</p>')

def inline(path, mime):
    return 'data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode()

if args.single:
    # Dynamically selected designs use the same in-memory image map.
    images = {p.stem: inline(p, "image/webp") for p in (out / "assets").glob("*.webp")}
    html = html.replace('icon.svg', inline(out / "icon.svg", "image/svg+xml"))
    for name in ("hero", "hero-nails"):
        html = html.replace("assets/"+name+".webp", images[name])
    html = html.replace('<link rel="stylesheet" href="theme.css">', '<style>'+(out/"theme.css").read_text()+'</style>')
    html = html.replace(script, "")
    adapter = (out / "standalone.js").read_text()
    ui = (out / "studio.js").read_text().replace("'assets/'+name+'.webp'", "inlineImages[name]")
    assert 'inlineImages[name]' in ui
    src = adapter+'\nconst inlineImages='+json.dumps(images)+';\n'+ui
    assert "</script" not in src.lower()
    args.single.write_text(html.replace("</body>", "<script>"+src+"</script></body>"))
