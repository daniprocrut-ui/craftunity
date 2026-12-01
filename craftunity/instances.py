from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

from . import config
from .util import LauncherError

INSTANCES_DIR = "instances"
GAME_SUBDIR = ".minecraft"
INSTANCE_CFG = "instance.cfg"
DEFAULT_NAME = "Базовая"
BAD_CHARS = '<>:"/\\|?*'

_STATE_KEY = "active_instance"


def instances_dir() -> Path:
    path = config.data_dir() / INSTANCES_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def _norm(name: str) -> str:
    return unicodedata.normalize("NFC", (name or "").strip()).casefold()


def clean_name(raw: str) -> str:
    name = unicodedata.normalize("NFC", (raw or "").strip())
    name = re.sub(r"\s+", " ", name)
    if not name:
        raise LauncherError("Введите название сборки.")
    if name in (".", ".."):
        raise LauncherError("Такое название использовать нельзя.")
    for ch in BAD_CHARS:
        if ch in name:
            raise LauncherError(f'В названии нельзя использовать символ {ch}')
    if name.endswith(".") or name.endswith(" "):
        raise LauncherError("Название не может заканчиваться точкой или пробелом.")
    if len(name) > 64:
        raise LauncherError("Название длиннее 64 символов.")
    reserved = {
        "con", "prn", "aux", "nul",
        *[f"com{i}" for i in range(1, 10)],
        *[f"lpt{i}" for i in range(1, 10)],
    }
    if name.lower() in reserved:
        raise LauncherError("Такое название зарезервировано системой.")
    return name


def list_names() -> list[str]:
    root = instances_dir()
    return sorted(
        (p.name for p in root.iterdir() if p.is_dir()),
        key=lambda n: n.casefold(),
    )


def find(name: str) -> str | None:
    """Существующая сборка с тем же названием без учёта регистра."""
    key = _norm(name)
    for existing in list_names():
        if _norm(existing) == key:
            return existing
    return None


def folder(name: str) -> Path:
    return instances_dir() / name


def game_dir(name: str) -> Path:
    path = folder(name) / GAME_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cfg_path(name: str) -> Path:
    return folder(name) / INSTANCE_CFG


def read_cfg(name: str) -> dict:
    path = _cfg_path(name)
    if not path.exists():
        return {"name": name}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"name": name}
    except (OSError, ValueError):
        return {"name": name}
    data.setdefault("name", name)
    return data


def write_cfg(name: str, patch: dict | None = None) -> dict:
    data = read_cfg(name)
    if patch:
        data.update(patch)
    data["name"] = name
    data["folder"] = name
    data.setdefault("created_at", int(time.time()))
    config.save_json(_cfg_path(name), data)
    return data


def active_name() -> str:
    name = config.load_settings().get(_STATE_KEY) or ""
    if name and folder(name).is_dir():
        return name
    names = list_names()
    if not names:
        return ""
    if DEFAULT_NAME in names:
        return DEFAULT_NAME
    return names[0]


def set_active(name: str) -> dict:
    if not folder(name).is_dir():
        raise LauncherError("Сборка не найдена.")
    config.save_settings({_STATE_KEY: name})
    write_cfg(name, {"last_used": int(time.time())})
    return {"active": name}


