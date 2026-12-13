"""Xbox 360 Blades - backend.

Injeta (ou remove) o CSS do estilo nas janelas do menu principal e do menu rapido do Steam, que sao
paginas separadas e que o frontend do plugin nao alcanca. Usa a porta de depuracao local do Steam
(a mesma que o CSS Loader usa).
"""
import asyncio
import base64
import hashlib
import json
import os
import ssl
import time

import aiohttp
from aiohttp import web

try:
    import decky  # type: ignore
    _HOME = decky.DECKY_USER_HOME
except Exception:  # fora do Decky (testes)
    _HOME = os.path.expanduser("~")

# copia de seguranca das configuracoes: o Steam guarda as escolhas no localStorage, que pode ser perdido (queda de energia, limpeza do cache);
# esta copia fica na pasta de configuracoes do Decky, que sobrevive a reinicios, atualizacoes e reinstalacoes do plugin
try:
    _SETTINGS_DIR = decky.DECKY_PLUGIN_SETTINGS_DIR  # type: ignore
except Exception:
    _SETTINGS_DIR = os.path.join(_HOME, ".config", "blades-dashboard")
SETTINGS_FILE = os.path.join(_SETTINGS_DIR, "settings.json")

# videos de fundo: o usuario coloca arquivos em ~/Videos/Blades e o backend os serve em http://127.0.0.1:1338/v/<arquivo>
VIDEO_DIR = os.path.join(_HOME, "Videos", "Blades")
VIDEO_PORT = 1338
VIDEO_EXT = (".mp4", ".webm", ".m4v", ".ogv", ".mov")

