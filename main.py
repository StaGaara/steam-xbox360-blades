"""Xbox 360 Blades - backend.

Injeta (ou remove) o CSS do estilo nas janelas do menu principal e do menu rapido do Steam, que sao
paginas separadas e que o frontend do plugin nao alcanca. Usa a porta de depuracao local do Steam
(a mesma que o CSS Loader usa).
"""
import tempfile
import shutil
import filecmp
import asyncio
import base64
import hashlib
import json
import math
import os
import pwd
import re
import ssl
import threading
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
# imagens de fundo: arquivos em ~/Pictures/Blades, servidos em http://127.0.0.1:1338/i/<arquivo>
IMAGE_DIR = os.path.join(_HOME, "Pictures", "Blades")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")

def _own_dir(folder):
    """Cria a pasta da pessoa; o plugin roda como root, entao ela passa a ser do dono da pasta pessoal."""
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
        owner = os.stat(_HOME)
        os.chown(folder, owner.st_uid, owner.st_gid)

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
    "try{const o=JSON.parse(localStorage.getItem('x360blades.bootMovie')||'null'),s=window.settingsStore;"
    "if(o&&s){const g=k=>s.GetClientSetting(k);if(/Xbox360Blades-/.test(g('startup_movie_local_path')[0]||'')){"
    "g('startup_movie_id')[1](o.id||'');g('startup_movie_local_path')[1](o.path||'');if(o.shuffle)g('startup_movie_shuffle')[1](true)}"
    "localStorage.removeItem('x360blades.bootMovie')}}catch(e){}"
    "document.querySelectorAll('style[data-x3b-kb-off]').forEach(s=>{s.disabled=false;s.removeAttribute('data-x3b-kb-off')});"
    "const ids=['x3b-skin','x3b-kb','x3b-skin-dlg','x3b-skin-bg','x3b-frame','x3b-inset','x3b-qamstrip','x3b-guide-css','x3b-toast','x3b-toast-css','x3b-ach','x3b-ach-fx','x3b-ach-css','x3b-hudm','x3b-hudm-css','x3b-lfx','x3b-lfx-css','x3b-gametoast-css','x3b-saver-css','x3b-hud','x3b-hud-css','x3b-hud-native','x3b-notice','x3b-notice-css','x3b-ginfo','x3b-web','x3b-fog'];"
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
    "try{Object.keys(localStorage).filter(k=>k!=='x360blades.steamNotif'&&k!=='x360blades.bootMovie'&&(k.indexOf('x360blades')===0||k.indexOf('x3b')===0)).forEach(k=>localStorage.removeItem(k))}catch(e){}}"
    "}catch(e){}return 1})(%s)"
)
# visual das paginas da loja/comunidade. Roda antes de a pagina aparecer (Page.addScriptToEvaluateOnNewDocument) e tambem na que ja estiver aberta;
# __CSS__ vira o CSS do tema ("" = tirar)
JS_WEB = r"""(c=>{
if(window!==window.top||!/^(store\.steampowered|steamcommunity|help\.steampowered)\.com$/.test(location.hostname))return 0;
const D=document,W=window,H=()=>D.documentElement;
if(W.__x3bGlass){clearInterval(W.__x3bGlass);W.__x3bGlass=0}
let s=D.getElementById('x3b-web');
if(s&&W.__x3bTint&&s.textContent===c)return 1;
if(W.__x3bWebOff)W.__x3bWebOff();
if(!c){if(s)s.remove();return 0}
const mm=c.match(/x3b-mod:(#[0-9a-fA-F]{6})/),glassOn=c.indexOf('x3b-glass')>=0,acc='var(--x3a)',fresh=D.readyState==='loading';
let cover=null,mo=null,timer=0,cost=0,iv=0;
// enquanto a pagina nova carrega so aparece o fundo da blade; a animacao mostra a pagina mesmo se algo falhar
const put=()=>{const h=H();if(!h)return false;if(!s||!s.isConnected){s=D.createElement('style');s.id='x3b-web';h.appendChild(s)}s.textContent=c;
if(mm)h.style.setProperty('--x3a',mm[1]);
if(fresh&&!cover){cover=D.createElement('style');cover.id='x3b-web-in';cover.textContent='body{opacity:0;animation:x3bwin .2s ease-out 2.2s forwards}@keyframes x3bwin{to{opacity:1}}';h.appendChild(cover)}return true};
const show=()=>{if(cover){cover.textContent='body{animation:x3bwin .16s ease-out backwards}@keyframes x3bwin{from{opacity:0}to{opacity:1}}';const k=cover;cover=null;setTimeout(()=>k.remove(),400)}};
const rgb=t=>{const x=t.match(/rgba?\(([^)]+)\)/);return x?x[1].split(',').map(parseFloat):null};
const lum=p=>p[0]*.3+p[1]*.59+p[2]*.11;
const blue=p=>p&&(p.length<4||p[3]>.35)&&p[2]>140&&p[2]-p[0]>80&&p[2]>=p[1];
const navy=p=>p&&(p.length<4||p[3]>.3)&&p[2]-p[0]>=12&&p[2]<=150&&lum(p)<85;
const set=(e,k,v)=>e.style.setProperty(k,v,'important');
// paineis azul-escuros (cartoes e barra da loja): vidro escuro com um toque da cor de destaque
const panels=()=>{D.querySelectorAll('body div,body a,body li,body section,body nav').forEach(e=>{
if(e.dataset.x3p)return;const r=e.getBoundingClientRect();if(r.width<90||r.height<24)return;const cs=getComputedStyle(e);
if(r.height>900){if(r.width>900&&cs.backgroundImage.indexOf('url(')<0&&navy(rgb(cs.backgroundColor))){e.dataset.x3p='1';set(e,'background','transparent')}return}
if(cs.backgroundImage.indexOf('url(')>=0)return;
const gr=cs.backgroundImage.indexOf('gradient')>=0?(cs.backgroundImage.match(/rgba?\([^)]+\)/g)||[]).map(rgb):[];
if(navy(rgb(cs.backgroundColor))||gr.some(navy)){e.dataset.x3p='1';const fl='color-mix(in srgb,'+acc+' 14%,rgba(20,21,30,.78))';set(e,'background',r.width>=innerWidth*.97&&r.height<90?'var(--x3bar,'+fl+')':fl)}})};
// o azul da Steam (fundos e textos) vira a cor de destaque
const tint=()=>{D.querySelectorAll('body a,body button,body div,body span').forEach(e=>{
if(e.dataset.x3t)return;const r=e.getBoundingClientRect();if(!r.width||r.height>140)return;const cs=getComputedStyle(e);
const bg=rgb(cs.backgroundColor),gr=cs.backgroundImage.indexOf('gradient')>=0?rgb(cs.backgroundImage):null;
if(blue(bg)||blue(gr)){e.dataset.x3t='1';set(e,'background','color-mix(in srgb,'+acc+' 66%,#000)');set(e,'color','#fff')}
else if(blue(rgb(cs.color))){e.dataset.x3t='1';set(e,'color','color-mix(in srgb,'+acc+' 55%,#fff)')}})};
// paineis escuros e opacos viram vidro translucido (as classes da loja mudam, entao detecta pela cor e tamanho)
const glass=()=>{D.querySelectorAll('body div,body li,body section,body button,body input,body a').forEach(e=>{
if(e.dataset.x3g)return;const r=e.getBoundingClientRect();if(r.width<120||r.height<28)return;
const cs=getComputedStyle(e);let p=rgb(cs.backgroundColor),a=p?(p.length>3?p[3]:1):0;
if(!p||a<.9){const g=cs.backgroundImage.indexOf('gradient')>=0?rgb(cs.backgroundImage):null;if(!g||r.width<300||r.height<40)return;p=g;a=p.length>3?p[3]:1;if(a<.9)return;set(e,'background-image','none')}
if(lum(p)>110)return;e.dataset.x3g='1';const big=r.width>900&&r.height>420;
set(e,'background-color',big?'transparent':'rgba('+p[0]+','+p[1]+','+p[2]+',.5)');
if(!big){set(e,'border-radius','10px');set(e,'box-shadow','inset 0 0 0 1px rgba(255,255,255,.16)')}})};
const pass=()=>{timer=0;if(D.hidden||!D.body||!s||!s.isConnected)return;const t=performance.now();try{if(mm){panels();tint()}if(glassOn)glass()}catch(e){}cost=performance.now()-t;
if(cover&&(D.readyState!=='loading'||D.body.getElementsByTagName('*').length>250))show()};
// itens novos sao pintados logo que chegam; a espera cresce com o peso da pagina para nao gastar processador
const soon=()=>{if(!timer)timer=setTimeout(pass,Math.min(1000,Math.max(60,cost*8)))};
const start=()=>{put();mo=new MutationObserver(soon);mo.observe(H(),{childList:true,subtree:true});if(D.readyState!=='loading')pass();else D.addEventListener('DOMContentLoaded',pass,{once:true})};
let wait=null;
if(H())start();else{wait=new MutationObserver(()=>{if(H()){wait.disconnect();wait=null;start()}});wait.observe(D,{childList:true})}
D.addEventListener('visibilitychange',soon);
iv=W.__x3bTint=setInterval(pass,1000);
W.__x3bWebOff=()=>{clearInterval(iv);clearTimeout(timer);if(mo)mo.disconnect();if(wait)wait.disconnect();D.removeEventListener('visibilitychange',soon);const k=D.getElementById('x3b-web-in');if(k)k.remove();cover=null;W.__x3bTint=0;W.__x3bWebOff=null;
D.querySelectorAll('[data-x3p],[data-x3t],[data-x3g]').forEach(e=>{['background','background-color','background-image','color','border-radius','box-shadow'].forEach(p=>{if(e.style.getPropertyPriority(p)||p==='background')e.style.removeProperty(p)});delete e.dataset.x3p;delete e.dataset.x3t;delete e.dataset.x3g})};
return 1})(__CSS__)"""
WEB_HOSTS = ("https://store.steampowered.com", "https://steamcommunity.com", "https://help.steampowered.com")


