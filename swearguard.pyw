"""
SwearGuard - a lightweight Windows tray app that listens to your mic and
flashes a red warning triangle whenever you swear.

Offline speech recognition: Vosk (small CPU models, nothing leaves your PC).
"""

import copy
import ctypes
import datetime
import json
import os
import queue
import shutil
import sys
import threading
import time
import urllib.request
import zipfile
import tkinter as tk
from tkinter import ttk, messagebox

__version__ = "1.0.0"
APP_NAME = "SwearGuard"
REPO_URL = "https://github.com/Vivincola/StopSwearing"
BASE_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
BUNDLED_MODELS_DIR = os.path.join(BASE_DIR, "models")  # fast models shipped with the release
SOUNDS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "SwearGuard", "sounds")
APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
MODELS_DIR = os.path.join(APP_DIR, "models")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
MODEL_URL = "https://alphacephei.com/vosk/models/{}.zip"

# ---------------------------------------------------------------------------
# Languages. To add a language: add an entry here (model names come from
# https://alphacephei.com/vosk/models - use the "small" ones) + a word list.
# Word list syntax: one entry per line. "word" = exact match,
# "stem*" = any word starting with the stem (works in Free mode),
# lines starting with # are ignored.
# ---------------------------------------------------------------------------
LANGUAGES = {
    "uk": {
        "name": "Українська",
        "models": {
            "fast": ("vosk-model-small-uk-v3-nano", 73),
            "accurate": ("vosk-model-small-uk-v3-small", 133),
            "best (heavy)": ("vosk-model-uk-v3-lgraph", 325),
        },
        "words": [
            "бля", "блять", "блядь", "бляха",
            "сука", "суки", "суку", "сучка", "сучара",
            "хуй", "хуя", "хуйня", "хуйню", "нахуй", "нахуя", "похуй", "хуй*", "хує*",
            "пизда", "пизди", "пиздець", "піздець", "пизд*", "пізд*",
            "їбати", "їбав", "йобаний", "йобана", "йобане", "йоб*",
            "єбать", "заїбав", "заїбало", "заєбав", "заєбало", "заїб*", "заєб*",
            "курва", "курви", "курв*",
            "мудак", "мудаки", "мудило", "мудак*",
            "довбойоб", "довбойоби",
            "срака", "гівно",
        ],
    },
    "ru": {
        "name": "Русский",
        "models": {
            "fast": ("vosk-model-small-ru-0.22", 45),
            "best (heavy)": ("vosk-model-ru-0.42", 1800),
        },
        "words": [
            "бля", "блять", "блядь", "сука", "суки", "сучка",
            "хуй", "хуйня", "нахуй", "похуй", "хуй*",
            "пизда", "пиздец", "пизд*", "ебать", "ебаный", "заебал", "заеб*", "еба*",
            "мудак", "мудак*", "говно",
        ],
    },
    "en": {
        "name": "English",
        "models": {"fast": ("vosk-model-small-en-us-0.15", 40)},
        "words": [
            "fuck", "fucking", "fucked", "fuck*", "motherfucker", "motherfuck*",
            "shit", "shitty", "shit*", "bitch", "bitch*", "asshole", "bastard", "dick",
        ],
    },
    "fr": {
        "name": "Français",
        "models": {"fast": ("vosk-model-small-fr-0.22", 41)},
        "words": [
            "putain", "merde", "merdique", "bordel", "connard", "connasse", "conne",
            "salope", "salaud", "enculé", "encul*", "nique", "niquer",
        ],
    },
}