def manifest_game() -> dict:
    """Версия и загрузчик из кэша манифеста (или из копии manifest.json)."""
    root = config.data_dir()
    for path in (root / "manifest.json", root / "manifest_cache.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("body"), str):
            try:
                data = json.loads(data["body"])
            except ValueError:
                continue
        game = (data or {}).get("game")
        if isinstance(game, dict) and game.get("version"):
            return {
                "game_version": str(game.get("version") or ""),
                "loader": str(game.get("loader") or ""),
            }
    return {}


def _current_game() -> dict:
    """Версия и загрузчик из манифеста: в настройках лежит устаревшее значение (1.20.1)."""
    settings = config.load_settings()
    manifest = manifest_game()
    version = manifest.get("game_version") or str(
        settings.get("game_version") or config.DEFAULT_GAME_VERSION
    )
    loader = manifest.get("loader") or str(settings.get("loader") or config.DEFAULT_LOADER)
    return {"game_version": version, "loader": loader}


def create(raw_name: str, copy_from: str = "") -> dict:
    name = clean_name(raw_name)
    twin = find(name)
    if twin:
        raise LauncherError(f"Сборка «{twin}» уже есть — назовите иначе.")
    target = folder(name)
    if target.exists():
        raise LauncherError("Папка с таким названием уже существует.")
    game_dir(name)
    # Новая сборка получает только модпак (его докачивает server после create).
    # Копировать моды других сборок нельзя: состав задаёт манифест.
    source_name = copy_from if (copy_from and folder(copy_from).is_dir()) else ""
    if source_name and _norm(source_name) != _norm(name):
        source = folder(source_name) / GAME_SUBDIR
        if source.is_dir():
            for entry in source.iterdir():
                # resourcepacks/shaderpacks не дублируем: тяжёлые и часто свои.
                if entry.name in ("resourcepacks", "shaderpacks"):
                    continue
                dest = game_dir(name) / entry.name
                try:
                    if entry.is_dir():
                        shutil.copytree(entry, dest, dirs_exist_ok=True)
                    else:
                        shutil.copy2(entry, dest)
                except OSError:
                    continue
    write_cfg(name, _current_game())
    return read_cfg(name)


def describe(name: str) -> dict:
    cfg = read_cfg(name)
    game = game_dir(name)
    mods = game / "mods"
    count = 0
    if mods.is_dir():
        count = len([f for f in mods.iterdir() if f.is_file() and f.suffix.lower() == ".jar"])
    return {
        "name": name,
        "folder": name,
        "path": str(game),
        "mods": count,
        "game_version": cfg.get("game_version") or config.DEFAULT_GAME_VERSION,
        "loader": cfg.get("loader") or config.DEFAULT_LOADER,
        "created_at": cfg.get("created_at") or 0,
        "last_used": cfg.get("last_used") or 0,
    }


def listing() -> dict:
    active = active_name()
    items = [describe(n) for n in list_names()]
    items.sort(key=lambda item: item["name"].casefold())
    return {"active": active, "instances": items}


def rename(old: str, raw_new: str) -> dict:
    if not folder(old).is_dir():
        raise LauncherError("Сборка не найдена.")
    name = clean_name(raw_new)
    twin = find(name)
    if twin and twin != old:
        raise LauncherError(f"Сборка «{twin}» уже есть — назовите иначе.")
    if _norm(name) == _norm(old):
        # Меняется только регистр или форма букв: True/False — одна папка для Windows.
        stamp = time.strftime("%H%M%S") + str(int(time.time() * 1000000) % 1000000)
        interim = folder("__rename-" + stamp)
        folder(old).rename(interim)
        interim.rename(folder(name))
        data = read_cfg(name)
        data.pop("folder", None)
        write_cfg(name, data)
        if config.load_settings().get(_STATE_KEY) == old:
            config.save_settings({_STATE_KEY: name})
        return describe(name)
    target = folder(name)
    if target.exists():
        raise LauncherError("Папка с таким названием уже существует.")
    folder(old).rename(target)
    data = read_cfg(name)
    data.pop("folder", None)
    write_cfg(name, data)
    if config.load_settings().get(_STATE_KEY) == old:
        config.save_settings({_STATE_KEY: name})
    return describe(name)


def remove(name: str) -> dict:
    if not folder(name).is_dir():
        # Сборки нет на диске: чистим только следы в настройках.
        settings = config.load_settings()
        if settings.get(_STATE_KEY) == name:
            config.save_settings({_STATE_KEY: ""})
        return {"removed": name, "trash": "", "active": active_name(), "missing": True}
    names = list_names()
    if len(names) <= 1:
        raise LauncherError("Нельзя удалить последнюю сборку.")
    trash = config.data_dir() / "instances-trash"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / (name + "-" + time.strftime("%Y%m%d-%H%M%S"))
    folder(name).rename(dest)
    was_active = config.load_settings().get(_STATE_KEY) == name
    if was_active:
        config.save_settings({_STATE_KEY: active_name()})
    return {"removed": name, "trash": str(dest), "active": active_name()}


def _migrate_loose_mods(name: str) -> None:
    """Ставит моды из старой общей папки внутрь сборки, если там их ещё нет."""
    legacy = config.data_dir() / "mods"
    if not legacy.is_dir():
        return
    target = game_dir(name) / "mods"
    target.mkdir(parents=True, exist_ok=True)
    for entry in list(legacy.iterdir()):
        if not entry.is_file():
            continue
        dest = target / entry.name
        if not dest.exists():
            shutil.copy2(entry, dest)


def ensure_default() -> str:
    """Переносит старую общую папку game в сборку по умолчанию."""
    root = config.data_dir()
    legacy = root / "game"
    exists = any(legacy.iterdir()) if legacy.is_dir() else False
    names = list_names()
    if not names:
        target = folder(DEFAULT_NAME)
        target.mkdir(parents=True, exist_ok=True)
        if exists:
            moved = game_dir(DEFAULT_NAME)
            if not any(moved.iterdir()):
                shutil.rmtree(moved, ignore_errors=True)
                legacy.rename(moved)
            else:
                for entry in legacy.iterdir():
                    dest = moved / entry.name
                    if dest.exists():
                        continue
                    shutil.move(str(entry), str(dest))
            if legacy.is_dir() and not os.listdir(legacy):
                os.rmdir(legacy)
        _migrate_loose_mods(DEFAULT_NAME)
        write_cfg(DEFAULT_NAME, _current_game())
        config.save_settings({_STATE_KEY: DEFAULT_NAME})
        return DEFAULT_NAME
    name = active_name()
    if name and not config.load_settings().get(_STATE_KEY):
        config.save_settings({_STATE_KEY: name})
    return name


def rehome_game_dir() -> None:
    """idempotent перенос: вызывается при старте сервера."""
    try:
        ensure_default()
    except OSError as exc:
        raise LauncherError("Не удалось подготовить папки сборок: " + str(exc))