class WebSkin:
    """Fica ligado ao navegador da Steam e recebe um aviso quando uma pagina da loja/comunidade abre, em vez de procurar de tempos em tempos."""

    def __init__(self):
        self.css = ""
        self.task = None
        self.ws = None
        self.n = 0
        self.wait = {}      # id do pedido -> (tipo, alvo)
        self.sessions = {}  # alvo -> [sessao, id do script de pagina nova]

    def js(self):
        return JS_WEB.replace("__CSS__", json.dumps(self.css))

    async def send(self, method, params=None, session=None, kind=None, target=None):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        if kind:
            self.wait[self.n] = (kind, target)
        await self.ws.send_json(msg)

    async def dress(self, target):
        """Aplica o CSS atual na pagina aberta e em todas as que vierem depois nela."""
        sid, script = self.sessions[target]
        if script:
            self.sessions[target][1] = None
            await self.send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": script}, sid)
        if self.css:
            await self.send("Page.addScriptToEvaluateOnNewDocument", {"source": self.js()}, sid, "script", target)
        await self.send("Runtime.evaluate", {"expression": self.js()}, sid)

    async def seen(self, info):
        target = info.get("targetId")
        if info.get("type") != "page" or target in self.sessions or not str(info.get("url", "")).startswith(WEB_HOSTS):
            return
        if any(k == "attach" and t == target for k, t in self.wait.values()):
            return
        await self.send("Target.attachToTarget", {"targetId": target, "flatten": True}, None, "attach", target)

    async def handle(self, data):
        if "id" in data:
            kind, target = self.wait.pop(data["id"], (None, None))
            result = data.get("result") or {}
            if kind == "attach" and result.get("sessionId"):
                self.sessions[target] = [result["sessionId"], None]
                await self.send("Page.enable", None, result["sessionId"])
                await self.dress(target)
            elif kind == "script" and target in self.sessions:
                self.sessions[target][1] = result.get("identifier")
            return
        method, params = data.get("method"), data.get("params") or {}
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            await self.seen(params.get("targetInfo") or {})
        elif method == "Target.targetDestroyed":
            self.sessions.pop(params.get("targetId"), None)
        elif method == "Target.detachedFromTarget":
            for t in [t for t, v in self.sessions.items() if v[0] == params.get("sessionId")]:
                self.sessions.pop(t, None)

    async def run(self):
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(DEBUG + "/json/version", timeout=aiohttp.ClientTimeout(total=5)) as response:
                        url = (await response.json(content_type=None))["webSocketDebuggerUrl"]
                    async with session.ws_connect(url, max_msg_size=0) as ws:
                        self.ws, self.wait, self.sessions = ws, {}, {}
                        await self.send("Target.setDiscoverTargets", {"discover": True})
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                await self.handle(json.loads(msg.data))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                decky.logger.info("loja: ligacao refeita (%s)", type(e).__name__)
            finally:
                self.ws = None
            await asyncio.sleep(2)

    async def apply(self, css):
        changed, self.css = css != self.css, css
        if css and (self.task is None or self.task.done()):
            self.task = asyncio.get_event_loop().create_task(self.run())
        elif changed and self.ws is not None:
            for target in list(self.sessions):
                await self.dress(target)