DEFAULT_CONFIG = {
    "languages": {c: {"enabled": c == "uk", "model": "fast"} for c in LANGUAGES},
    "words": {c: list(info["words"]) for c, info in LANGUAGES.items()},
    "mode": "keyword",          # "keyword" (precise) or "free" (catches word forms via stem*)
    "instant": True,            # react while you're still talking (faster, slightly less precise)
    "min_confidence": 0.6,      # used on final results
    "mic": "",                  # device name, "" = Windows default
    "flash_ms": 1000,
    "size": 320,
    "opacity": 0.9,
    "sound": "bleep",           # see SOUNDS
    "sound_file": "",           # custom .wav
    "volume": 60,
    "cooldown_ms": 1200,
    "first_run": True,
    "stats": {"date": "", "today": 0, "total": 0},
}


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def load_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        for k, v in saved.items():
            if k in ("languages", "words", "stats") and isinstance(v, dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except FileNotFoundError:
        first = default_language()
        for code in cfg["languages"]:
            cfg["languages"][code]["enabled"] = code == first
    except Exception:
        pass  # broken config -> defaults
    cfg.pop("beep", None)  # replaced by "sound" in 1.0
    if cfg.get("sound") not in SOUNDS:
        cfg["sound"] = "bleep"
    for code in LANGUAGES:  # languages added in a newer version
        cfg["languages"].setdefault(code, {"enabled": False, "model": "fast"})
        if cfg["languages"][code].get("model") not in LANGUAGES[code]["models"]:
            cfg["languages"][code]["model"] = "fast"
        cfg["words"].setdefault(code, list(LANGUAGES[code]["words"]))
    return cfg


def default_language():
    """Pick the language matching the Windows display language on first run."""
    try:
        lang = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x22: "uk", 0x19: "ru", 0x09: "en", 0x0C: "fr"}.get(lang, "en")
    except Exception:
        return "en"


def save_config(cfg):
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


# ---------------------------------------------------------------------------
# Word matching
# ---------------------------------------------------------------------------
def normalize(word):
    w = word.lower().strip(" .,!?;:\"«»()")
    return w.replace("’", "'").replace("ʼ", "'").replace("ё", "е")


class Matcher:
    def __init__(self, entries):
        self.exact, self.prefixes = set(), []
        for e in entries:
            e = e.strip()
            if not e or e.startswith("#"):
                continue
            if e.endswith("*"):
                p = normalize(e[:-1])
                if p:
                    self.prefixes.append(p)
            else:
                self.exact.add(normalize(e))

    def match(self, word):
        w = normalize(word)
        if not w or w == "[unk]":
            return False
        return w in self.exact or any(w.startswith(p) for p in self.prefixes)

    def known_words(self, model):
        """Words the model can recognise (needed for keyword mode)."""
        cands = sorted(self.exact | set(self.prefixes))
        return [w for w in cands if model.vosk_model_find_word(w) != -1]


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
_model_cache = {}
_model_lock = threading.Lock()


def model_name(code, flavor):
    return LANGUAGES[code]["models"][flavor][0]


def user_model_path(name):
    return os.path.join(MODELS_DIR, name)


def _is_model(p):
    return os.path.isdir(os.path.join(p, "am")) or os.path.isdir(os.path.join(p, "conf"))


def model_path(name):
    """Bundled model next to the exe first, then the downloaded one in %APPDATA%."""
    bundled = os.path.join(BUNDLED_MODELS_DIR, name)
    return bundled if _is_model(bundled) else user_model_path(name)


def model_ready(name):
    return _is_model(model_path(name))


def supports_grammar(name):
    g = os.path.join(model_path(name), "graph")
    return os.path.exists(os.path.join(g, "Gr.fst")) or os.path.exists(os.path.join(g, "HCLr.fst"))


def get_model(name):
    import vosk
    vosk.SetLogLevel(-1)
    with _model_lock:
        if name not in _model_cache:
            _model_cache[name] = vosk.Model(model_path(name))
        return _model_cache[name]


def download_model(name, progress):
    os.makedirs(MODELS_DIR, exist_ok=True)
    zip_path = os.path.join(MODELS_DIR, name + ".zip.part")
    req = urllib.request.Request(MODEL_URL.format(name), headers={"User-Agent": APP_NAME})
    with urllib.request.urlopen(req, timeout=30) as r, open(zip_path, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                progress(done / total)
    tmp_dir = os.path.join(MODELS_DIR, name + ".extract")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp_dir)
    os.remove(zip_path)
    # find the folder that actually contains the model
    root = tmp_dir
    for dirpath, dirnames, _ in os.walk(tmp_dir):
        if "am" in dirnames or "conf" in dirnames:
            root = dirpath
            break
    shutil.rmtree(user_model_path(name), ignore_errors=True)
    shutil.move(root, user_model_path(name))
    shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Audio + recognition engine (runs in a background thread)
