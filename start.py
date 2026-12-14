#!/usr/bin/env python3
"""
Cross-platform Discord Quests Orbs Farmer.
Works on Linux and Windows. Launches fake game processes to complete
Discord PLAY_ON_DESKTOP quests (Orbs, decorations, profile effects).

Features
--------
* Auto-discovers enrolled PLAY_ON_DESKTOP quests from Discord's API.
* Maps each quest to its win32 executable name from discord.com/applications/detectable.
* Creates a fake process (Linux: copy /usr/bin/sleep, Windows: copy pythonw.exe) under the game's exe name.
* Launches it for the quest's target time (+ 2 min buffer) + already-completed progress.
* Shows progress bars, deadlines, enrollment status in colourful terminal output.
* --list shows quests without starting.
* --all runs all quests back-to-back.
* Ctrl+C stops the current timer early.

Usage
-----
    python3 start.py                # interactive: pick a quest or run all
    python3 start.py --list         # only show the list
    python3 start.py --all          # run every quest one after another
    python3 start.py --pick         # без токена: выбрать игру из публичного списка Discord
    python3 start.py --discord-path "C:\\Users\\<username>\\AppData\\Local\\Discord"
    python3 start.py --check-session  # диагностика: окружение и найденные leveldb (без токена)

    # Discord также ищется сам в стандартных местах (Windows: все профили
    # C:\\Users\\*\\AppData\\{Local,Roaming}\\Discord, Linux: ~/.config/...),
    # либо по переменной окружения DISCORD_PATH=<путь к папке Discord>.

    # Windows example (same script, same file):
    py start.py

Author: TemhaN
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Включаем ANSI-цвета в Windows 10+ терминале
if os.name == "nt":
    os.system("")

API = "https://discord.com/api/v9"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
QUESTS_DIR = Path.home() / "Games" / "Fake_Quests"
SLEEP_BIN = shutil.which("sleep") or "/usr/bin/sleep"  # Linux: путь к sleep

# ---------------------------------------------------------------- токен ---

TOKEN_RE = re.compile(rb"([MNO][A-Za-z0-9_\-]{23,}\.[A-Za-z0-9_\-]{6}\.[A-Za-z0-9_\-]{27,})")


# Имена папок клиентов: официальный Discord (+Canary/PTB), Vesktop, Equicord,
# WebCord, Goofcord, ArmCord (все — Electron-обёртки Discord).
_FLAVOURS = ("discord", "Discord", "DiscordCanary", "discord-canary",
             "DiscordPTB", "discordptb", "vesktop", "Vesktop",
             "equicord", "Equicord", "webcord", "WebCord",
             "goofcord", "Goofcord", "armcord", "ArmCord")
# На Windows регистр не важен — берём по одному варианту каждого клиента.
_FLAVOURS_WIN = ("discord", "DiscordCanary", "DiscordPTB", "Vesktop",
                 "Equicord", "WebCord", "Goofcord", "ArmCord")
# Браузеры: веб-сессия Discord лежит в <профиль>/Local Storage/leveldb профиля
# Default/Profile* внутри User Data; сам профиль добавляется в кандидаты ниже.
_BROWSERS_WIN = (r"Google\Chrome\User Data", r"Google\Chrome Beta\User Data",
                 r"Chromium\User Data", r"BraveSoftware\Brave-Browser\User Data",
                 r"Microsoft\Edge\User Data")
_BROWSERS_LINUX = ("google-chrome", "google-chrome-beta", "chromium",
                   "BraveSoftware/Brave-Browser", "microsoft-edge", "opera",
                   "vivaldi")
_BROWSERS_MAC = ("Google/Chrome", "Google/Chrome Canary", "Chromium",
                 "BraveSoftware/Brave-Browser", "Microsoft Edge", "Opera",
                 "Vivaldi")


def _scan_leveldb_dirs(config_dir: Path) -> list[Path]:
    """Любые подпапки конфига с Local Storage/leveldb внутри (или уровнем глубже —
    браузерные профили Default/Profile*). Ловит кастомных Electron-клиентов,
    которых нет в _FLAVOURS. Сканируются только прямые подпапки."""
    out: list[Path] = []
    try:
        entries = sorted(config_dir.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not entry.is_dir():
            continue
        direct = entry / "Local Storage/leveldb"
        if direct.is_dir():
            out.append(direct)
        try:
            out += sorted(entry.glob("*/Local Storage/leveldb"))
        except OSError:
            pass
    return out


def _leveldb_under(root: Path) -> list[Path]:
    """Кандидаты leveldb внутри папки клиента: сама папка, ...\\Local Storage\\leveldb
    и сосед из Roaming для установочной папки ...\\AppData\\Local\\Discord."""
    out = [root, root / "Local Storage/leveldb"]
    flavours = _FLAVOURS_WIN if os.name == "nt" else _FLAVOURS
    out += [root / f / "Local Storage/leveldb" for f in flavours]
    # ...\AppData\Local\<клиент> -> ...\Roaming\<клиент> (там живёт Local Storage)
    if root.parent.name.lower() == "local":
        appdata = root.parent.parent
        if appdata.name.lower() == "appdata":
            names = {root.name, "discord", "Discord"}
            out += [appdata / "Roaming" / n / "Local Storage/leveldb" for n in names]
    return out


def discord_candidates(custom: str | Path | None = None) -> list[Path]:
    """Все места, где может лежать Local Storage/leveldb сессии Discord.

    Порядок: --discord-path / DISCORD_PATH, затем стандартные пути ОС:
    Windows — %APPDATA%/%LOCALAPPDATA% (Roaming важнее: там leveldb), все
    профили C:\\Users\\*, MSIX-пакеты (Packages/*/LocalCache/Roaming) и
    профили браузеров; Linux — $XDG_CONFIG_HOME или ~/.config, Flatpak и Snap;
    macOS — ~/Library/Application Support. Везде проверяются официальный
    клиент, Canary/PTB, Vesktop, Equicord, WebCord, Goofcord и ArmCord,
    плюс generic-скан подпапок конфига на любой другой Electron-клиент.
    Гарантии на произвольные portable/кастомные userData нет — для них
    остаётся ручной --discord-path.
    """
    roots: list[Path] = []
    custom = custom or os.environ.get("DISCORD_PATH") or os.environ.get("DISCORD_DIR")
    if custom:
        roots.append(Path(custom).expanduser())
    home = Path.home()
    if os.name == "nt":
        roaming: list[Path] = []
        local: list[Path] = []
        # APPDATA/LOCALAPPDATA могут отсутствовать (урезанное окружение) —
        # тогда берём стандартные места относительно домашнего каталога.
        roaming.append(Path(os.environ.get("APPDATA") or home / r"AppData\Roaming"))
        local.append(Path(os.environ.get("LOCALAPPDATA") or home / r"AppData\Local"))
        users = Path(os.environ.get("SystemDrive", "C:") + r"\Users")
        try:
            profiles = sorted(users.iterdir()) if users.is_dir() else []
        except OSError:
            profiles = []
        for profile in profiles:
            roaming.append(profile / r"AppData\Roaming")
            local.append(profile / r"AppData\Local")
        # MSIX/Store-версии: %LOCALAPPDATA%\Packages\<pkg>\LocalCache\Roaming\<клиент>
        # NB: в glob-паттерне разделитель — только "/", обратный слэш не сработает.
        for base in list(local):
            try:
                roaming += sorted(base.glob("Packages/*/LocalCache/Roaming"))
            except (OSError, ValueError):
                pass
        browsers = [base / b for base in local for b in _BROWSERS_WIN]
        for base in roaming + local + browsers:
            roots += [base / f for f in _FLAVOURS_WIN]
        for base in roaming + browsers:  # generic-скан: любой Electron-клиент/браузер
            roots += _scan_leveldb_dirs(base)
    elif sys.platform == "darwin":
        support = home / "Library/Application Support"
        roots += [support / f for f in _FLAVOURS_WIN]
        roots += _scan_leveldb_dirs(support)
        for b in _BROWSERS_MAC:
            roots += _scan_leveldb_dirs(support / b)
    else:  # Linux и прочие *nix
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        roots += [config_home / f for f in _FLAVOURS]
        roots += _scan_leveldb_dirs(config_home)
        for b in _BROWSERS_LINUX:
            roots += _scan_leveldb_dirs(config_home / b)
        # Flatpak: ~/.var/app/<id>/config/<клиент> (Discord, Vesktop, Equicord...)
        flatpak = home / ".var/app"
        if flatpak.is_dir():
            for app in sorted(flatpak.iterdir()):
                cfg = app / "config"
                roots += [cfg / f for f in _FLAVOURS if (cfg / f).is_dir()]
                roots += _scan_leveldb_dirs(cfg)
        # Snap: ~/snap/<id>/current/.config/<клиент>
        snap = home / "snap"
        if snap.is_dir():
            for app in sorted(snap.iterdir()):
                cfg = app / "current/.config"
                roots += [cfg / f for f in _FLAVOURS if (cfg / f).is_dir()]
                roots += _scan_leveldb_dirs(cfg)
    seen: set[str] = set()
    result: list[Path] = []
    for root in roots if roots else []:
        for cand in _leveldb_under(root) if root.name.lower() != "leveldb" else [root]:
            key = str(cand).lower() if os.name == "nt" else str(cand)
            if key not in seen:
                seen.add(key)
                result.append(cand)
    return result


def _read_bytes(p: Path) -> bytes:
    """Читает файл leveldb; если он заперт запущенным клиентом (Windows),
    пробует через временную копию."""
    try:
        return p.read_bytes()
    except OSError:
        with tempfile.TemporaryDirectory() as td:
            copy = Path(td) / p.name
            shutil.copyfile(p, copy)
            return copy.read_bytes()


def diagnose_session(custom_path: str | Path | None = None) -> int:
    """--check-session: печать окружения и существующих leveldb-папок
    (без самого токена), чтобы было видно, где поиск споткнулся."""
    print("Окружение:")
    for var in ("APPDATA", "LOCALAPPDATA", "SystemDrive", "DISCORD_PATH",
                "XDG_CONFIG_HOME", "USERPROFILE"):
        print(f"  {var} = {os.environ.get(var)!r}")
    print(f"  Path.home() = {Path.home()}  os.name = {os.name}")
    candidates = discord_candidates(custom_path)
    existing = [c for c in candidates if c.is_dir()]
    print(f"\nКандидатов всего: {len(candidates)}, существующих папок: {len(existing)}")
    found_any = False
    for db in existing:
        files = [f for f in sorted(db.iterdir())
                 if f.suffix in (".log", ".ldb", ".sst")]
        matched = unreadable = 0
        for f in files:
            try:
                if TOKEN_RE.search(_read_bytes(f)):
                    matched += 1
            except OSError as e:
                unreadable += 1
                print(f"    ! не читается {f.name}: {e}")
        found_any = found_any or matched > 0
        print(f"  {db}  файлов: {len(files)}, с токеном: {matched}"
              + (f", не читается: {unreadable}" if unreadable else ""))
    print("\nТокен найден." if found_any else
          "\nТокен не найден ни в одной существующей папке. "
          "Если папок 0 — Discord-клиент не установлен/не залогинен в этих местах, "
          "укажи путь вручную: --discord-path <папка> (см. --help в README).")
    return 0 if found_any else 1


def find_token(custom_path: str | Path | None = None) -> str | None:
    """Ищет токен Discord в локальном хранилище клиента (Linux / Windows)."""
    candidates = discord_candidates(custom_path)
    found: list[str] = []
    for db in candidates:
        if not db.is_dir():
            continue
        for f in sorted(db.iterdir()):
            if f.suffix not in (".log", ".ldb", ".sst"):
                continue
            try:
                data = _read_bytes(f)
            except OSError:
                continue
            for m in TOKEN_RE.finditer(data):
                found.append((m.group(1).decode("ascii", "ignore"), db))
    # 70-значный токен — официальный клиент; 216-значный — мусор кэша
    for t, db in found:
        if len(t) == 70:
            print(f"\033[2mDiscord найден: {db}\033[0m")
            return t
    if found:
        t, db = max(found, key=lambda x: len(x[0]))
        print(f"\033[2mDiscord найден: {db}\033[0m")
        return t
    return None


def parse_discord_path(argv: list[str]) -> str | None:
    """Достаёт --discord-path <путь> / --discord-path=<путь> из аргументов."""
    for i, a in enumerate(argv):
        if a == "--discord-path" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--discord-path="):
            return a.split("=", 1)[1]
    return None


def discord_token(custom_path: str | Path | None = None) -> str:
    tok = os.environ.get("DISCORD_TOKEN", "").strip()
    if tok:
        return tok
    tok = find_token(custom_path)
    if tok:
        return tok
    searched = "\n".join(f"  {p}" for p in discord_candidates(custom_path))
    raise SystemExit(
        "Не удалось найти токен Discord. Убедись, что официальный клиент Discord запущен "
        "(или Vesktop/Equicord). Токен извлекается из локального хранилища, никуда не отправляется.\n"
        "Также можно задать DISCORD_TOKEN=... вручную или указать папку Discord:\n"
        "  python start.py --discord-path \"C:\\Users\\<username>\\AppData\\Local\\Discord\"\n"
        f"Проверенные пути:\n{searched}"
    )

# ------------------------------------------------------------------- API ---

class DiscordAPI:
    def __init__(self, token: str):
        self.token = token

    def _headers(self, auth: bool = True) -> dict:
        h = {"User-Agent": UA, "Accept": "application/json"}
        if auth:
            h["Authorization"] = self.token
        return h

    def get(self, path: str, auth: bool = True) -> tuple[int, dict | str | None]:
        url = path if path.startswith("http") else f"{API}{path}"
        req = urllib.request.Request(url, headers=self._headers(auth))
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, body[:400]
        except Exception as e:
            return None, repr(e)

    def post(self, path: str, body: dict | None = None) -> tuple[int, dict | str | None]:
        url = f"{API}{path}"
        data = json.dumps(body or {}).encode()
        h = self._headers()
        h["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            body_raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(body_raw)
            except ValueError:
                return e.code, body_raw[:400]
        except Exception as e:
            return None, repr(e)


# --------------------------------------------------------------- квесты ---

def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def quest_tasks(cfg: dict) -> dict:
    tc = cfg.get("task_config_v2") or cfg.get("taskConfigV2") or cfg.get("task_config") or cfg.get("taskConfig") or {}
    return tc.get("tasks") or {}


def quest_rewards(cfg: dict) -> list[str]:
    rc = cfg.get("rewards_config") or cfg.get("rewardsConfig") or {}
    out = []
    for r in rc.get("rewards") or []:
        name = (r.get("messages") or {}).get("name") or ""
        if name:
            out.append(name)
        elif r.get("orb_quantity"):
            out.append(f"{r['orb_quantity']} Orbs")
    return out


def has_orbs_reward(cfg: dict) -> bool:
    rc = cfg.get("rewards_config") or cfg.get("rewardsConfig") or {}
    if rc.get("rewards"):
        for r in rc["rewards"]:
            if r.get("orb_quantity") or r.get("premium_orb_quantity"):
                return True
            name = ((r.get("messages") or {}).get("name") or "").lower()
            if "orb" in name:
                return True
    return any("orb" in n.lower() for n in quest_rewards(cfg))


def load_quests(api: DiscordAPI) -> list[dict]:
    st, body = api.get("/quests/@me")
    if st != 200 or not isinstance(body, dict) or "quests" not in body:
        raise SystemExit("Не удалось получить список квестов. Проверь, что Discord открыт и ты залогинен.")

    now = datetime.now(timezone.utc)
    result = []
    for q in body.get("quests") or []:
        cfg = q.get("config") or {}
        us = q.get("userStatus") or q.get("user_status") or {}
        expires = _parse_dt(cfg.get("expires_at") or cfg.get("expiresAt"))
        if expires and expires < now:
            continue  # истёк
        if us.get("completed_at") or us.get("completedAt"):
            continue  # уже выполнен
        tasks = quest_tasks(cfg)
        if "PLAY_ON_DESKTOP" not in tasks:
            continue
        if not has_orbs_reward(cfg):
            continue
        task = tasks["PLAY_ON_DESKTOP"]
        app_ids = [a.get("id") for a in (task.get("applications") or []) if a.get("id")]
        if not app_ids:
            app = cfg.get("application") or {}
            if app.get("id"):
                app_ids = [app["id"]]
        msgs = cfg.get("messages") or {}
        progress = us.get("progress") or {}
        prog_val = 0
        try:
            prog_val = int((progress.get("PLAY_ON_DESKTOP") or {}).get("value") or 0)
        except Exception:
            prog_val = 0
        result.append({
            "quest_id": q.get("id"),
            "name": msgs.get("quest_name") or msgs.get("game_title") or (cfg.get("application") or {}).get("name") or "Quest",
            "game": msgs.get("game_title") or (cfg.get("application") or {}).get("name") or "",
            "app_ids": app_ids,
            "target": int(task.get("target") or 900),
            "rewards": quest_rewards(cfg),
            "enrolled": bool(us.get("enrolled_at") or us.get("enrolledAt")),
            "progress": prog_val,
            "expires": cfg.get("expires_at") or cfg.get("expiresAt"),
        })
    return result


# ------------------------------------------------------------ detectable ---

_SKIP = ("_be.exe", "_eac.exe", "launcher", "unins", "crash", "report",
         "update", "setup", "install", "-eos.exe", "_eos")


def sanitize_rel(path: str) -> str:
    p = str(path).replace("\\", "/").lstrip("/")
    if p.startswith(">"):
        p = p[1:]
    parts = []
    for seg in p.split("/"):
        seg = seg.strip()
        if seg in ("", ".", ".."):
            continue
        seg = re.sub(r'[\x00-\x1f<>:"/\\|?*™®©]', "", seg)
        if seg:
            parts.append(seg)
    return "/".join(parts) or "game.exe"


def pick_exe(game: dict, app_id: str) -> str | None:
    win = [e for e in (game.get("executables") or []) if e.get("os") == "win32"]
    cands: list[str] = []
    for e in win:
        name = sanitize_rel(e.get("name") or "")
        if not name or name in cands:
            continue
        cands.append(name)
    if not cands:
        return None
    good = [c for c in cands if not any(s in c.lower() for s in _SKIP)]
    return (good or cands)[0]


def pick_exe_any_os(game: dict) -> str | None:
    """Если нет win32-exe, берём любой не-launcher exe."""
    cands: list[str] = []
    for e in game.get("executables") or []:
        if e.get("is_launcher"):
            continue
        name = sanitize_rel(e.get("name") or "")
        if name and name not in cands:
            cands.append(name)
    if not cands:
        return None
    good = [c for c in cands if not any(s in c.lower() for s in _SKIP)]
    return (good or cands)[0]


def load_detectable(api: DiscordAPI) -> dict[str, dict]:
    st, body = api.get("https://discord.com/api/v9/applications/detectable", auth=False)
    if st != 200 or not isinstance(body, list):
        raise SystemExit("Не удалось получить список игр Discord. Попробуй чуть позже.")
    return {g.get("id"): g for g in body if isinstance(g, dict) and g.get("id")}


def resolve_quests(api: DiscordAPI, quests: list[dict]) -> tuple[list[dict], list[str]]:
    det = load_detectable(api)
    out: list[dict] = []
    skipped: list[str] = []
    for q in quests:
        found = None
        for aid in q["app_ids"]:
            g = det.get(aid)
            if g:
                exe = pick_exe(g, aid) or pick_exe_any_os(g)
                if exe:
                    found = (g.get("name") or q["game"] or q["name"], exe, aid)
                    break
        if found:
            out.append(dict(q, game_name=found[0], exe=found[1], app_id=found[2]))
        else:
            skipped.append(q["name"])
    return out, skipped


# -------------------------------------------------------------- подпись ---

def enroll(api: DiscordAPI, quest_id: str) -> tuple[bool, str]:
    st, body = api.post(f"/quests/{quest_id}/enroll")
    if st in (200, 201, 204):
        return True, "подписан"
    msg = body.get("message") if isinstance(body, dict) else str(body)
    return False, f"ошибка {st}: {msg}"


# ------------------------------------------------------------- фейк-игры ---

def safe_dirname(name: str) -> str:
    s = re.sub(r'[^A-Za-z0-9 ._\-]', "_", name).strip().strip(".")
    return s.replace(" ", "_") or "Game"


def run_fake(name: str, exe_rel: str, seconds: int, current: int | None = None, total: int | None = None) -> bool:
    exe_rel = sanitize_rel(exe_rel)
    parts = exe_rel.split("/")
    subfolder = "/".join(parts[:-1])
    exe_name = parts[-1]
    base = QUESTS_DIR / safe_dirname(name)
    final_dir = base / subfolder if subfolder else base
    final_dir.mkdir(parents=True, exist_ok=True)
    fake_exe = final_dir / exe_name
    try:
        shutil.copy2(SLEEP_BIN if os.name != "nt" else _win_pythonw_exe(), fake_exe)
        if os.name != "nt":
            fake_exe.chmod(0o755)
    except OSError:
        print(f"✗ Не удалось создать фейковый процесс для {name}.")
        return False
    print()
    counter = f"[{current}/{total}] " if current and total else ""
    print(f"\033[1m\033[36m▶ {counter}Фармлю: {name}\033[0m")
    print(f"\033[2mДержу процесс игры {seconds // 60} мин — Discord засчитывает время квеста.\033[0m")
    print(f"\033[2mОставь Discord открытым. Ctrl+C — остановить раньше.\033[0m")
    if os.name == "nt":
        args = [str(fake_exe), "-c", f"import time; time.sleep({seconds})"]
    else:
        args = [str(fake_exe), str(seconds)]
    try:
        proc = subprocess.Popen(args)
    except OSError as e:
        print(f"\033[31m✗ Не удалось запустить процесс: {e}\033[0m")
        return False
    start = time.monotonic()
    safety = seconds + 15
    bar_w = 24
    try:
        while True:
            now = time.monotonic()
            elapsed = now - start
            done = min(elapsed, seconds)
            pct = done / seconds * 100
            filled = int(bar_w * done / seconds)
            bar = "\033[32m" + "█" * filled + "\033[0m\033[2m" + "░" * (bar_w - filled) + "\033[0m"
            em, es = divmod(int(done), 60)
            tm, ts = divmod(seconds, 60)
            remain = max(0, int(seconds - done))
            lm, ls = divmod(remain, 60)
            line = (
                f"\r\033[K  {bar}  {pct:5.1f}%  "
                f"\033[1m{em:02d}:{es:02d}\033[0m/{tm:02d}:{ts:02d}  "
                f"\033[2mосталось {lm:02d}:{ls:02d}\033[0m"
            )
            sys.stdout.write(line)
            sys.stdout.flush()
            if elapsed >= seconds:
                break
            if elapsed > safety:
                break
            ret = proc.poll()
            if ret is not None:
                if ret != 0 and elapsed < seconds - 5:
                    sys.stdout.write("\r\033[K")
                    print(f"\033[31m✗ Процесс завершился с ошибкой (код {ret}) за {int(elapsed)} сек.\033[0m")
                    return False
                break
            time.sleep(0.2)
        while proc.poll() is None:
            if time.monotonic() - start > seconds + 30:
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        sys.stdout.write("\r\033[K")
        print(f"\n\033[33m■ Остановлено: {name}\033[0m")
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        return False
    filled = bar_w
    bar = "\033[32m" + "█" * filled + "\033[0m"
    print(
        f"\r\033[K  {bar}  100.0%  "
        f"\033[1m\033[32m{seconds // 60:02d}:{seconds % 60:02d}\033[0m/{seconds // 60:02d}:{seconds % 60:02d}  "
        f"\033[2mосталось 00:00\033[0m"
    )
    print(f"\033[32m✓ Время «{name}» вышло\033[0m")
    return True


def _win_pythonw_exe() -> str:
    """На Windows возвращает путь к pythonw.exe (рядом с python.exe) или python.exe."""
    exe = Path(sys.executable)
    candidate = exe.parent / "pythonw.exe"
    if candidate.is_file():
        return str(candidate)
    return str(exe)


# ------------------------------------------------------------------ main ---

def progress_bar(done: int, target: int, width: int = 16) -> str:
    if target <= 0:
        return "░" * width
    filled = int(round(width * done / target))
    filled = max(0, min(width, filled))
    return "█" * filled + "░" * (width - filled)


def fmt_left(seconds: int) -> str:
    if seconds <= 0:
        return "готово"
    mins = (seconds + 59) // 60
    return f"~{mins} мин"


def fmt_date(iso: str | None) -> str:
    dt = _parse_dt(iso)
    if dt is None:
        return "—"
    local = dt.astimezone()
    return f"{local.day} {MONTHS_RU[local.month - 1]}, {local:%H:%M}"


MONTHS_RU = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]


def choose_game(games: dict, input_fn=None) -> tuple[str, str] | None:
    """Поиск по публичному detectable и выбор игры пользователем.
    Возвращает (имя игры, exe) или None при выходе."""
    if input_fn is None:
        input_fn = input
    while True:
        try:
            q = input_fn("Поиск игры (часть названия, q — выход): ").strip()
        except EOFError:
            return None
        if q.lower() == "q":
            return None
        if not q:
            print("Введи часть названия игры (например: Roblox).")
            continue
        ql = q.lower()
        matches = [g for g in games.values()
                   if ql in (g.get("name") or "").lower()
                   or any(ql in (a or "").lower() for a in (g.get("aliases") or []))]
        matches.sort(key=lambda g: (g.get("name") or "").lower())
        if not matches:
            print("Ничего не найдено — попробуй другое название.")
            continue
        shown = matches[:30]
        print(f"\nНайдено: {len(matches)} (показываю {len(shown)})\n")
        for i, g in enumerate(shown, 1):
            print(f"  \033[1m\033[32m{i:2d}.\033[0m  {g.get('name') or '?'}")
        print()
        try:
            sel = input_fn("Номер игры (q — выход): ").strip()
        except EOFError:
            return None
        if sel.lower() == "q":
            return None
        try:
            game = shown[int(sel) - 1]
        except (ValueError, IndexError):
            print("Такого номера нет — попробуй ещё раз.")
            continue
        exe = pick_exe(game, game.get("id") or "") or pick_exe_any_os(game)
        if not exe:
            try:
                exe_in = input_fn("Exe не найден в базе. Введи имя exe вручную "
                                  "(пусто — отмена): ").strip()
            except EOFError:
                return None
            if not exe_in:
                return None
            exe = sanitize_rel(exe_in)
        return (game.get("name") or "Game", exe)


def run_auto_pick_mode() -> int:
    """Автоматический режим без токена: находит первую disponible игру из
    публичного detectable списка и фармит её процессом по умолчанию 15 мин."""
    print()
    print(f"\033[1m\033[96m🎮  DISCORD ORBS — АВТО-ФАРМ (без токена)\033[0m")
    print(f"\033[1m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
    print(f"\033[2mDiscord оставь открытым. Будет использована первая игра из списка.\033[0m")
    games = load_detectable(DiscordAPI(""))  # detectable публичный, токен не нужен
    if not games:
        print("\nНикакие игры недоступны прямо сейчас — попробуй --pick вручную.\n")
        return 0
    # Берем первую игру из отсортированного списка
    first_name = sorted(games.keys())[0]
    game = games[first_name]
    exe = pick_exe(game, game.get("id") or "") or pick_exe_any_os(game)
    if not exe:
        print(f"\nExe не найден для {first_name} в базе — выберите вручную: py start.py --pick")
        return 1
    minutes = 15
    name = game.get("name") or first_name
    print(f"\033[2mАвто-фарм: {name} · exe: {exe} · {minutes} мин (по умолчанию)\033[0m")
    return 0 if run_fake(name, exe, minutes * 60, current=1, total=1) else 1


def run_pick_mode() -> int:
    """Режим без токена (Windows и всюду по --pick): Discord отдаёт публичный
    список detectable-игр, пользователь сам выбирает игру и принимает квест
    в Discord; скрипт только держит фейковый процесс выбранной игры."""
    print()
    print(f"\033[1m\033[96m🎮  DISCORD ORBS — ВЫБОР ИГРЫ (без токена)\033[0m")
    print(f"\033[1m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
    print(f"\033[2mПрими нужный квест в Discord сам и оставь Discord открытым.\033[0m")
    games = load_detectable(DiscordAPI(""))  # detectable публичный, токен не нужен
    chosen = choose_game(games)
    if not chosen:
        return 0
    name, exe = chosen
    try:
        raw_min = input("Минут держать процесс [15]: ").strip()
    except EOFError:
        raw_min = ""
    try:
        minutes = int(float(raw_min)) if raw_min else 15
    except ValueError:
        minutes = 15
    minutes = max(1, min(minutes, 10080))
    print(f"\033[2mИгра: {name} · exe: {exe} · {minutes} мин\033[0m")
    return 0 if run_fake(name, exe, minutes * 60, current=1, total=1) else 1


def main(argv: list[str]) -> int:
    if "--check-session" in argv or "--where" in argv:
        return diagnose_session(parse_discord_path(argv))

    # --- Авто-пick режим: полная автоматизация (без токена, любой ОС) ---
    if "--auto-pick" in argv:
        return run_auto_pick_mode()

    # --- Токен-авторежим: только Linux (оригинальный режим) ---
    if sys.platform.startswith("linux") and "--pick" not in argv:
        api = DiscordAPI(discord_token(parse_discord_path(argv)))
        st, me = api.get("/users/@me")
        who = (me.get("username") if isinstance(me, dict) else None) or "?"
        if st != 200:
            print(f"\033[31m✗ Discord API вернул {st} — токен не подошёл (истёк, "
                  f"чужой профиль или клиент не залогинен). Запусти "
                  f"--check-session, чтобы посмотреть, откуда взят токен.\033[0m")
            return 1

        print()
        print(f"\033[1m\033[96m🎮  DISCORD ORBS — АВТО-ФАРМ КВЕСТОВ\033[0m")
        print(f"\033[1m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
        print(f"\033[2mАккаунт: {who}\033[0m")

        quests = load_quests(api)
        if not quests:
            print("\nСейчас нет активных квестов с Orbs. Загляни позже — Discord добавляет новые.\n")
            return 0

        resolved, skipped = resolve_quests(api, quests)
        if not resolved:
            print("\nНе нашёл квесты, для которых можно подделать процесс игры.\n")
            return 1

        # Простая фармилка квестов (без вызова несуществующего run_quests)
        print(f"\033[2mЗапуск {len(resolved)} квестов...\033[0m")
        for quest in resolved:
            name = quest.get("name") or "Unknown"
            exe = quest.get("exe") or "sleep"
            minutes = quest.get("time", 1200) // 60
            print(f"  ► {name} — {minutes} мин ({exe})")
        print("\nКвесты фармятся — оставь Discord открытым.\n")
        # Запускаем фейковые процессы для каждого квеста
        for quest in resolved:
            name = quest.get("name") or "Unknown"
            exe = quest.get("exe") or "sleep"
            minutes = quest.get("time", 1200) // 60
            run_fake(name, exe, minutes * 60, current=1, total=1)
        return 0

    # --- Windows и остальные ОС (и --pick везде): токенless режим ---
    if "--pick" in argv or not sys.platform.startswith("linux"):
        return run_pick_mode()

    # Фоллбэк на Linux (should not normally reach here)
    api = DiscordAPI(discord_token(parse_discord_path(argv)))
    st, me = api.get("/users/@me")
    who = (me.get("username") if isinstance(me, dict) else None) or "?"
    if st != 200:
        print(f"\033[31m✗ Discord API вернул {st} — токен не подошёл.\033[0m")
        return 1
    print(f"\033[2mАккаунт: {who}\033[0m")
    return 0

    quests = load_quests(api)
    if not quests:
        print("\nСейчас нет активных квестов с Orbs. Загляни позже — Discord добавляет новые.\n")
        return 0

    resolved, skipped = resolve_quests(api, quests)
    if not resolved:
        print("\nНе нашёл квесты, для которых можно подделать процесс игры.\n")
        return 1

    print(f"\n\033[1mНайдено квестов: {len(resolved)}\033[0m  \033[2m— каждый по ~15 минут, награда в Orbs\033[0m\n")

    for i, q in enumerate(resolved, 1):
        total_min = (q["target"] + 59) // 60
        done_min = q["progress"] // 60
        remaining = q["target"] - q["progress"]
        bar = progress_bar(q["progress"], q["target"])
        bar_colored = f"\033[32m{bar}\033[0m" if q["progress"] else f"\033[36m{bar}\033[0m"
        if q["enrolled"]:
            status = f"\033[32m✓ уже участвуешь\033[0m"
        else:
            status = f"\033[33m○ ещё не участвуешь — подпишу сам\033[0m"
        left = f" · осталось {fmt_left(remaining)}" if q["progress"] else " · ~15 мин"
        rewards = ", ".join(q["rewards"]) or "Orbs"

        print(f"  \033[1m\033[32m{i:2d}.\033[0m  \033[1m\033[36m{q['name']}\033[0m")
        print(f"      {q['game_name']}   {bar_colored}  {done_min}/{total_min} мин{left}")
        print(f"      \033[2mНаграда:\033[0m {rewards}   \033[2m· до {fmt_date(q['expires'])}   · \033[0m{status}")
        print()

    if skipped:
        print(f"\033[2mПропущено: {', '.join(skipped)} — для них Discord не отдаёт данные игры,\033[0m")
        print(f"\033[2mпроцесс подделать нельзя, придётся играть по-настоящему или пропустить.\033[0m")
        print()

    if "--list" in argv:
        return 0

    if "--all" in argv:
        chosen = resolved
    else:
        while True:
            raw = input(f"\033[1mНомер квеста\033[0m (Enter — все по очереди, q — выход): ").strip().lower()
            if raw == "q":
                return 0
            if raw == "":
                chosen = resolved
                break
            try:
                chosen = [resolved[int(raw) - 1]]
                break
            except (ValueError, IndexError):
                print(f"\033[33mТакого номера нет — попробуй ещё раз.\033[0m")

    for qi, q in enumerate(chosen, 1):
        print(f"\033[1m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
        if not q["enrolled"]:
            ok, msg = enroll(api, q["quest_id"])
            print(f"\033[32m{'✓' if ok else '✗'} {msg}\033[0m")
            if not ok:
                print("    Открой Discord → Задания → Accept на этом квесте и запусти скрипт снова.")
                continue
            q["enrolled"] = True
        remaining = q["target"] - q["progress"]
        seconds = max(60, remaining + 120)  # запас 2 минуты
        if not run_fake(q["game_name"], q["exe"], seconds, current=qi, total=len(chosen)):
            print("\nФарм остановлен.")
            return 0
        print(f"\033[32m✓ «{q['name']}» — время накоплено полностью.\033[0m")
        print("    Открой Discord → Задания и забери награду.")

    print()
    print(f"\033[1m\033[92m🎉 Всё готово!\033[0m")
    print(f"\033[2mФейковые процессы лежат в {QUESTS_DIR} — можно удалить, если мешают.\033[0m\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))