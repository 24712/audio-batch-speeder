from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

__version__ = "0.7.0"

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".mp4", ".webm"}
PLAYLIST_EXTS = {".m3u", ".m3u8", ".pls", ".xspf", ".wpl", ".asx", ".wax", ".txt", ".cue"}

STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_UNSUPPORTED = "unsupported"


@dataclass
class PlaylistEntry:
    index: int
    title: str
    raw_path: str
    duration: float | None = None
    status: str = STATUS_OK
    message: str = ""
    resolved: Path | None = None
    extra: dict = field(default_factory=dict)


def detect_format(path: Path, text: str) -> str:
    """يكشف صيغة القائمة من الامتداد أولاً ثم من أول بايتات المحتوى."""
    ext = path.suffix.lower()
    by_ext = {
        ".m3u": "m3u", ".m3u8": "m3u", ".pls": "pls", ".xspf": "xspf",
        ".wpl": "wpl", ".asx": "asx", ".wax": "asx", ".cue": "cue", ".txt": "txt",
    }
    head = text.lstrip()[:400].lower()
    if ext == ".cue" or head.startswith("rem ") and "track" in head:
        return "cue"
    if head.startswith("#extm3u"):
        return "m3u"
    if head.startswith("[playlist]"):
        return "pls"
    if "<playlist" in head:
        return "xspf"
    if "<wpl" in head:
        return "wpl"
    if "<asx" in head:
        return "asx"
    if head.startswith("file ") and "track" in head:
        return "cue"
    guessed = by_ext.get(ext)
    if guessed and guessed != "txt":
        return guessed
    return "txt"


def _clean(value: str) -> str:
    return (value or "").strip().strip('"').strip("'")


def _parse_m3u(text: str) -> list[PlaylistEntry]:
    entries: list[PlaylistEntry] = []
    pending_title = ""
    pending_dur: float | None = None
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        if raw.upper().startswith("#EXTINF:"):
            payload = raw.split(":", 1)[1]
            dur_part, _, title_part = payload.partition(",")
            try:
                pending_dur = float(dur_part.strip())
            except ValueError:
                pending_dur = None
            pending_title = _clean(title_part)
            continue
        if raw.startswith("#"):
            continue
        path = _clean(raw)
        if not path:
            continue
        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                title=pending_title or Path(path.replace("\\", "/")).name,
                raw_path=path,
                duration=pending_dur,
            )
        )
        pending_title = ""
        pending_dur = None
    return entries


def _parse_pls(text: str) -> list[PlaylistEntry]:
    files: dict[int, str] = {}
    titles: dict[int, str] = {}
    lengths: dict[int, float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("[") or line.startswith(";") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = _clean(value)
        m = re.match(r"file(\d+)$", key)
        if m:
            files[int(m.group(1))] = value
            continue
        m = re.match(r"title(\d+)$", key)
        if m:
            titles[int(m.group(1))] = value
            continue
        m = re.match(r"length(\d+)$", key)
        if m:
            try:
                lengths[int(m.group(1))] = float(value)
            except ValueError:
                pass
    entries: list[PlaylistEntry] = []
    for idx in sorted(files):
        path = files[idx]
        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                title=titles.get(idx) or Path(path.replace("\\", "/")).name,
                raw_path=path,
                duration=lengths.get(idx),
            )
        )
    return entries


def _xml_root(text: str) -> ET.Element | None:
    try:
        return ET.fromstring(text.strip().encode("utf-8"))
    except Exception:
        return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(node: ET.Element, name: str) -> str:
    for child in node:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def _parse_xspf(text: str) -> list[PlaylistEntry]:
    root = _xml_root(text)
    if root is None:
        return []
    entries: list[PlaylistEntry] = []
    for node in root.iter():
        if _local(node.tag) != "track":
            continue
        location = _child_text(node, "location")
        if not location:
            continue
        dur_text = _child_text(node, "duration")
        duration = None
        if dur_text:
            try:
                duration = float(dur_text) / 1000.0
            except ValueError:
                duration = None
        title = _child_text(node, "title") or Path(location.replace("\\", "/")).name
        entries.append(
            PlaylistEntry(index=len(entries) + 1, title=title, raw_path=location, duration=duration)
        )
    return entries


def _parse_wpl(text: str) -> list[PlaylistEntry]:
    root = _xml_root(text)
    if root is None:
        return []
    entries: list[PlaylistEntry] = []
    for node in root.iter():
        if _local(node.tag) != "media":
            continue
        src = node.attrib.get("src") or node.attrib.get("Src") or ""
        src = _clean(src)
        if not src:
            continue
        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                title=Path(src.replace("\\", "/")).name,
                raw_path=src,
            )
        )
    return entries