# ---------------------------------------------------------------------------
class Listener:
    def __init__(self, code, model, matcher, cfg, grammar_ok=True):
        self.code, self.model, self.matcher = code, model, matcher
        self.keyword = cfg["mode"] == "keyword" and grammar_ok
        self.instant = cfg["instant"]
        self.min_conf = float(cfg["min_confidence"])
        self.rec = None
        self.flashed = 0

    def make_recognizer(self, rate):
        from vosk import KaldiRecognizer
        words = self.matcher.known_words(self.model) if self.keyword else []
        if words:
            grammar = json.dumps(words + ["[unk]"], ensure_ascii=False)
            self.rec = KaldiRecognizer(self.model, rate, grammar)
        else:
            self.rec = KaldiRecognizer(self.model, rate)
        self.rec.SetWords(True)

    def feed(self, data):
        if self.rec.AcceptWaveform(data):
            res = json.loads(self.rec.Result())
            items = res.get("result") or [{"word": w, "conf": 1.0} for w in res.get("text", "").split()]
            hits = [i["word"] for i in items
                    if i.get("conf", 1.0) >= self.min_conf and self.matcher.match(i["word"])]
            new = hits[self.flashed:] if len(hits) > self.flashed else []
            self.flashed = 0
            return new
        if self.instant:
            partial = json.loads(self.rec.PartialResult()).get("partial", "")
            hits = [w for w in partial.split() if self.matcher.match(w)]
            if len(hits) > self.flashed:
                new = hits[self.flashed:]
                self.flashed = len(hits)
                return new
        return []


def input_devices():
    """(index, name) of input devices on the default host API (avoids duplicates)."""
    import sounddevice as sd
    try:
        default_api = sd.query_devices(kind="input")["hostapi"]
    except Exception:
        default_api = None
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and (default_api is None or d["hostapi"] == default_api):
            out.append((i, d["name"]))
    return out


class Engine:
    def __init__(self, cfg, events):
        self.cfg = copy.deepcopy(cfg)
        self.events = events
        self.stop_flag = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_flag.set()
        self.thread.join(timeout=3)

    def _run(self):
        try:
            import sounddevice as sd
            listeners = []
            for code, lc in self.cfg["languages"].items():
                if code in LANGUAGES and lc.get("enabled"):
                    name = model_name(code, lc["model"])
                    model = get_model(name)
                    matcher = Matcher(self.cfg["words"].get(code, []))
                    listeners.append(Listener(code, model, matcher, self.cfg, supports_grammar(name)))
            if not listeners:
                self.events.put(("error", "No language enabled - open Settings."))
                return

            device = None
            if self.cfg.get("mic"):
                for idx, name in input_devices():
                    if name == self.cfg["mic"]:
                        device = idx
                        break

            audio_q = queue.Queue(maxsize=50)

            def callback(indata, frames, t, status):
                try:
                    audio_q.put_nowait(bytes(indata))
                except queue.Full:
                    pass

            stream, last_err, rate = None, None, 16000
            for wanted in (16000, None):
                try:
                    rate = wanted or int(sd.query_devices(device, "input")["default_samplerate"])
                    stream = sd.RawInputStream(samplerate=rate, blocksize=int(rate * 0.2),
                                               device=device, dtype="int16", channels=1,
                                               callback=callback)
                    break
                except Exception as e:
                    last_err = e
            if stream is None:
                raise RuntimeError(f"Cannot open microphone: {last_err}")

            for l in listeners:
                l.make_recognizer(rate)

            with stream:
                self.events.put(("listening", None))
                while not self.stop_flag.is_set():
                    try:
                        data = audio_q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    for l in listeners:
                        for word in l.feed(data):
                            self.events.put(("detect", (word, l.code)))
        except Exception as e:
            self.events.put(("error", str(e)))


# ---------------------------------------------------------------------------
# Windows helpers
# ---------------------------------------------------------------------------
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x80000, 0x20
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80, 0x08000000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
SW_HIDE = 0


def user32():
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.GetParent.argtypes = [wintypes.HWND]
    u.GetParent.restype = wintypes.HWND
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    return u


def lower_priority():
    try:
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    except Exception:
        pass


def single_instance():
    try:
        k = ctypes.windll.kernel32
        handle = k.CreateMutexW(None, False, "Global\\SwearGuardSingleInstance")
        if k.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return handle
    except Exception:
        return True


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return f'"{pyw if os.path.exists(pyw) else exe}" "{os.path.abspath(__file__)}"'


def get_autostart():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
        return True
    except Exception:
        return False