_web = WebSkin()
_applied = {}

# ---------- luzes RGB dos analogicos (ROG Ally, Ally X, Xbox Ally) ----------
# O kernel expoe os aneis em /sys/class/leds, mas corta cada valor em 255 e so sobra o azul; por isso a cor vai direto pelo HID.
# O InputPlumber deixa esse hidraw sem permissao para usuarios comuns: o plugin precisa da flag "root" no plugin.json. O processo passa
# a rodar como o usuario normal logo na carga e so volta a ser root pelo instante de abrir o aparelho.
RGB_FILE = os.path.join(_SETTINGS_DIR, "rgb.json")
RGB_HW_MODE = {"solid": 0x00, "breathing": 0x01, "colorcycle": 0x02, "rainbow": 0x03}
def _led(color):
    """Cor de tela para LED: sem desfazer a curva do sRGB ela sai desbotada; o canal mais forte vai ao maximo."""
    v = [(int(color[i:i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)]
    top = max(v)
    return tuple(round(255 * x / top) for x in v) if top else (255, 255, 255)  # preto nao existe em LED: vira branco


# os mesmos degrades do tema Moderno (M_GRAD em index.js)
RGB_THEMES = {name: tuple(map(_led, colors)) for name, colors in {
    "nebula": ("#4d55ea", "#bd2780"),
    "galaxy": ("#4a2fd6", "#d12fb0"),
    "synth": ("#e81cc4", "#ff7a18"),
    "cyber": ("#ff2a8b", "#00d9ff"),
    "aurora": ("#12d18e", "#7a3cff"),
    "ocean": ("#00c6ff", "#2447e0"),
    "sunset": ("#ff7e29", "#e8247a"),
    "lava": ("#ff1f2f", "#ff9d00"),
    "ember": ("#d8002c", "#5a0f9c"),
    "emerald": ("#2fd66b", "#0a8fa8"),
    "frost": ("#35d6f5", "#8f7bff"),
    "candy": ("#ff6fcf", "#6fa8ff"),
}.items()}
RGB_SOFT = ("strobe", "comet", "flash", "fire", "xbox") + tuple(RGB_THEMES)
RGB_EFFECTS = tuple(RGB_HW_MODE) + RGB_SOFT
RGB_SIDES = {"all": (1, 2, 3, 4), "left": (1, 2), "right": (3, 4)}
RGB_FPS = 15
# avisos nas luzes: quanto dura cada um (s) e a ordem de importancia (um aviso nao corta outro mais importante)
RGB_EVENTS = {"friend": (1.8, 0), "download": (2.8, 1), "ach": (4.6, 2), "rare": (6.0, 3), "battery": (4.0, 4)}

_ROOT = os.geteuid() == 0
if _ROOT:
    _owner = pwd.getpwuid(os.stat(_HOME).st_uid)
    os.initgroups(_owner.pw_name, _owner.pw_gid)
    os.setegid(_owner.pw_gid)
    os.seteuid(_owner.pw_uid)


def _open_as_root(path):
    if not _ROOT:
        return os.open(path, os.O_RDWR | os.O_CLOEXEC)
    user = os.geteuid()
    os.seteuid(0)
    try:
        return os.open(path, os.O_RDWR | os.O_CLOEXEC)
    finally:
        os.seteuid(user)


def _clamp8(v):
    return max(0, min(255, round(v)))


def _find_rgb_node():
    """hidraw da ASUS cujo descritor tem a pagina 0xFF31 e o relatorio 0x5D (Aura)."""
    base = "/sys/class/hidraw"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for name in names:
        try:
            with open(os.path.join(base, name, "device", "uevent"), encoding="utf8") as f:
                if ":00000B05:" not in f.read().upper():
                    continue
            with open(os.path.join(base, name, "device", "report_descriptor"), "rb") as f:
                desc = f.read()
        except OSError:
            continue
        if b"\x06\x31\xff" in desc and b"\x85\x5d" in desc:
            return "/dev/" + name
    return None


def _blend(palette, pos):
    """Cor na posicao pos (0 a 1, circular) da paleta, com passagem suave."""
    pos = pos % 1 * len(palette)
    i = int(pos)
    k = pos - i
    k = k * k * (3 - 2 * k)
    a, b = palette[i % len(palette)], palette[(i + 1) % len(palette)]
    return tuple(x + (y - x) * k for x, y in zip(a, b))


def _waves(t, *freqs):
    """Oscilacao de 0 a 1 que nao parece repetir: soma de senos de ritmos sem relacao entre si."""
    return 0.5 + sum(math.sin(t * f) for f in freqs) / (2 * len(freqs))


def _packet(*values):
    return bytes(values) + bytes(64 - len(values))


class RgbLeds:
    def __init__(self):
        self.fd = None
        self.mode = None
        self.reason = "none"
        self.task = None
        self.watch = None
        self.cfg = {"enabled": False, "r": 0, "g": 120, "b": 255, "brightness": 80, "effect": "solid", "speed": 50, "zone": "all",
                    "sync": False, "colors": ["#46d62c"]}  # Sync RGB: as cores do tema em uso, enviadas pelo painel
        self.tint = None
        self.event = None  # aviso em curso: (tipo, cores, inicio)

    def load(self):
        try:
            with open(RGB_FILE, encoding="utf8") as f:
                self.update(json.load(f))
            return True
        except (OSError, ValueError):
            return False

    def save(self):
        try:
            os.makedirs(_SETTINGS_DIR, exist_ok=True)
            with open(RGB_FILE + ".tmp", "w", encoding="utf8") as f:
                json.dump(self.cfg, f)
            os.replace(RGB_FILE + ".tmp", RGB_FILE)
        except OSError as e:
            decky.logger.warning("rgb: nao salvou: %s", e)

    def update(self, new):
        c = self.cfg
        if new.get("enabled") is not None:
            c["enabled"] = bool(new["enabled"])
        for key, top in (("r", 255), ("g", 255), ("b", 255), ("brightness", 100), ("speed", 100)):
            if new.get(key) is not None:
                c[key] = max(0, min(top, int(new[key])))
        if new.get("sync") is not None:
            c["sync"] = bool(new["sync"])
        colors = new.get("colors")
        if isinstance(colors, list) and 0 < len(colors) < 3 and all(isinstance(x, str) and re.fullmatch("#[0-9a-fA-F]{6}", x) for x in colors):
            c["colors"] = colors
        if new.get("effect") in RGB_EFFECTS:
            c["effect"] = new["effect"]
        if new.get("zone") in RGB_SIDES:
            c["zone"] = new["zone"]

    def state(self):
        return {"available": self.open(), "reason": self.reason, **self.cfg}

    def open(self):
        if self.fd is not None:
            return True
        node = _find_rgb_node()
        if not node:
            self.reason = "none"
            return False
        try:
            self.fd = _open_as_root(node)
        except OSError as e:
            self.reason = "permission" if isinstance(e, PermissionError) else "error"
            return False
        self.reason = "ok"
        self.mode = None
        return True

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd = None

    def write(self, packets):
        for attempt in (0, 1):  # depois de suspender o aparelho reaparece: reabre uma vez
            if not self.open():
                return False
            try:
                for p in packets:
                    os.write(self.fd, p)
                return True
            except OSError as e:
                self.reason = "error"
                self.close()
                if attempt:
                    decky.logger.warning("rgb: falha ao escrever: %s", e)
        return False

    def zones(self, colors, mode=0x00, speed=0x00):
        return [_packet(0x5D, 0xB3, z, mode, *(colors.get(z) or (0, 0, 0)), speed) for z in RGB_SIDES["all"]]

    def begin(self, level, packets):
        """Troca de modo: energia, aperto de mao do firmware, brilho, zonas e gravacao."""
        return self.write([_packet(0x5A, 0xD1, 0x09, 0x01, 0x02), _packet(0x5D, *b"ASUS Tech.Inc."),
                           _packet(0x5A, 0xBA, 0xC5, 0xC4, level), *packets, _packet(0x5D, 0xB5), _packet(0x5D, 0xB4)])

    def scaled(self, k=1.0, color=None):
        k *= self.cfg["brightness"] / 100
        return tuple(_clamp8(c * k) for c in color or (self.cfg["r"], self.cfg["g"], self.cfg["b"]))

    def apply(self, force=False):
        if self.task:
            self.task.cancel()
            self.task = None
        if force:
            self.mode = None
        self.event = None
        c = self.cfg
        sides = RGB_SIDES[c["zone"]]
        if not c["enabled"]:
            self.mode = None
            return self.begin(0, self.zones({}))
        if c["sync"] or c["effect"] in RGB_SOFT:
            self.mode = None
            ok = self.begin(3, self.zones({}))
            if ok:
                self.task = asyncio.get_running_loop().create_task(self.animate())
            return ok
        if c["effect"] == "solid":
            packets = self.zones({z: self.scaled() for z in sides})
            if self.mode == "solid":
                return self.write([*packets, _packet(0x5D, 0xB5)])
            ok = self.begin(3, packets)
        else:
            level = 0 if c["brightness"] == 0 else 1 if c["brightness"] <= 33 else 2 if c["brightness"] <= 66 else 3
            speed = 0xE1 if c["speed"] < 34 else 0xEB if c["speed"] < 67 else 0xF5
            packets = [_packet(0x5D, 0xB3, z, RGB_HW_MODE[c["effect"]], c["r"], c["g"], c["b"], speed) if z in sides
                       else _packet(0x5D, 0xB3, z) for z in RGB_SIDES["all"]]
            ok = self.begin(level, packets)
        self.mode = c["effect"] if ok else None
        return ok

    def drift(self, t, pace, sides, palette):
        """Degrade que passeia devagar: cada anel mostra as duas cores, um espelho do outro, com um brilho que respira de leve."""
        pos = t * (0.03 + 0.17 * pace)
        return {z: self.scaled(1 - 0.3 * _waves(t * (0.5 + pace) + i * 2.1, 1.0, 1.73), _blend(palette, pos + (0.5 if z in (2, 3) else 0)))
                for i, z in enumerate(sides)}

    def frame(self, t):
        c = self.cfg
        sides = RGB_SIDES[c["zone"]]
        pace = c["speed"] / 100
        if c["sync"]:
            goal = [_led(x) for x in (c["colors"][0], c["colors"][-1])]
            # troca de cor do tema: chega na nova em cerca de um segundo, sem corte
            self.tint = [tuple(a + (b - a) * 0.2 for a, b in zip(x, y)) for x, y in zip(self.tint or goal, goal)]
            return self.drift(t, pace, sides, self.tint)
        if c["effect"] == "strobe":  # no maximo 3 piscadas por segundo (limite seguro para fotossensibilidade)
            on = (t * (1 + 2 * pace)) % 1 < 0.5
            return {z: self.scaled(1.0 if on else 0.0) for z in sides}
        if c["effect"] == "flash":
            return {z: self.scaled((1 - (t * (0.4 + 0.8 * pace)) % 1) ** 2) for z in sides}
        if c["effect"] in RGB_THEMES:
            return self.drift(t, pace, sides, RGB_THEMES[c["effect"]])
        if c["effect"] == "fire":
            out = {}
            for i, z in enumerate(sides):
                heat = _waves(t * (2 + 4 * pace) + i * 7.3, 1.0, 2.31, 3.77)
                out[z] = self.scaled(0.35 + 0.65 * heat, (255, 15 + 75 * heat, 0))
            return out
        if c["effect"] == "xbox":  # anel de luz do 360: os quadrantes acendem em volta, ficam todos acesos e recomecam
            step = (t * (0.18 + 0.32 * pace)) % 1 * 10
            return {z: self.scaled(0.08 + 0.92 * max(0.0, min(1.0, step - i * 4 / len(sides), 10 - step)), (20, 255, 0)) for i, z in enumerate(sides)}
        pos = (t * (0.5 + 1.5 * pace)) % 1 * len(sides)
        return {z: self.scaled(max(0.0, 1 - ((pos - i) % len(sides)) / 1.6)) for i, z in enumerate(sides)}

    def soft(self):
        """A luz escolhida e desenhada quadro a quadro aqui (as outras, o proprio aparelho anima)."""
        return self.cfg["sync"] or self.cfg["effect"] in RGB_SOFT

    def react(self, kind, colors):
        """Aviso nas luzes (conquista, amigo...): toca uma vez e volta ao que estava. Com as luzes desligadas nada acontece."""
        c = self.cfg
        if kind not in RGB_EVENTS or not c["enabled"] or not c["brightness"]:
            return False
        now = time.monotonic()
        if self.event and now - self.event[2] < RGB_EVENTS[self.event[0]][0] and RGB_EVENTS[self.event[0]][1] >= RGB_EVENTS[kind][1]:
            return False
        tones = [_led(x) for x in colors or () if isinstance(x, str) and re.fullmatch("#[0-9a-fA-F]{6}", x)][:2] or [(20, 255, 0)]
        if not self.task or self.task.done():
            if self.mode != "solid" and not self.begin(3, self.zones({})):
                return False
            self.mode = None
            self.event = (kind, tones, now)
            self.task = asyncio.get_running_loop().create_task(self.animate())
        self.event = (kind, tones, now)
        return True

    def event_frame(self, kind, tones, t):
        """Cor de cada zona no instante t do aviso. Tudo sobe e desce devagar, no maximo 2 vezes por segundo (seguro para fotossensiveis)."""
        sides = RGB_SIDES[self.cfg["zone"]]
        a, b = tones[0], tones[-1]
        n = len(sides)
        if kind == "battery":  # vermelho que respira
            return {z: self.scaled(math.sin(math.pi * t) ** 2, (255, 0, 0)) for z in sides}
        if kind == "friend":  # um pulso so
            return {z: self.scaled(math.sin(math.pi * min(1.0, t / 1.8)) ** 2, a) for z in sides}
        if kind == "download":  # as zonas enchem uma a uma e o anel todo pulsa
            tail = 0.65 + 0.35 * math.cos(2 * math.pi * max(0.0, t - 1.4))
            return {z: self.scaled(max(0.0, min(1.0, t * n / 1.2 - i)) * tail, _blend(tones, i / n)) for i, z in enumerate(sides)}
        spin = 3.6 if kind == "rare" else 2.6
        if t < spin:  # o anel gira, cada vez mais rapido, e vai se enchendo de luz
            pos = (0.9 * t + 0.28 * t * t) * n / 2
            floor = 0.55 * (t / spin) ** 2
            return {z: self.scaled(max(floor, 1 - min((pos - i) % n, (i - pos) % n) / 1.2), _blend(tones, i / n + t * 0.2)) for i, z in enumerate(sides)}
        k = 0.5 + 0.5 * math.cos(2 * math.pi * (t - spin) * (1.5 if kind == "rare" else 1))
        if kind == "rare":  # brilhos brancos, um lado de cada vez
            return {z: self.scaled(1.0, tuple(x + (255 - x) * 0.85 * (k if i % 2 else 1 - k) for x in (a, b)[i % 2])) for i, z in enumerate(sides)}
        return {z: self.scaled(0.55 + 0.45 * k, _blend(tones, i / n)) for i, z in enumerate(sides)}

    def blended(self, t):
        """Quadro com o aviso por cima da luz normal, entrando e saindo sem corte."""
        if not self.event:
            return self.frame(t)
        kind, tones, since = self.event
        at, total = time.monotonic() - since, RGB_EVENTS[kind][0]
        if at >= total:
            self.event = None
            return self.frame(t) if self.soft() else None
        base = self.frame(t) if self.soft() else {z: self.scaled() for z in RGB_SIDES[self.cfg["zone"]]}
        k = max(0.0, min(1.0, at / 0.25, (total - at) / 0.6))
        return {z: tuple(_clamp8(x + (y - x) * k) for x, y in zip(base.get(z, (0, 0, 0)), c)) for z, c in self.event_frame(kind, tones, at).items()}

    async def animate(self):
        start, last = time.monotonic(), None
        while True:
            colors = self.blended(time.monotonic() - start)
            if colors is None:  # acabou o aviso e a luz normal e do proprio aparelho: devolve a ela
                self.task = None
                self.apply(force=True)
                return
            packets = self.zones(colors)
            if packets != last and not self.write([*packets, _packet(0x5D, 0xB5)]):
                return
            last = packets
            await asyncio.sleep(1 / RGB_FPS)

    async def watch_resume(self):
        """O firmware esquece a cor ao suspender; a diferenca entre os dois relogios cresce exatamente nesse caso."""
        asleep = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
        while True:
            await asyncio.sleep(3)
            now = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
            if now - asleep > 1:
                asleep = now
                self.close()
                self.apply(force=True)

    def start(self):
        if self.load():
            self.apply(force=True)
        self.watch = asyncio.get_running_loop().create_task(self.watch_resume())

    def stop(self):
        for task in (self.task, self.watch):
            if task:
                task.cancel()
        self.task = self.watch = None
        self.close()


_rgb = RgbLeds()


# videos de abertura (um por tema): o Steam lista os que estao nesta pasta em Configuracoes > Personalizacao > Video de Inicializacao
BOOT_SRC = os.path.join(os.path.dirname(os.path.realpath(__file__)), "dist", "assets", "boot")
BOOT_FILES = ("Xbox360Blades-Classico.webm", "Xbox360Blades-Mica.webm", "Xbox360Blades-Moderno.webm")
STEAM_DIR = os.path.join(_HOME, ".local", "share", "Steam")
BOOT_DIR = os.path.join(STEAM_DIR, "config", "uioverrides", "movies")

def _boot_copy():
    """Copia so o que falta ou mudou. O plugin roda como root: os arquivos ficam do dono da pasta do Steam."""
    owner = os.stat(STEAM_DIR)
    parts = [os.path.dirname(BOOT_DIR), BOOT_DIR]
    for folder in parts:
        if not os.path.isdir(folder):
            os.mkdir(folder)
            os.chown(folder, owner.st_uid, owner.st_gid)
    for name in BOOT_FILES:
        src, dst = os.path.join(BOOT_SRC, name), os.path.join(BOOT_DIR, name)
        if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
            continue
        fd, tmp = tempfile.mkstemp(prefix=".x3b-", dir=BOOT_DIR)
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as data:
                shutil.copyfileobj(data, out)
                os.fchmod(out.fileno(), 0o644)
                os.fchown(out.fileno(), owner.st_uid, owner.st_gid)
            os.replace(tmp, dst)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    return True

def _boot_remove():
    for name in BOOT_FILES:
        for path in (name, name.replace(".webm", ".jpg")):
            try:
                os.unlink(os.path.join(BOOT_DIR, path))
            except OSError:
                pass


def _calm_reader():
    """Ao parar um plugin, o Decky fecha o canal e a rotina que o escuta passa a ler o fim dele em um laco sem pausa. As vezes o laco
    comeca antes do aviso de encerrar, que entao nunca e atendido (nem o _unload roda). Canal terminado nao traz mais nada: a segunda
    leitura fica parada e deixa o resto do processo trabalhar. Vale so para o processo deste plugin."""
    original = asyncio.StreamReader.readuntil

    async def readuntil(self, *args, **kwargs):
        if self.at_eof():
            if getattr(self, "_x3b_ended", False):
                await asyncio.Event().wait()
            self._x3b_ended = True
        return await original(self, *args, **kwargs)
    asyncio.StreamReader.readuntil = readuntil


_calm_reader()


def _apart(job, limit):
    """Faz a limpeza de saida em outra thread, com loop proprio, e espera por ela sem devolver a vez ao loop do Decky:
    ao parar um plugin, o Decky fecha o canal e a rotina que o escuta passa a girar sem pausa; nenhum "await" daqui voltaria
    antes de o processo ser morto (5 s), e o _uninstall nem chegava a ser chamado."""
    async def limited():
        await asyncio.wait_for(job(), limit)

    def run():
        try:
            asyncio.run(limited())
        except Exception as e:
            decky.logger.warning("saida: %s", type(e).__name__)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(limit + 0.4)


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
# sem "cc" a propria loja usa o pais da conexao: precos e moeda certos em qualquer lugar
STORE_URL = "https://store.steampowered.com/api/featuredcategories?l=%s"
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
                    "cur": str(it.get("currency") or "")[:4]})
    return out[:10]