DEBUG = "http://127.0.0.1:8080"
TITLES = ("QuickAccess_", "MainMenu_", "notificationtoasts_")
JS = (
    "(c=>{let s=document.getElementById('x3b-skin');"
    "if(!c){if(s)s.remove();return 0}"
    "if(!s){s=document.createElement('style');s.id='x3b-skin';document.head.appendChild(s)}"
    "s.textContent=c;return 1})(%s)"
)
# remocao completa (desinstalar): tira TUDO o que o plugin colocou em qualquer janela e devolve o Steam ao original
CLEAN_JS = (
    "((purge)=>{try{"
    "try{const o=JSON.parse(localStorage.getItem('x360blades.steamNotif')||'null'),s=window.settingsStore;"
    "if(o&&s){Object.keys(o).forEach(k=>{if(k[0]==='b'){if(s.friendSettings&&typeof s.friendSettings[k]==='boolean')s.UpdateFriendSetting(k,o[k])}else s.GetClientSetting(k)[1](o[k])});"
    "localStorage.removeItem('x360blades.steamNotif')}}catch(e){}"
    "document.querySelectorAll('style[data-x3b-kb-off]').forEach(s=>{s.disabled=false;s.removeAttribute('data-x3b-kb-off')});"
    "const ids=['x3b-skin','x3b-skin-bg','x3b-frame','x3b-inset','x3b-qamstrip','x3b-guide-css','x3b-toast','x3b-toast-css','x3b-ach','x3b-ach-css','x3b-hudm','x3b-hudm-css','x3b-gametoast-css','x3b-saver-css','x3b-hud','x3b-hud-css','x3b-hud-native','x3b-notice','x3b-notice-css','x3b-ginfo','x3b-web','x3b-fog'];"
    "ids.forEach(i=>{document.querySelectorAll('#'+i).forEach(e=>e.remove())});document.querySelectorAll('.x3b-cfgbars').forEach(e=>e.remove());"
    "document.querySelectorAll('[data-x3g]').forEach(e=>{e.removeAttribute('data-x3g');"
    "['background-color','background-image','border-radius','box-shadow'].forEach(p=>e.style.removeProperty(p))});"
    "if(window.__x3bGlass){clearInterval(window.__x3bGlass);window.__x3bGlass=0}"
    "[document.documentElement,document.body].forEach(el=>{if(!el)return;[...el.classList].filter(c=>c.indexOf('x3b-')===0||c.indexOf('x3m')===0).forEach(c=>el.classList.remove(c))});"
    "try{const i=window.DFL&&window.DFL.Router.WindowStore.GamepadUIMainWindowInstance;"
    "if(i&&i.__x3bOrig){if(i.__x3bOrig.home)i.OnHomeButtonPressed=i.__x3bOrig.home;if(i.__x3bOrig.qam)i.OnQuickAccessButtonPressed=i.__x3bOrig.qam;delete i.__x3bOrig}}catch(e){}"
    # a rota da tela inicial que o plugin substituiu no Decky (senao o dashboard continua na tela depois de remover)
    "try{const rh=window.DeckyPluginLoader&&window.DeckyPluginLoader.routerHook;if(rh){const rp=rh.routerState._routePatches;"
    "for(const [path,set] of Array.from(rp.entries())){Array.from(set).forEach(f=>{if(String(f).indexOf('Xbox 360 Blades')>=0)rh.removePatch(path,f)})}}}catch(e){}"
    "try{if(window.__x3bGuideDev&&window.__x3bGuideDev.back)window.__x3bGuideDev.back()}catch(e){}"
    "if(purge){window.__x3bLoad='removido';"
    "Object.keys(window).filter(k=>k.indexOf('__x3b')===0&&k!=='__x3bLoad').forEach(k=>{try{delete window[k]}catch(e){}});"
    "try{Object.keys(localStorage).filter(k=>k!=='x360blades.steamNotif'&&(k.indexOf('x360blades')===0||k.indexOf('x3b')===0)).forEach(k=>localStorage.removeItem(k))}catch(e){}}"
    "}catch(e){}return 1})(%s)"
)
JS_WEB = (
    "(c=>{let s=document.getElementById('x3b-web');"
    "if(!c){if(s)s.remove();if(window.__x3bGlass){clearInterval(window.__x3bGlass);window.__x3bGlass=0}return 0}"
    "if(s&&s.textContent===c&&(c.indexOf('x3b-mod')<0||window.__x3bTint))return 1;"
    "if(!s){s=document.createElement('style');s.id='x3b-web';(document.head||document.documentElement).appendChild(s)}"
    "s.textContent=c;"
    # tema Moderno: o azul da Steam (fundos e textos) vira a cor de destaque; a marca /*x3b-mod:#rrggbb*/ traz a cor
    "const mm=c.match(/x3b-mod:(#[0-9a-fA-F]{6})/);if(window.__x3bTint){clearInterval(window.__x3bTint);window.__x3bTint=0}"
    "if(mm){const acc=mm[1];const rgb=t=>{const x=t.match(/rgba?\\(([^)]+)\\)/);return x?x[1].split(',').map(parseFloat):null};"
    "const blue=p=>p&&(p.length<4||p[3]>0.35)&&p[2]>140&&p[2]-p[0]>80&&p[2]>=p[1];"
    # paineis azul-escuros (cartoes e barra da loja): viram vidro escuro com um toque da cor de destaque
    "const navy=p=>p&&(p.length<4||p[3]>0.3)&&p[2]-p[0]>=12&&p[2]<=150&&p[0]*0.3+p[1]*0.59+p[2]*0.11<85;"
    "const panels=()=>{if(!document.getElementById('x3b-web'))return;document.querySelectorAll('body div,body a,body li,body section,body nav').forEach(e=>{"
    "if(e.dataset.x3p)return;const r=e.getBoundingClientRect();if(r.width<90||r.height<24)return;const cs=getComputedStyle(e);if(r.height>900){if(r.width>900&&cs.backgroundImage.indexOf('url(')<0&&navy(rgb(cs.backgroundColor))){e.dataset.x3p='1';e.style.setProperty('background','transparent','important')}return}"
    "const gr=cs.backgroundImage.indexOf('gradient')>=0?(cs.backgroundImage.match(/rgba?\\([^)]+\\)/g)||[]).map(rgb):[];if(cs.backgroundImage.indexOf('url(')>=0)return;"
    "if(navy(rgb(cs.backgroundColor))||gr.some(navy)){e.dataset.x3p='1';e.style.setProperty('background','color-mix(in srgb,'+acc+' 14%%,rgba(20,21,30,.78))','important')}})};panels();"
    "const tint=()=>{if(!document.getElementById('x3b-web'))return;document.querySelectorAll('body a,body button,body div,body span').forEach(e=>{"
    "if(e.dataset.x3t)return;const r=e.getBoundingClientRect();if(!r.width||r.height>140)return;const cs=getComputedStyle(e);"
    "const bg=rgb(cs.backgroundColor),gr=cs.backgroundImage.indexOf('gradient')>=0?rgb(cs.backgroundImage):null;"
    "if(blue(bg)||blue(gr)){e.dataset.x3t='1';e.style.setProperty('background','color-mix(in srgb,'+acc+' 66%%,#000)','important');e.style.setProperty('color','#fff','important')}"
    "else if(blue(rgb(cs.color))){e.dataset.x3t='1';e.style.setProperty('color','color-mix(in srgb,'+acc+' 55%%,#fff)','important')}})};tint();window.__x3bTint=setInterval(()=>{panels();tint()},1000)}"
    # paineis escuros e opacos da pagina viram vidro translucido (as classes da loja mudam, entao detecta pela cor e tamanho)
    "if(c.indexOf('x3b-glass')<0){if(window.__x3bGlass){clearInterval(window.__x3bGlass);window.__x3bGlass=0}return 1}"
    "if(!window.__x3bGlass){window.__x3bGlass=setInterval(()=>{if(!document.getElementById('x3b-web'))return;"
    "document.querySelectorAll('body div,body li,body section,body button,body input,body a').forEach(e=>{"
    "if(e.dataset.x3g)return;const r=e.getBoundingClientRect();if(r.width<120||r.height<28)return;"
    "const cs=getComputedStyle(e);let m=cs.backgroundColor.match(/rgba?\\(([^)]+)\\)/);let p=m?m[1].split(',').map(parseFloat):null;let a=p?(p.length>3?p[3]:1):0;"
    "if(!p||a<0.9){const gm=cs.backgroundImage.indexOf('gradient')>=0?cs.backgroundImage.match(/rgba?\\(([^)]+)\\)/):null;if(!gm||r.width<300||r.height<40)return;p=gm[1].split(',').map(parseFloat);a=p.length>3?p[3]:1;if(a<0.9)return;e.style.setProperty('background-image','none','important')}"
    "if(p[0]*0.3+p[1]*0.59+p[2]*0.11>110)return;e.dataset.x3g='1';"
    "const big=r.width>900&&r.height>420;"
    "e.style.setProperty('background-color',big?'transparent':'rgba('+p[0]+','+p[1]+','+p[2]+',.5)','important');"
    "if(!big){e.style.setProperty('border-radius','10px','important');e.style.setProperty('box-shadow','inset 0 0 0 1px rgba(255,255,255,.16)','important')}"
    "})},1000)}"
    "return 1})(%s)"
)
_applied = {}
_applied_web = {}