def set_autostart(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------------------
# The red triangle overlay: click-through, never takes focus, hidden when idle
# ---------------------------------------------------------------------------
class Overlay:
    KEY = "#ff00fe"  # transparent colour

    def __init__(self, root, cfg):
        self.root, self.win, self.hwnd, self.hide_job = root, None, None, None
        self.build(cfg)

    def build(self, cfg):
        if self.win is not None:
            self.win.destroy()
        size = int(cfg["size"])
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.configure(bg=self.KEY)
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()  # primary screen
        w.geometry(f"{size}x{size}+{(sw - size) // 2}+{(sh - size) // 2}")
        c = tk.Canvas(w, width=size, height=size, bg=self.KEY, highlightthickness=0)
        c.pack()
        m = size * 0.06
        c.create_polygon(size / 2, m, size - m, size - m * 1.8, m, size - m * 1.8,
                         fill="#e01b24", outline="white", width=max(4, size // 35),
                         joinstyle="round")
        c.create_text(size / 2, size * 0.6, text="!", fill="white",
                      font=("Segoe UI", -int(size * 0.42), "bold"))
        w.attributes("-topmost", True)
        w.attributes("-transparentcolor", self.KEY)
        w.attributes("-alpha", 0.0)
        w.update()
        u = user32()
        self.hwnd = u.GetParent(w.winfo_id())
        ex = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT |
                         WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        u.ShowWindow(self.hwnd, SW_HIDE)
        w.attributes("-alpha", float(cfg["opacity"]))
        self.win = w

    def flash(self, ms):
        from ctypes import wintypes
        u = user32()
        u.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0,  # HWND_TOPMOST
                       SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        if self.hide_job:
            self.root.after_cancel(self.hide_job)
        self.hide_job = self.root.after(int(ms), self.hide)

    def hide(self):
        self.hide_job = None
        user32().ShowWindow(self.hwnd, SW_HIDE)


# ---------------------------------------------------------------------------
# Alert sounds (synthesised once into small .wav files, played asynchronously)
# ---------------------------------------------------------------------------
SOUNDS = {
    "bleep": "TV censor bleep",
    "alarm": "Alarm",
    "buzzer": "Wrong-answer buzzer",
    "ding": "Ding",
    "windows": "Windows exclamation",
    "custom": "Custom .wav file...",
    "off": "No sound",
}


def synth_samples(kind, rate=22050):
    import math
    two_pi = 2 * math.pi
    out = []
    if kind == "bleep":
        n = int(rate * 0.4)
        out = [math.sin(two_pi * 1000 * i / rate) for i in range(n)]
    elif kind == "alarm":
        seg = int(rate * 0.085)
        for k in range(6):
            f = 1050 if k % 2 == 0 else 760
            out += [math.tanh(2.5 * math.sin(two_pi * f * i / rate)) * 0.8 for i in range(seg)]
    elif kind == "buzzer":
        n = int(rate * 0.45)
        for i in range(n):
            t = i / rate
            saw = ((t * 110) % 1) * 2 - 1 + ((t * 116.5) % 1) * 2 - 1
            out.append(saw * 0.45)
    elif kind == "ding":
        n = int(rate * 0.7)
        for i in range(n):
            t = i / rate
            out.append(math.sin(two_pi * 1320 * t) * math.exp(-6 * t)
                       + 0.35 * math.sin(two_pi * 2640 * t) * math.exp(-9 * t))
    fade = int(rate * 0.006)
    for i in range(min(fade, len(out) // 2)):
        g = i / fade
        out[i] *= g
        out[-1 - i] *= g
    return out


def sound_file(kind, volume):
    import struct
    import wave
    path = os.path.join(SOUNDS_DIR, f"{kind}_{int(volume)}.wav")
    if not os.path.exists(path):
        os.makedirs(SOUNDS_DIR, exist_ok=True)
        amp = 32767 * max(0, min(100, volume)) / 100 * 0.9
        samples = synth_samples(kind)
        tmp = path + ".tmp"
        with wave.open(tmp, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * amp)) for s in samples))
        os.replace(tmp, path)
    return path


def play_sound(cfg):
    kind = cfg.get("sound", "bleep")
    if kind == "off":
        return
    try:
        import winsound
        if kind == "windows":
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            return
        if kind == "custom":
            path = cfg.get("sound_file", "")
            if not os.path.isfile(path):
                return
        else:
            path = sound_file(kind, cfg.get("volume", 60))
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Tray icon
# ---------------------------------------------------------------------------
def make_icon_image(active=True):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = (224, 27, 36, 255) if active else (130, 130, 130, 255)
    d.polygon([(32, 4), (61, 58), (3, 58)], fill=color, outline=(255, 255, 255, 255))
    d.rectangle([29, 20, 35, 42], fill="white")
    d.rectangle([29, 47, 35, 53], fill="white")
    return img


# ---------------------------------------------------------------------------
# Settings window
# ---------------------------------------------------------------------------
class SettingsWindow:
    def __init__(self, app):
        self.app = app
        self.cfg = copy.deepcopy(app.cfg)
        cfg = self.cfg
        self.w = w = tk.Toplevel(app.root)
        w.title(f"SwearGuard {__version__} - Settings")
        w.resizable(False, False)
        f = ttk.Frame(w, padding=12)
        f.grid(sticky="nsew")

        # Languages ----------------------------------------------------------
        lf = ttk.LabelFrame(f, text="Languages (tick the ones you swear in)", padding=8)
        lf.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.lang_vars, self.model_vars = {}, {}
        for r, (code, info) in enumerate(LANGUAGES.items()):
            v = tk.BooleanVar(value=cfg["languages"][code]["enabled"])
            mv = tk.StringVar(value=cfg["languages"][code]["model"])
            self.lang_vars[code], self.model_vars[code] = v, mv
            ttk.Checkbutton(lf, text=info["name"], variable=v).grid(row=r, column=0, sticky="w")
            ttk.Combobox(lf, textvariable=mv, values=list(info["models"]), state="readonly",
                         width=12).grid(row=r, column=1, padx=6)
            status = ttk.Label(lf, foreground="#666")
            status.grid(row=r, column=2, sticky="w")

            def refresh(*_, code=code, mv=mv, status=status):
                name, mb = LANGUAGES[code]["models"][mv.get()]
                if _is_model(os.path.join(BUNDLED_MODELS_DIR, name)):
                    status.config(text="built in")
                elif model_ready(name):
                    status.config(text="ready")
                else:
                    status.config(text=f"will download {mb} MB")
            mv.trace_add("write", refresh)
            refresh()
        ttk.Label(lf, text="Using 2+ languages at once costs more CPU.\n"
                           "\"best (heavy)\" = much more accurate, but uses a lot more RAM, loads slowly\n"
                           "and always runs in Free mode. Russian best is a 1.8 GB download.",
                  foreground="#666").grid(row=len(LANGUAGES), column=0, columnspan=3, sticky="w")

        # Detection ----------------------------------------------------------
        df = ttk.LabelFrame(f, text="Detection", padding=8)
        df.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.mode = tk.StringVar(value=cfg["mode"])
        ttk.Radiobutton(df, text="Keyword mode - more precise (recommended)",
                        variable=self.mode, value="keyword").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(df, text="Free mode - catches more word forms (stem*), more false alarms",
                        variable=self.mode, value="free").grid(row=1, column=0, columnspan=2, sticky="w")
        self.instant = tk.BooleanVar(value=cfg["instant"])
        ttk.Checkbutton(df, text="Instant reaction (flash while you're still talking)",
                        variable=self.instant).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(df, text="Strictness:").grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.conf = tk.DoubleVar(value=cfg["min_confidence"])
        ttk.Scale(df, from_=0.3, to=0.95, variable=self.conf, length=220).grid(row=3, column=1, sticky="w")
        ttk.Label(df, text="Microphone:").grid(row=4, column=0, sticky="w", pady=(4, 0))
        try:
            mics = [n for _, n in input_devices()]
        except Exception:
            mics = []
        self.mic = tk.StringVar(value=cfg["mic"] or "Windows default")
        ttk.Combobox(df, textvariable=self.mic, values=["Windows default"] + mics,
                     state="readonly", width=40).grid(row=4, column=1, sticky="w")

        # Alert ---------------------------------------------------------------
        af = ttk.LabelFrame(f, text="Alert", padding=8)
        af.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.flash_ms = tk.IntVar(value=cfg["flash_ms"])
        self.size = tk.IntVar(value=cfg["size"])
        self.opacity = tk.DoubleVar(value=cfg["opacity"])
        self.sound = tk.StringVar(value=SOUNDS[cfg["sound"]])
        self.volume = tk.IntVar(value=cfg["volume"])
        self.sound_file = cfg.get("sound_file", "")
        ttk.Label(af, text="Duration (ms):").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(af, from_=200, to=5000, increment=100, textvariable=self.flash_ms,
                    width=7).grid(row=0, column=1, sticky="w")
        ttk.Label(af, text="Size (px):").grid(row=0, column=2, sticky="w", padx=(12, 0))
        ttk.Spinbox(af, from_=80, to=1200, increment=20, textvariable=self.size,
                    width=7).grid(row=0, column=3, sticky="w")
        ttk.Label(af, text="Opacity:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Scale(af, from_=0.3, to=1.0, variable=self.opacity, length=120).grid(row=1, column=1, sticky="w")
        ttk.Label(af, text="Sound:").grid(row=2, column=0, sticky="w", pady=(4, 0))
        sc = ttk.Combobox(af, textvariable=self.sound, values=list(SOUNDS.values()),
                          state="readonly", width=22)
        sc.grid(row=2, column=1, columnspan=2, sticky="w", pady=(4, 0))
        sc.bind("<<ComboboxSelected>>", self.sound_selected)
        ttk.Label(af, text="Volume:").grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Scale(af, from_=5, to=100, variable=self.volume, length=120).grid(row=3, column=1, sticky="w")
        self.sound_hint = ttk.Label(af, foreground="#666", wraplength=330)
        self.sound_hint.grid(row=4, column=0, columnspan=4, sticky="w")
        self.update_sound_hint()
        ttk.Button(af, text="Test alert", command=self.test).grid(row=5, column=0, sticky="w", pady=(6, 0))

        # Words ---------------------------------------------------------------
        wf = ttk.LabelFrame(f, text="Words (one per line, stem* = any word starting with it)", padding=8)
        wf.grid(row=3, column=0, sticky="ew")
        self.buffers = {c: "\n".join(cfg["words"][c]) for c in LANGUAGES}
        names = [LANGUAGES[c]["name"] for c in LANGUAGES]
        self.word_lang = tk.StringVar(value=names[0])
        self.cur_code = list(LANGUAGES)[0]
        cb = ttk.Combobox(wf, textvariable=self.word_lang, values=names, state="readonly", width=14)
        cb.grid(row=0, column=0, sticky="w")
        cb.bind("<<ComboboxSelected>>", self.switch_lang)
        ttk.Button(wf, text="Check which words the model knows",
                   command=self.check_words).grid(row=0, column=1, sticky="e")
        self.text = tk.Text(wf, width=52, height=10, font=("Segoe UI", 10))
        self.text.grid(row=1, column=0, columnspan=2, pady=4)
        self.text.insert("1.0", self.buffers[self.cur_code])
        self.check_label = ttk.Label(wf, text="", wraplength=420, foreground="#444")
        self.check_label.grid(row=2, column=0, columnspan=2, sticky="w")

        # Buttons -------------------------------------------------------------
        bf = ttk.Frame(f)
        bf.grid(row=4, column=0, sticky="e", pady=(10, 0))
        ttk.Button(bf, text="Cancel", command=self.close).grid(row=0, column=0, padx=4)
        ttk.Button(bf, text="Save", command=self.save).grid(row=0, column=1)

        w.protocol("WM_DELETE_WINDOW", self.close)
        w.lift()
        w.focus_force()

    def sound_key(self):
        return next(k for k, v in SOUNDS.items() if v == self.sound.get())

    def sound_selected(self, _=None):
        if self.sound_key() == "custom":
            from tkinter import filedialog
            path = filedialog.askopenfilename(parent=self.w, title="Choose a .wav file",
                                              filetypes=[("WAV sound", "*.wav")])
            if path:
                self.sound_file = path
            elif not self.sound_file:
                self.sound.set(SOUNDS["bleep"])
        self.update_sound_hint()

    def update_sound_hint(self):
        k = self.sound_key()
        if k == "custom":
            txt = os.path.basename(self.sound_file) or "no file chosen"
        elif k == "off":
            txt = "Tip: a sound is the only alert you'll notice in exclusive-fullscreen games."
        elif k == "windows":
            txt = "Uses the Windows system volume; the slider has no effect."
        else:
            txt = ""
        self.sound_hint.config(text=txt)

    def code_from_name(self, name):
        return next(c for c, i in LANGUAGES.items() if i["name"] == name)

    def switch_lang(self, _=None):
        self.buffers[self.cur_code] = self.text.get("1.0", "end").strip()
        self.cur_code = self.code_from_name(self.word_lang.get())
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.buffers[self.cur_code])
        self.check_label.config(text="")

    def check_words(self):
        code = self.cur_code
        name = model_name(code, self.model_vars[code].get())
        if not model_ready(name):
            self.check_label.config(text="Model not downloaded yet - enable the language and Save first.")
            return
        entries = [l for l in self.text.get("1.0", "end").splitlines() if l.strip()]
        self.check_label.config(text="Checking...")

        def work():
            try:
                model = get_model(name)
                known, unknown = [], []
                for e in entries:
                    e = e.strip()
                    if e.startswith("#"):
                        continue
                    w = normalize(e.rstrip("*"))
                    (known if model.vosk_model_find_word(w) != -1 else unknown).append(e)
                msg = f"Known ({len(known)}): {', '.join(known) or '-'}"
                if unknown:
                    msg += (f"\nNot in the model ({len(unknown)}): {', '.join(unknown)}"
                            "\n(unknown exact words can't be detected; stem* entries still work in Free mode)")
            except Exception as e:
                msg = f"Error: {e}"
            self.app.call(lambda: self.check_label.config(text=msg))
        threading.Thread(target=work, daemon=True).start()

    def collect(self):
        self.buffers[self.cur_code] = self.text.get("1.0", "end").strip()
        cfg = self.cfg
        for code in LANGUAGES:
            cfg["languages"][code] = {"enabled": self.lang_vars[code].get(),
                                      "model": self.model_vars[code].get()}
            cfg["words"][code] = [l.strip() for l in self.buffers[code].splitlines() if l.strip()]
        cfg["mode"] = self.mode.get()
        cfg["instant"] = self.instant.get()
        cfg["min_confidence"] = round(self.conf.get(), 2)
        cfg["mic"] = "" if self.mic.get() == "Windows default" else self.mic.get()
        try:
            cfg["flash_ms"] = max(100, int(self.flash_ms.get()))
            cfg["size"] = max(60, int(self.size.get()))
        except (tk.TclError, ValueError):
            pass
        cfg["opacity"] = round(self.opacity.get(), 2)
        cfg["sound"] = self.sound_key()
        cfg["sound_file"] = self.sound_file
        cfg["volume"] = int(self.volume.get())
        return cfg

    def test(self):
        cfg = self.collect()
        self.app.overlay.build(cfg)
        self.app.alert(cfg)

    def save(self):
        cfg = self.collect()
        if not any(l["enabled"] for l in cfg["languages"].values()):
            messagebox.showwarning(APP_NAME, "Enable at least one language.", parent=self.w)
            return
        cfg["stats"] = self.app.cfg["stats"]
        self.w.destroy()
        self.app.settings = None
        self.app.apply_settings(cfg)

    def close(self):
        self.app.overlay.build(self.app.cfg)
        self.w.destroy()
        self.app.settings = None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
class App:
    def __init__(self):
        import pystray
        self.root = tk.Tk()
        self.root.withdraw()
        try:
            from PIL import ImageTk
            self._icon_img = ImageTk.PhotoImage(make_icon_image(True))
            self.root.iconphoto(True, self._icon_img)
        except Exception:
            pass
        self.cfg = load_config()
        self.events = queue.Queue()
        self.engine = None
        self.paused = False
        self.settings = None
        self.last_alert = 0.0
        self.last_word = None
        self.status = "starting..."
        self.overlay = Overlay(self.root, self.cfg)

        def ui(fn):
            return lambda icon, item: self.call(fn)

        M = pystray.MenuItem
        menu = pystray.Menu(
            M(lambda i: f"Today: {self.cfg['stats']['today']}   Total: {self.cfg['stats']['total']}",
              None, enabled=False),
            M(lambda i: f"Last: {self.last_word}" if self.last_word else "Last: -", None, enabled=False),
            M(lambda i: f"Status: {self.status}", None, enabled=False),
            pystray.Menu.SEPARATOR,
            M("Paused", ui(self.toggle_pause), checked=lambda i: self.paused),
            M("Test alert", ui(lambda: self.alert(self.cfg))),
            M("Settings...", ui(self.open_settings), default=True),
            M("Start with Windows", ui(self.toggle_autostart), checked=lambda i: get_autostart()),
            M("About / updates", ui(lambda: __import__("webbrowser").open(REPO_URL))),
            pystray.Menu.SEPARATOR,
            M("Quit", ui(self.quit)),
        )
        self.icon = pystray.Icon(APP_NAME, make_icon_image(True), APP_NAME, menu)
        self.icon.run_detached()
        self.root.after(100, self.poll)
        self.start_engine()

    # -- plumbing -------------------------------------------------------------
    def call(self, fn):
        """Run fn on the Tk thread (safe from any thread)."""
        self.events.put(("call", fn))

    def poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "call":
                    payload()
                elif kind == "detect":
                    self.on_detect(*payload)
                elif kind == "listening":
                    self.set_status("listening")
                    if self.cfg.get("first_run"):
                        self.cfg["first_run"] = False
                        save_config(self.cfg)
                        self.notify("SwearGuard is listening. Right-click the tray icon for settings.")
                elif kind == "error":
                    self.set_status("error")
                    self.notify(f"Problem: {payload}")
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def notify(self, msg):
        try:
            self.icon.notify(msg, APP_NAME)
        except Exception:
            pass

    def set_status(self, s):
        self.status = s
        self.icon.icon = make_icon_image(s == "listening")
        self.update_tray()

    def update_tray(self):
        st = self.cfg["stats"]
        self.icon.title = f"{APP_NAME} - {self.status} - today: {st['today']}"
        try:
            self.icon.update_menu()
        except Exception:
            pass

    # -- engine ---------------------------------------------------------------
    def start_engine(self):
        self.stop_engine()
        if self.paused:
            self.set_status("paused")
            return
        self.ensure_models(self.cfg, self._launch_engine)

    def _launch_engine(self):
        self.set_status("loading model...")
        self.engine = Engine(self.cfg, self.events)
        self.engine.start()

    def stop_engine(self):
        if self.engine:
            self.engine.stop()
            self.engine = None

    def ensure_models(self, cfg, then):
        missing = []
        for code, lc in cfg["languages"].items():
            if lc.get("enabled") and code in LANGUAGES:
                name, mb = LANGUAGES[code]["models"][lc["model"]]
                if not model_ready(name):
                    missing.append((LANGUAGES[code]["name"], name, mb))
        if not missing:
            then()
            return
        self.set_status("downloading model...")
        dlg = tk.Toplevel(self.root)
        dlg.title(f"{APP_NAME} - first-time setup")
        dlg.resizable(False, False)
        lbl = ttk.Label(dlg, text="", padding=(12, 12, 12, 4))
        lbl.pack()
        bar = ttk.Progressbar(dlg, length=360, maximum=100)
        bar.pack(padx=12, pady=(0, 12))
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)

        def worker():
            try:
                for lang, name, mb in missing:
                    self.call(lambda lang=lang, mb=mb: lbl.config(
                        text=f"Downloading speech model: {lang} ({mb} MB)\nOnly needed once."))
                    last = [-1]

                    def prog(p):
                        pct = int(p * 100)
                        if pct != last[0]:
                            last[0] = pct
                            self.call(lambda pct=pct: bar.config(value=pct))
                    download_model(name, prog)
                self.call(lambda: (dlg.destroy(), then()))
            except Exception as e:
                msg = (f"Couldn't download the speech model:\n{e}\n\n"
                       f"You can download it manually from\nhttps://alphacephei.com/vosk/models\n"
                       f"and unzip it into:\n{MODELS_DIR}")
                self.call(lambda: (dlg.destroy(), self.set_status("error"),
                                   messagebox.showerror(APP_NAME, msg)))
        threading.Thread(target=worker, daemon=True).start()

    # -- actions --------------------------------------------------------------
    def on_detect(self, word, code):
        st = self.cfg["stats"]
        today = datetime.date.today().isoformat()
        if st.get("date") != today:
            st["date"], st["today"] = today, 0
        st["today"] += 1
        st["total"] += 1
        self.last_word = f"{word} ({code})"
        now = time.monotonic()
        if (now - self.last_alert) * 1000 >= self.cfg["cooldown_ms"]:
            self.last_alert = now
            self.alert(self.cfg)
        save_config(self.cfg)
        self.update_tray()

    def alert(self, cfg):
        self.overlay.flash(cfg["flash_ms"])
        play_sound(cfg)

    def toggle_pause(self):
        self.paused = not self.paused
        self.start_engine()
        self.update_tray()

    def toggle_autostart(self):
        try:
            set_autostart(not get_autostart())
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't change autostart: {e}")
        self.update_tray()

    def open_settings(self):
        if self.settings:
            self.settings.w.lift()
            return
        self.settings = SettingsWindow(self)

    def apply_settings(self, cfg):
        self.cfg = cfg
        save_config(cfg)
        self.overlay.build(cfg)
        if get_autostart():
            set_autostart(True)  # refresh path in case the app moved
        self.start_engine()

    def quit(self):
        self.stop_engine()
        self.icon.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    mutex = single_instance()
    if mutex is None:
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo(APP_NAME, "SwearGuard is already running (look in the system tray).")
        return
    lower_priority()
    App().run()


if __name__ == "__main__":
    main()
