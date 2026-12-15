"""Build PWA manifest and icons for Self-Service Garage on Render."""
import json
from pathlib import Path
import streamlit
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'  # Streamlit serves project-root/static at /app/static/
STATIC.mkdir(parents=True, exist_ok=True)

candidates = ['Designer (лого).jpg','Designer (27).jpg', 'Designer (25).png', 'Designer (26).png']
source = next((ROOT / n for n in candidates if (ROOT / n).is_file()), None)
if source is None:
    raise SystemExit('PWA: missing image. Upload Designer (27).jpg to the repository root.')

for size in (192, 512):
    with Image.open(source) as original:
        image = ImageOps.fit(original.convert('RGB'), (size, size), method=Image.Resampling.LANCZOS)
        image.save(STATIC / f'garage-{size}.png', 'PNG')

manifest = {
    'id': '/', 'name': 'Self-Service Garage', 'short_name': 'SS Garage',
    'description': 'Сервиз за самообслужване', 'lang': 'bg',
    'start_url': '/', 'scope': '/', 'display': 'standalone',
    'background_color': '#170707', 'theme_color': '#170707',
    'icons': [
        {'src': f'/app/static/garage-{s}.png', 'sizes': f'{s}x{s}', 'type': 'image/png', 'purpose': 'any'}
        for s in (192, 512)
    ],
}
(STATIC / 'manifest.webmanifest').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

index = Path(streamlit.__file__).resolve().parent / 'static' / 'index.html'
html = index.read_text(encoding='utf-8')
marker = '<!-- self-service-garage-pwa -->'
if marker not in html:
    if '</head>' not in html:
        raise RuntimeError('Streamlit index.html has changed')
    tags = (marker + '\n'
        + '<link rel="manifest" href="/app/static/manifest.webmanifest" />\n'
        + '<meta name="theme-color" content="#170707" />\n'
        + '<link rel="apple-touch-icon" href="/app/static/garage-192.png" />\n')
    index.write_text(html.replace('</head>', tags + '</head>', 1), encoding='utf-8')
print(f'Garage PWA prepared. Icon source: {source.name}')
