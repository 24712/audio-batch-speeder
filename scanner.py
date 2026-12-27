from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__version__ = "0.7.0"

VALID_SORTS = {
    "alpha_asc",
    "alpha_desc",
    "mtime_asc",
    "mtime_desc",
    "ctime_asc",
    "ctime_desc",
    "ext",
}


@dataclass
class MediaItem:
    path: Path
    size_bytes: int
    mtime: float
    ctime: float
    ext: str

    @property
    def size_mb(self) -> float:
        return self.size_bytes / (1024 * 1024)


def collect_items(
    input_dir: Path,
    input_list_file: str,
    allowed_extensions: list[str],
    sort_by: str = "alpha_asc",
    filter_ext: str | None = None,
) -> list[MediaItem]:
    """يجمع الملفات من مجلد أو قائمة نصية (.txt) ويفرزها حسب النمط المطلوب."""
    if sort_by not in VALID_SORTS:
        raise ValueError(f"طريقة فرز غير صحيحة: '{sort_by}'. المسموح: {', '.join(sorted(VALID_SORTS))}")

    exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in allowed_extensions}
    if filter_ext and filter_ext.strip():
        fe = filter_ext.strip().lower()
        fe = fe if fe.startswith(".") else f".{fe}"
        exts = {fe}

    candidate_paths: list[Path] = []
    if input_list_file and input_list_file.strip():
        list_path = Path(input_list_file.strip())
        if not list_path.exists():
            raise FileNotFoundError(f"ملف القائمة النصية غير موجود: {list_path}")
        lines = list_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in lines:
            p_str = line.strip().strip('"').strip("'")
            if not p_str or p_str.startswith("#"):
                continue
            p = Path(p_str)
            if not p.is_absolute():
                p = input_dir / p
            if p.exists() and p.is_file() and p.suffix.lower() in exts:
                candidate_paths.append(p.resolve())
    else:
        if not input_dir.exists():
            return []
        for p in input_dir.iterdir():
            if p.is_file() and p.suffix.lower() in exts:
                candidate_paths.append(p.resolve())

    items: list[MediaItem] = []
    for p in candidate_paths:
        st = p.stat()
        items.append(
            MediaItem(
                path=p,
                size_bytes=st.st_size,
                mtime=st.st_mtime,
                ctime=st.st_ctime,
                ext=p.suffix.lower(),
            )
        )

    sort_map = {
        "alpha_asc": (lambda x: x.path.name.lower(), False),
        "alpha_desc": (lambda x: x.path.name.lower(), True),
        "mtime_asc": (lambda x: x.mtime, False),
        "mtime_desc": (lambda x: x.mtime, True),
        "ctime_asc": (lambda x: x.ctime, False),
        "ctime_desc": (lambda x: x.ctime, True),
        "ext": (lambda x: (x.ext, x.path.name.lower()), False),
    }
    key_fn, reverse = sort_map[sort_by]
    items.sort(key=key_fn, reverse=reverse)
    return items


def adaptive_width(total_count: int) -> int:
    """يستخدم 3 خانات (001) ويتوسع تلقائياً إلى 4 خانات أو أكثر (0001) عندما يصل العدد إلى 1000."""
    return max(3, len(str(max(1, total_count))))