def _parse_asx(text: str) -> list[PlaylistEntry]:
    root = _xml_root(text)
    if root is None:
        return []
    entries: list[PlaylistEntry] = []
    for entry in root.iter():
        if _local(entry.tag) != "entry":
            continue
        href = ""
        title = ""
        duration = None
        for child in entry.iter():
            name = _local(child.tag)
            if name == "ref":
                href = child.attrib.get("href") or child.attrib.get("HREF") or (child.text or "")
            elif name == "title":
                title = (child.text or "").strip()
            elif name == "duration":
                try:
                    duration = float((child.text or "").strip())
                except ValueError:
                    duration = None
        href = _clean(href)
        if not href:
            continue
        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                title=title or Path(href.replace("\\", "/")).name,
                raw_path=href,
                duration=duration,
            )
        )
    return entries


def _parse_txt(text: str) -> list[PlaylistEntry]:
    entries: list[PlaylistEntry] = []
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        path = _clean(raw)
        entries.append(
            PlaylistEntry(index=len(entries) + 1, title=Path(path.replace("\\", "/")).name, raw_path=path)
        )
    return entries


def _cue_time_to_seconds(value: str) -> float | None:
    m = re.match(r"(\d+):(\d+):(\d+)", value.strip())
    if not m:
        return None
    mm, ss, ff = (int(g) for g in m.groups())
    return mm * 60 + ss + ff / 75.0


def _parse_cue(text: str) -> list[PlaylistEntry]:
    """CUE غير مدعوم للتقسيم في v0.7: كل مقطع يظهر صراحة كـ unsupported برسالة واضحة."""
    entries: list[PlaylistEntry] = []
    current_file = ""
    current_title = ""
    for line in text.splitlines():
        stripped = line.strip()
        upper = stripped.upper()
        if upper.startswith("FILE "):
            m = re.match(r'FILE\s+"?([^"]+)"?\s+\w+', stripped, re.IGNORECASE)
            if m:
                current_file = _clean(m.group(1))
            continue
        if upper.startswith("TRACK "):
            if current_title or entries:
                pass
            current_title = ""
            continue
        if upper.startswith("TITLE "):
            current_title = _clean(stripped[6:])
            continue
        if upper.startswith("INDEX 01"):
            seconds = _cue_time_to_seconds(stripped[8:])
            entries.append(
                PlaylistEntry(
                    index=len(entries) + 1,
                    title=current_title or f"مقطع {len(entries) + 1}",
                    raw_path=current_file,
                    duration=seconds,
                    status=STATUS_UNSUPPORTED,
                    message="CUE غير مدعوم في v0.7 (تقسيم ملف واحد بمواقيت INDEX لم يُنفَّذ بعد) — المقطع اتسجل صراحة ولم يُتجاهل.",
                )
            )
            current_title = ""
    return entries


PARSERS = {
    "m3u": _parse_m3u,
    "pls": _parse_pls,
    "xspf": _parse_xspf,
    "wpl": _parse_wpl,
    "asx": _parse_asx,
    "txt": _parse_txt,
    "cue": _parse_cue,
}


def load_playlist(path: Path, allowed_exts: set[str] | None = None) -> tuple[str, list[PlaylistEntry]]:
    """يقرأ ملف قائمة ويحل مساراته نسبةً لمجلد القائمة. يعيد (الصيغة, المدخلات)."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    fmt = detect_format(path, text)
    parser = PARSERS.get(fmt, _parse_txt)
    entries = parser(text)
    base = path.parent
    allowed = allowed_exts or AUDIO_EXTS

    for entry in entries:
        if entry.status == STATUS_UNSUPPORTED:
            continue
        raw = entry.raw_path.replace("\\", "/")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = base / raw
        try:
            candidate = candidate.expanduser()
        except Exception:
            pass
        ext = candidate.suffix.lower()
        if ext and ext not in allowed:
            entry.status = STATUS_UNSUPPORTED
            entry.message = f"امتداد غير مدعوم: {ext}"
            continue
        if candidate.exists() and candidate.is_file():
            entry.resolved = candidate.resolve()
            entry.status = STATUS_OK
        else:
            entry.status = STATUS_MISSING
            entry.message = f"الملف غير موجود: {candidate}"
    return fmt, entries


def summarize(entries: list[PlaylistEntry]) -> dict[str, int]:
    counts = {STATUS_OK: 0, STATUS_MISSING: 0, STATUS_UNSUPPORTED: 0}
    for entry in entries:
        counts[entry.status] = counts.get(entry.status, 0) + 1
    return counts