async def _evaluate(session, ws_url, expression):
    async with session.ws_connect(ws_url, max_msg_size=0) as ws:
        await ws.send_json({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expression, "returnByValue": True}})
        async for msg in ws:
            data = json.loads(msg.data)
            if data.get("id") == 1:
                return "exceptionDetails" not in data.get("result", {})
    return False


async def _value(session, ws_url, expression, wait=False):
    async with session.ws_connect(ws_url, max_msg_size=0) as ws:
        await ws.send_json({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expression, "returnByValue": True, "awaitPromise": wait}})
        async for msg in ws:
            data = json.loads(msg.data)
            if data.get("id") == 1:
                return data.get("result", {}).get("result", {}).get("value")
    return None


# vitrine da Loja (tema Moderno): lista publica da loja Steam; o pedido nao leva nenhum dado do usuario
STORE_URL = "https://store.steampowered.com/api/featuredcategories?cc=br&l=%s"
STORE_KEYS = ("specials", "top_sellers", "new_releases", "coming_soon")
STORE_TTL = 1800
_store = {"at": 0.0, "data": None, "lang": ""}


def _ssl_context():
    # o Python do Decky nem sempre acha os certificados sozinho; a verificacao continua ligada
    for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def _store_items(block):
    out, seen = [], set()
    for it in (block or {}).get("items", []):
        appid, name = it.get("id"), it.get("name")
        img = it.get("large_capsule_image") or it.get("header_image") or ""
        if not isinstance(appid, int) or not name or appid in seen:
            continue
        host = img.split("/")[2] if img.startswith("https://") and img.count("/") > 2 else ""
        if not (host.endswith(".steamstatic.com") or host.endswith(".akamaihd.net")):
            continue
        seen.add(appid)
        out.append({"id": appid, "name": str(name)[:120], "img": img, "off": int(it.get("discount_percent") or 0),
                    "old": int(it.get("original_price") or 0), "price": int(it.get("final_price") or 0),
                    "cur": str(it.get("currency") or "BRL")[:4]})
    return out[:10]