# porcentagem mundial das conquistas, guardada em disco por uma semana (muda muito devagar)
PCT_URL = "https://api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/?gameid=%d"
PCT_FILE = os.path.join(_SETTINGS_DIR, "achievements.json")
PCT_TTL = 7 * 86400
_pct = {"data": None}


async def _global_pct(appids):
    if _pct["data"] is None:
        try:
            with open(PCT_FILE, encoding="utf8") as f:
                _pct["data"] = json.load(f)
        except (OSError, ValueError):
            _pct["data"] = {}
        if not isinstance(_pct["data"], dict):
            _pct["data"] = {}
    data, now, gate = _pct["data"], time.time(), asyncio.Semaphore(6)

    async def one(session, appid):
        async with gate:
            try:
                async with session.get(PCT_URL % appid, ssl=ctx) as response:
                    if response.status == 200:
                        raw = await response.json(content_type=None)
                        rows = (raw.get("achievementpercentages") or {}).get("achievements") or []
                        data[str(appid)] = {"at": now, "pct": {str(x["name"]): round(float(x["percent"]), 1) for x in rows}}
                    elif response.status in (400, 403, 404):  # jogo sem conquistas publicas: nao pergunta de novo tao cedo
                        data[str(appid)] = {"at": now, "pct": {}}
            except Exception:
                pass  # sem internet: fica o que ja havia

    need = [a for a in appids if now - (data.get(str(a)) or {}).get("at", 0) > PCT_TTL]
    if need:
        ctx = _ssl_context()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            await asyncio.gather(*(one(session, a) for a in need))
        try:
            os.makedirs(_SETTINGS_DIR, exist_ok=True)
            with open(PCT_FILE + ".tmp", "w", encoding="utf8") as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(PCT_FILE + ".tmp", PCT_FILE)
        except OSError:
            pass
    return {str(a): data[str(a)]["pct"] for a in appids if str(a) in data}


