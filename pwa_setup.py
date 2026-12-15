"""Build PWA manifest and icons for Self-Service Garage on Render."""
import json
from pathlib import Path
import streamlit
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'  # Streamlit serves project-root/static at /app/static/
STATIC.mkdir(parents=True, exist_ok=True)

candidates = ['Designer (лого).jpg', 'Designer (27).jpg', 'Designer (25).png', 'Designer (26).png']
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

# Install reminder is injected into Streamlit's top-level HTML, not into a
# Streamlit iframe. It survives reruns and leaves the Python app unchanged.
BANNER_MARKER = '<!-- garage-install-banner-v1 -->'
BANNER = r'''<!-- garage-install-banner-v1 -->
<style>
#garage-install-banner{box-sizing:border-box;position:relative;z-index:999999;background:#251010;color:#fff;border-bottom:2px solid #e04b4b;padding:10px 16px;font:14px/1.4 system-ui,sans-serif;display:none;align-items:center;gap:12px;flex-wrap:wrap}
#garage-install-banner *{box-sizing:border-box}
#garage-install-banner .garage-install-copy{flex:1 1 210px}
#garage-install-banner strong{display:block;font-size:15px;color:#fff}
#garage-install-banner span{color:#f1dddd}
#garage-install-banner button{font:inherit;cursor:pointer;border-radius:9px;padding:9px 14px;min-height:40px}
#garage-install-now{background:#df3838;color:#fff;border:1px solid #ff7777;font-weight:700}
#garage-install-later{background:transparent;color:#fff;border:1px solid #b88b8b}
#garage-install-help{width:100%;color:#fff2d8;display:none;padding:4px 0}
#garage-install-banner button:focus-visible{outline:3px solid #ffdc77;outline-offset:2px}
@media(max-width:480px){#garage-install-banner{padding:10px;gap:8px}#garage-install-banner button{flex:1 1 auto}}
</style>
<div id="garage-install-banner" role="region" aria-label="Инсталиране на Self-Service Garage">
 <div class="garage-install-copy"><strong>📲 Инсталирайте Self-Service Garage</strong><span>Добавете икона на началния екран, за да не търсите линка всеки път.</span></div>
 <button id="garage-install-now" type="button">📥 Инсталирай</button>
 <button id="garage-install-later" type="button">По-късно</button>
 <div id="garage-install-help" role="status" aria-live="polite"></div>
</div>
<script>
(function(){
  if(window.__garageInstallBannerReady)return;
  window.__garageInstallBannerReady=true;
  var bar=document.getElementById('garage-install-banner');
  var install=document.getElementById('garage-install-now');
  var later=document.getElementById('garage-install-later');
  var help=document.getElementById('garage-install-help');
  if(!bar||!install||!later||!help)return;
  var deferred=null;
  var dismissed=false;
  function standalone(){return window.matchMedia('(display-mode: standalone)').matches||window.navigator.standalone===true;}
  function update(){bar.style.display=(!standalone()&&!dismissed)?'flex':'none';install.textContent=deferred?'📥 Инсталирай':'📲 Как да инсталирам';}
  function message(text){help.textContent=text;help.style.display='block';}
  window.addEventListener('beforeinstallprompt',function(e){e.preventDefault();deferred=e;installReady=true;update();});
  window.addEventListener('appinstalled',function(){deferred=null;dismissed=true;update();});
  window.addEventListener('pageshow',update);
  window.matchMedia('(display-mode: standalone)').addEventListener?.('change',update);
  later.addEventListener('click',function(){dismissed=true;update();});
  install.addEventListener('click',async function(){
    if(deferred){
      var promptEvent=deferred;deferred=null;update();
      try{await promptEvent.prompt();var choice=await promptEvent.userChoice;
        if(choice&&choice.outcome==='accepted'){message('Инсталацията е заявена. Отворете приложението от новата икона.');}
        else{message('Можете да инсталирате приложението и по-късно.');}
      }catch(e){message('Използвайте менюто на браузъра → Инсталиране на приложението.');}
      return;
    }
    var ua=navigator.userAgent||'';
    if(/iPad|iPhone|iPod/.test(ua)||(/Macintosh/.test(ua)&&navigator.maxTouchPoints>1)){
      message('На iPhone: отворете сайта в Safari → Споделяне → Добавяне към началния екран → Добави.');
    }else{
      message('От менюто ⋮ на Chrome/Edge изберете „Инсталиране на страницата като приложение“. Ако липсва, използвайте „Създаване на пряк път“.');
    }
  });
  update();
})();
</script>
'''
html = index.read_text(encoding='utf-8')
if BANNER_MARKER not in html:
    if '</body>' not in html:
        raise RuntimeError('Streamlit index.html has no closing body tag')
    index.write_text(html.replace('</body>', BANNER + '\n</body>', 1), encoding='utf-8')

print(f'Garage PWA prepared. Icon source: {source.name}')