# video de abertura: a pessoa deixa um .webm em Downloads ou Videos e escolhe no plugin. Ele vira o
# deck_startup.webm do Steam; o que havia antes (arquivo ou atalho) e guardado e volta na opcao "como estava".
MOVIE_DIR = os.path.join(_HOME, ".local", "share", "Steam", "config", "uioverrides", "movies")
MOVIE = os.path.join(MOVIE_DIR, "deck_startup.webm")
MOVIE_BACKUP = MOVIE + ".antes-do-blades"
BOOT_STATE = os.path.join(_SETTINGS_DIR, "boot.json")
BLANK_MOVIE = "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAJnEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTbuMU6uEElTDZ1OsggEnTbuMU6uEHFO7a1OsggJR7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsirXsYMPQkBNgI1MYXZmNjIuMTIuMTAyV0GNTGF2ZjYyLjEyLjEwMkSJiEBZAAAAAAAAFlSua8quAQAAAAAAAEHXgQFzxYjkMMuGLrTle5yBACK1nIN1bmSIgQCGhVZfVlA5g4EBI+ODhAX14QDgkrCCBQC6ggMgmoECVbCEVbmBARJUw2dAgHNzoGPAgGfImkWjh0VOQ09ERVJEh41MYXZmNjIuMTIuMTAyc3PaY8CLY8WI5DDLhi605XtnyKVFo4dFTkNPREVSRIeYTGF2YzYyLjI4LjEwMiBsaWJ2cHgtdnA5Z8ihRaOIRFVSQVRJT05Eh5MwMDowMDowMC4xMDAwMDAwMDAAH0O2dUCe54EAo0CYgQAAgIJJg0IAT/Ax9gA4JBwYShgAKGH2OvpALmj/SoAAAAAbZxqa+OCw1ksFVJYKpSvVSleplK5TJbNZyBQAAAAAG2camvjgsNZLBVSWCqUr1UpXqZSuUyWzWcgUAAAAABtnGpr44LDWSwVUlgqlK9VKV6mUrlMls1nIFABnGpr44LDWSwVUlgqlK9VKV6mUrlMls1nIFAAcU7trkbuPs4EAt4r3gQHxggGt8IED"


# o video que vem com o plugin: ligado por padrao ("blades") ate a pessoa escolher outra opcao
BUNDLED_MOVIE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist", "assets", "abertura.webm")


def _boot_default():
    # primeira vez: aplica o video do Blades (com o Animation Changer instalado, quem manda no video e ele)
    if not os.path.exists(BOOT_STATE) and os.path.exists(BUNDLED_MOVIE) and not _has_animation_changer():
        _boot_apply("blades")


def _boot_files():
    found = {}
    for folder in ("Downloads", "Videos", "Vídeos"):
        base = os.path.join(_HOME, folder)
        try:
            for name in sorted(os.listdir(base)):
                path = os.path.join(base, name)
                if name.lower().endswith(".webm") and os.path.isfile(path):
                    found.setdefault(name, path)
        except OSError:
            pass
    return found