class Plugin:
    async def store_featured(self, lang: str = "brazilian") -> dict:
        """Ofertas, mais vendidos, lancamentos e em breve (com capa e preco), guardados por 30 minutos."""
        lang = lang if lang in ("english", "spanish", "latam") else "brazilian"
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
        self._runner = None
        try:
            _own_dir(VIDEO_DIR)
            _own_dir(IMAGE_DIR)
            await self._start_video_server()
        except Exception:
            pass
        try:
            _rgb.start()
        except Exception as e:
            decky.logger.warning("rgb: %s", e)

    async def _start_video_server(self):
        async def handler(request):
            image = request.path.startswith("/i/")
            name = os.path.basename(request.match_info["name"])
            path = os.path.join(IMAGE_DIR if image else VIDEO_DIR, name)
            if not name.lower().endswith(IMAGE_EXT if image else VIDEO_EXT) or not os.path.isfile(path):
                raise web.HTTPNotFound()
            resp = web.FileResponse(path)
            resp.headers["Access-Control-Allow-Origin"] = "*"
            return resp

        app = web.Application()
        app.router.add_get("/v/{name}", handler)
        app.router.add_get("/i/{name}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", VIDEO_PORT).start()
        self._runner = runner

    # modo jogo (gamescope) ou modo desktop
    async def boot_videos(self) -> bool:
        """Deixa os videos de abertura dos temas na pasta de videos locais do Steam."""
        try:
            return await asyncio.to_thread(_boot_copy)
        except Exception as e:
            decky.logger.warning("abertura: %s", e)
            return False

    async def game_mode(self) -> bool:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open("/proc/" + pid + "/comm") as f:
                        if f.read().startswith("gamescope"):
                            return True
                except OSError:
                    pass
        return False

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
            _own_dir(VIDEO_DIR)
            return sorted(f for f in os.listdir(VIDEO_DIR) if f.lower().endswith(VIDEO_EXT) and not f.startswith("."))
        except Exception:
            return []

    async def list_images(self) -> list:
        """Imagens disponiveis em ~/Pictures/Blades."""
        try:
            _own_dir(IMAGE_DIR)
            return sorted(f for f in os.listdir(IMAGE_DIR) if f.lower().endswith(IMAGE_EXT) and not f.startswith("."))
        except Exception:
            return []

    async def _unload(self):
        # recarregar/atualizar: so tira o CSS das janelas (a frente reaplica); a remocao total fica em _uninstall
        # o servidor de videos e a ligacao com a loja caem sozinhos com o processo
        _rgb.stop()
        _apart(lambda: asyncio.gather(self.apply_menu_skin(""), self.undress_web(), return_exceptions=True), 1.5)

    async def _uninstall(self):
        # plugin removido: apaga todos os resquicios do tema e das configuracoes em todas as janelas do Steam
        _apart(lambda: self.cleanup_all(True), 2.5)
        _boot_remove()

    async def undress_web(self):
        """Tira o visual das paginas da loja/comunidade abertas (as proximas ja vem sem: o script morre com a ligacao)."""
        js = JS_WEB.replace("__CSS__", json.dumps(""))
        async with aiohttp.ClientSession() as session:
            async with session.get(DEBUG + "/json") as response:
                targets = await response.json()
            await asyncio.gather(*(_evaluate(session, t["webSocketDebuggerUrl"], js) for t in targets
                                   if t.get("webSocketDebuggerUrl") and str(t.get("url", "")).startswith(WEB_HOSTS)), return_exceptions=True)

    async def cleanup_all(self, purge: bool = False) -> bool:
        try:
            js = CLEAN_JS % json.dumps(bool(purge))
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.get(DEBUG + "/json") as response:
                    targets = await response.json()
                # todas as janelas ao mesmo tempo: uma que nao responda nao atrasa as outras
                await asyncio.gather(*(asyncio.wait_for(_evaluate(session, t["webSocketDebuggerUrl"], js), 1.5) for t in targets
                                       if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), return_exceptions=True)
            _applied.clear()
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
        """Visual do tema nas paginas da loja, da comunidade e da ajuda ("" = tirar)."""
        try:
            await _web.apply(css or "")
            return True
        except Exception:
            return False

    async def rgb_info(self) -> dict:
        """Configuracao das luzes e se o aparelho pode ser controlado (reason: ok, none, permission, error)."""
        return _rgb.state()

    async def rgb_set(self, enabled=None, r=None, g=None, b=None, brightness=None, effect=None, speed=None, zone=None, sync=None) -> dict:
        """Muda as luzes, aplica e salva."""
        _rgb.update({"enabled": enabled, "r": r, "g": g, "b": b, "brightness": brightness, "effect": effect, "speed": speed, "zone": zone, "sync": sync})
        _rgb.apply()
        _rgb.save()
        return _rgb.state()

    async def rgb_react(self, kind, colors=None) -> bool:
        """Aviso nas luzes: "ach", "rare", "friend", "download" ou "battery", nas cores do tema."""
        return _rgb.react(kind, colors)

    async def ach_global(self, appids) -> dict:
        """Porcentagem de jogadores com cada conquista, por jogo. Consulta publica do Steam: vai so o codigo do jogo, nada da pessoa."""
        return await _global_pct([a for a in appids if isinstance(a, int) and a > 0][:40])

    async def rgb_theme(self, colors, keep=True) -> bool:
        """Sync RGB: recebe as cores do tema (uma ou duas, "#rrggbb"); a animacao em curso passa para elas sozinha."""
        _rgb.update({"colors": colors})
        if keep:
            _rgb.save()
        return True
