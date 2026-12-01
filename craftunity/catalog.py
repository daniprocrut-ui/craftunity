from __future__ import annotations

import re
import threading

from . import curseforge, mods
from .util import LauncherError

CLEAN = re.compile(r"[^0-9a-zа-яё]+")


def _key(text: str) -> str:
    return CLEAN.sub("", str(text or "").lower())


def _same_mod(left: dict, right: dict) -> bool:
    """Один и тот же мод в двух каталогах: совпадает название и автор."""
    left_title = _key(left.get("title"))
    right_title = _key(right.get("title"))
    if not left_title or left_title != right_title:
        return False
    left_author = _key(left.get("author"))
    right_author = _key(right.get("author"))
    if left_author and right_author:
        if left_author == right_author:
            return True
        return left_author in right_author or right_author in left_author
    return True


def _first_letter(title: str) -> str:
    for ch in str(title or "").strip():
        if ch.isalpha():
            return ch.upper()
    return "#"


def _by_letter(hits: list[dict], letter: str) -> list[dict]:
    key = (letter or "").strip().upper()
    if not key:
        return hits
    return [hit for hit in hits if _first_letter(hit.get("title")) == key]


def _search_letter(
    game_version: str,
    loader: str,
    limit: int,
    kind: str,
    alphabet: str,
) -> dict:
    """Подборка самых популярных, отобранная по первой букве названия.

    Modrinth и CurseForge не умеют сортировку по алфавиту, поэтому берём
    несколько страниц популярных и оставляем только нужную букву.
    """
    letter = (alphabet or "").strip().upper()
    page_size = 50
    max_pages = 4
    found: list[dict] = []
    total_seen = 0
    error = ""
    for page in range(max_pages):
        if len(found) >= limit:
            break
        offset = page * page_size
        try:
            data = mods.search(
                "",
                game_version,
                loader,
                limit=page_size,
                offset=offset,
                sort="downloads",
                kind=kind,
            )
        except LauncherError as exc:
            error = str(exc)
            break
        hits = data.get("hits") or []
        total_seen = int(data.get("total") or total_seen)
        if not hits:
            break
        for hit in hits:
            item = dict(hit)
            item["source"] = "modrinth"
            found.append(item)
        if total_seen and offset + page_size >= total_seen:
            break
    if curseforge.available():
        try:
            data = curseforge.search("", game_version, loader, limit=50, offset=0, sort="downloads", kind=kind)
            for hit in data.get("hits") or []:
                item = dict(hit)
                found.append(item)
        except LauncherError as exc:
            error = error or str(exc)

    picked = _by_letter(found, letter)
    seen: set[str] = set()
    unique: list[dict] = []
    for hit in picked:
        pid = str(hit.get("project_id") or hit.get("id") or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        unique.append(hit)

    payload = {
        "hits": unique[: max(1, int(limit))],
        "total_hits": len(unique),
        "offset": 0,
        "limit": limit,
        "alphabet": letter,
        "scanned": len(found),
        "curseforge": {"enabled": curseforge.available()},
    }
    payload["total"] = payload["total_hits"]
    if error:
        payload["warning"] = error
    return payload


LOADER_TAGS = {"fabric": "fabric", "forge": "forge", "neoforge": "neoforge", "quilt": "quilt"}


def _fits(hit: dict, game_version: str, loader: str) -> bool:
    """Есть ли у карточки файл именно под нашу версию игры и загрузчик.

    Modrinth отдаёт версии уже отфильтрованными, CurseForge — все: в gameVersions
    файла лежат и версия игры, и тег загрузчика.
    """
    if hit.get("source") != "curseforge":
        return True
    tag = LOADER_TAGS.get(loader, loader)
    if not tag:
        return True
    versions = hit.get("versions") or []
    if not versions:
        return True
    # Числовой код загрузчика есть только в file_loaders.
    loaders = hit.get("file_loaders") or []
    if not loaders:
        return True
    return any(
        str(entry.get("gameVersion") or "") == game_version
        for entry in versions
    ) and any({"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}.get(tag) == code for code in loaders)


def search_all(
    query: str,
    game_version: str,
    loader: str,
    limit: int = 20,
    offset: int = 0,
    sort: str = "relevance",
    kind: str = "mod",
    alphabet: str = "",
) -> dict:
    """Поиск сразу по Modrinth и CurseForge.

    Мод, который есть в обоих каталогах, показывается один раз — вариант с Modrinth.
    """
    if alphabet:
        return _search_letter(game_version, loader, limit, kind, alphabet)

    results: dict[str, object] = {}

    def run_modrinth() -> None:
        try:
            results["modrinth"] = mods.search(
                query, game_version, loader, limit=limit, offset=offset, sort=sort, kind=kind
            )
        except LauncherError as exc:
            results["modrinth_error"] = str(exc)

    def run_curseforge() -> None:
        if not curseforge.available():
            return
        try:
            results["curseforge"] = curseforge.search(
                query, game_version, loader, limit=limit, offset=offset, sort=sort, kind=kind
            )
        except LauncherError as exc:
            results["curseforge_error"] = str(exc)

    workers = [threading.Thread(target=run_modrinth, daemon=True)]
    if curseforge.available():
        workers.append(threading.Thread(target=run_curseforge, daemon=True))
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)

    modrinth = results.get("modrinth") or {"hits": [], "total_hits": 0}
    curse = results.get("curseforge") or {"hits": [], "total_hits": 0}

    seen: list[dict] = []
    merged: list[dict] = []
    for hit in modrinth.get("hits") or []:
        item = dict(hit)
        item["source"] = "modrinth"
        merged.append(item)
        seen.append(item)
    dropped = 0
    for hit in curse.get("hits") or []:
        if any(_same_mod(hit, other) for other in seen):
            dropped += 1
            continue
        item = dict(hit)
        merged.append(item)
        seen.append(item)

    shown = merged[: max(1, int(limit))]
    total = int(modrinth.get("total_hits") or 0) + int(curse.get("total_hits") or 0)
    # Каталог обещает больше, чем реально отдаёт (объединение с дублями) — занижаем
    # «показать ещё» до достижимого: иначе кнопка висит на пустых страницах.
    payload = {
        "hits": shown,
        "total_hits": min(total, int(offset) + len(merged)) if total else len(shown),
        "offset": offset,
        "limit": limit,
        "curseforge": {
            "enabled": curseforge.available(),
            "found": len(curse.get("hits") or []),
            "duplicates": dropped,
        },
    }
    for item in shown:
        item["installable"] = _fits(item, game_version, loader)
    payload["total"] = payload["total_hits"]
    payload["catalog_total"] = total
    error = results.get("modrinth_error") or results.get("curseforge_error")
    if error:
        payload["warning"] = str(error)
    return payload