def _boot_current():
    try:
        with open(BOOT_STATE, encoding="utf-8") as f:
            return str(json.load(f).get("current", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def _has_animation_changer():
    base = os.path.join(_HOME, "homebrew", "plugins")
    try:
        names = os.listdir(base)
    except OSError:
        return False
    for name in names:
        try:
            with open(os.path.join(base, name, "plugin.json"), encoding="utf-8") as f:
                if json.load(f).get("name") == "Animation Changer":
                    return True
        except (OSError, ValueError, AttributeError):
            pass
    return False


def _boot_info():
    return json.dumps({"current": _boot_current(), "files": list(_boot_files()), "ac": _has_animation_changer()})


def _boot_apply(choice):
    active = _boot_current() != ""
    if choice == "":
        if active:
            if os.path.lexists(MOVIE):
                os.remove(MOVIE)
            if os.path.lexists(MOVIE_BACKUP):
                os.replace(MOVIE_BACKUP, MOVIE)
        os.makedirs(os.path.dirname(BOOT_STATE), exist_ok=True)
        with open(BOOT_STATE, "w", encoding="utf-8") as f:
            json.dump({"current": ""}, f)
        return
    if choice == "none":
        data = base64.b64decode(BLANK_MOVIE)
    else:
        with open(BUNDLED_MOVIE if choice == "blades" else _boot_files()[choice], "rb") as f:
            data = f.read()
    os.makedirs(MOVIE_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(BOOT_STATE), exist_ok=True)
    tmp = MOVIE + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    if not active and os.path.lexists(MOVIE):
        os.replace(MOVIE, MOVIE_BACKUP)
    # os.replace troca o proprio atalho, sem escrever no arquivo para onde ele aponta
    os.replace(tmp, MOVIE)
    with open(BOOT_STATE, "w", encoding="utf-8") as f:
        json.dump({"current": choice}, f)


class Plugin:
    async def boot_info(self) -> str:
        return _boot_info()

    async def boot_set(self, choice: str) -> str:
        try:
            _boot_apply(str(choice))
        except (OSError, KeyError) as e:
            decky.logger.error("video de abertura: %s", e)
        return _boot_info()

    async def store_featured(self, lang: str = "brazilian") -> dict:
        """Ofertas, mais vendidos, lancamentos e em breve (com capa e preco), guardados por 30 minutos."""
        lang = "english" if lang == "english" else "brazilian"
        if _store["data"] and _store["lang"] == lang and time.time() - _store["at"] < STORE_TTL:
            return _store["data"]
        try:
            timeout = aiohttp.ClientTimeout(total=12)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(STORE_URL % lang, ssl=_ssl_context()) as response:
                    raw = await response.json(content_type=None)
            cats = {k: _store_items(raw.get(k)) for k in STORE_KEYS}
            if not any(cats.values()):
                raise ValueError("lista vazia")
            _store.update(at=time.time(), lang=lang, data={"ok": True, "cats": cats})
            return _store["data"]
        except Exception:
            # sem internet: devolve a ultima lista, se houver
            return (_store["data"] if _store["lang"] == lang else None) or {"ok": False}

    async def _main(self):
        _applied.clear()
        try:
            _boot_default()
        except (OSError, KeyError) as e:
            decky.logger.error("video de abertura: %s", e)
        self._runner = None
        try:
            os.makedirs(VIDEO_DIR, exist_ok=True)
            await self._start_video_server()
        except Exception:
            pass

    async def _start_video_server(self):
        async def handler(request):
            name = os.path.basename(request.match_info["name"])
            path = os.path.join(VIDEO_DIR, name)
            if not name.lower().endswith(VIDEO_EXT) or not os.path.isfile(path):
                raise web.HTTPNotFound()
            resp = web.FileResponse(path)
            resp.headers["Access-Control-Allow-Origin"] = "*"
            return resp

        app = web.Application()
        app.router.add_get("/v/{name}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", VIDEO_PORT).start()
        self._runner = runner

    async def load_settings(self) -> str:
        """Copia das configuracoes (texto JSON) ou vazio."""
        try:
            with open(SETTINGS_FILE, encoding="utf8") as f:
                data = f.read()
            json.loads(data)
            return data
        except Exception:
            return ""

    async def save_settings(self, data: str) -> bool:
        try:
            json.loads(data)
            os.makedirs(_SETTINGS_DIR, exist_ok=True)
            tmp = SETTINGS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf8") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, SETTINGS_FILE)
            return True
        except Exception:
            return False

    async def list_videos(self) -> list:
        """Videos disponiveis em ~/Videos/Blades (so os formatos que o Steam toca)."""
        try:
            os.makedirs(VIDEO_DIR, exist_ok=True)
            return sorted(f for f in os.listdir(VIDEO_DIR) if f.lower().endswith(VIDEO_EXT) and not f.startswith("."))
        except Exception:
            return []

    async def _unload(self):
        # recarregar/atualizar: so tira o CSS das janelas (a frente reaplica); a remocao total fica em _uninstall
        # tem de ser rapido: o Decky mata o plugin se o _unload passar de 5 s
        try:
            if getattr(self, "_runner", None):
                await asyncio.wait_for(self._runner.cleanup(), 2)
        except Exception:
            pass
        for coro in (self.apply_menu_skin(""), self.apply_web_skin("")):
            try:
                await asyncio.wait_for(coro, 2)
            except Exception:
                pass

    async def _uninstall(self):
        # plugin removido: apaga todos os resquicios do tema e das configuracoes em todas as janelas do Steam
        try:
            await asyncio.wait_for(self.cleanup_all(True), 4)
        except Exception:
            pass
        try:
            if _boot_current():
                _boot_apply("")  # devolve o video que a pessoa tinha
            if os.path.exists(BOOT_STATE):
                os.remove(BOOT_STATE)
        except Exception:
            pass

    async def cleanup_all(self, purge: bool = False) -> bool:
        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(DEBUG + "/json") as response:
                    targets = await response.json()
                for target in targets:
                    ws_url = target.get("webSocketDebuggerUrl")
                    if target.get("type") != "page" or not ws_url:
                        continue
                    try:
                        await asyncio.wait_for(_evaluate(session, ws_url, CLEAN_JS % json.dumps(bool(purge))), 1.5)
                    except Exception:
                        pass
            _applied.clear()
            _applied_web.clear()
            return True
        except Exception:
            return False

    async def apply_menu_skin(self, css: str) -> bool:
        digest = hashlib.sha1(css.encode("utf-8")).hexdigest() if css else ""
        try:
            timeout = aiohttp.ClientTimeout(total=8)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(DEBUG + "/json") as response:
                    targets = await response.json()
                alive = set()
                for target in targets:
                    if not str(target.get("title", "")).startswith(TITLES):
                        continue
                    tid = target.get("id")
                    ws_url = target.get("webSocketDebuggerUrl")
                    if not tid or not ws_url:
                        continue
                    alive.add(tid)
                    if _applied.get(tid) == digest:
                        continue
                    if await _evaluate(session, ws_url, JS % json.dumps(css)):
                        _applied[tid] = digest
                for stale in [t for t in _applied if t not in alive]:
                    _applied.pop(stale, None)
            return True
        except Exception:
            return False

    async def qam_left(self) -> int:
        """Posicao horizontal atual (px CSS) da janela do menu rapido na tela (-1 se indisponivel)."""
        try:
            timeout = aiohttp.ClientTimeout(total=2)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(DEBUG + "/json") as response:
                    targets = await response.json()
                for target in targets:
                    if str(target.get("title", "")).startswith("QuickAccess_") and target.get("webSocketDebuggerUrl"):
                        # window.screenX nao acompanha a posicao real da janela; o Steam informa a real (px do dispositivo) em GetWindowRestoreDetails
                        expr = ("(async()=>{try{const r=await SteamClient.Window.GetWindowRestoreDetails();const m=/x=(-?\\d+)/.exec(String(r));"
                                "if(m)return Math.round(Number(m[1])/(window.devicePixelRatio||1))}catch(e){}return window.screenX})()")
                        value = await _value(session, target["webSocketDebuggerUrl"], expr, True)
                        return int(value) if value is not None else -1
        except Exception:
            pass
        return -1

    async def apply_web_skin(self, css: str) -> bool:
        """Recorte curvo das paginas web em tela cheia (loja, comunidade) para que fiquem encaixadas entre as blades."""
        digest = hashlib.sha1(css.encode("utf-8")).hexdigest() if css else ""
        try:
            timeout = aiohttp.ClientTimeout(total=6)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(DEBUG + "/json") as response:
                    targets = await response.json()
                alive = set()
                for target in targets:
                    url = str(target.get("url", ""))
                    if target.get("type") != "page" or not (url.startswith("https://store.steampowered.com") or url.startswith("https://steamcommunity.com") or url.startswith("https://help.steampowered.com")):
                        continue
                    tid = target.get("id")
                    ws_url = target.get("webSocketDebuggerUrl")
                    if not tid or not ws_url:
                        continue
                    alive.add(tid)
                    if await _evaluate(session, ws_url, JS_WEB % json.dumps(css)):
                        _applied_web[tid] = digest
                for stale in [t for t in _applied_web if t not in alive]:
                    _applied_web.pop(stale, None)
            return True
        except Exception:
            return False
