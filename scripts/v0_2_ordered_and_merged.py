# Resona Batch Engine — legacy script v0.2
__version__ = "0.2"

import re
import subprocess
import sys
import tempfile
from pathlib import Path

INPUT_DIR = Path(r"C:\Audio_In")
OUTPUT_DIR = Path(r"C:\Audio_Out")
ORDER_LIST_FILE = Path(r"C:\Audio_In\order.txt")  # اختياري: ضع None إذا أردت الترتيب التلقائي
SPEED = 1.5
NAMING_MODE = "name_numbered"  # "same" | "numbered" | "name_numbered"
STRIP_METADATA = True
USE_RUBBERBAND = False  # True لاستخدام فلتر rubberband بدل سلسلة atempo (جودة أعلى)

MERGE_TO_SINGLE_FILE = True  # True لدمج التراكات بالترتيب في ملف واحد، False لحفظ كل ملف وحده
MERGED_OUTPUT_FILE = Path(r"C:\Audio_Out\merged_output.mp3")
KEEP_INDIVIDUAL_FILES = False  # عند الدمج: True للإبقاء على الملفات المسرّعة الفردية أيضاً

EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def natural_sort_key(path: Path):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def build_atempo_chain(speed: float) -> str:
    if speed <= 0:
        raise ValueError("السرعة يجب أن تكون أكبر من صفر.")
    parts = []
    val = speed
    while val > 2.0:
        parts.append("atempo=2.0")
        val /= 2.0
    while val < 0.5:
        parts.append("atempo=0.5")
        val /= 0.5
    parts.append(f"atempo={val:.6f}")
    return ",".join(parts)


def ffmpeg_has_filter(name: str) -> bool:
    """يتحقق إن كان الفلتر المطلوب موجوداً في نسخة ffmpeg المثبتة."""
    try:
        res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True
        )
    except FileNotFoundError:
        return False
    if res.returncode != 0:
        return False
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == name:
            return True
    return False


def build_audio_filter(speed: float, use_rubberband: bool) -> str:
    """يستخدم rubberband لو كان مفعّلاً ومتاحاً، وإلا يرجع لسلسلة atempo."""
    if use_rubberband:
        if ffmpeg_has_filter("rubberband"):
            print(f"استخدام فلتر rubberband بسرعة {speed}.")
            return f"rubberband=tempo={speed}"
        print(
            "تنبيه: فلتر rubberband غير متوفر في ffmpeg — سيتم استخدام atempo بدلاً منه."
        )
    return build_atempo_chain(speed)


def get_ordered_files(input_dir: Path, order_file: Path | None) -> list[Path]:
    available = [
        p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in EXTS
    ]
    by_name = {p.name: p for p in available}
    by_stem = {p.stem: p for p in available}

    ordered: list[Path] = []
    seen: set[Path] = set()

    if order_file and order_file.exists():
        lines = [
            line.strip()
            for line in order_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        for entry in lines:
            matched = by_name.get(entry) or by_stem.get(entry)
            if matched and matched not in seen:
                ordered.append(matched)
                seen.add(matched)
            else:
                print(f"تنبيه: العنصر '{entry}' في قائمة الترتيب غير موجود في مجلد الإدخال.")

    remaining = sorted([p for p in available if p not in seen], key=natural_sort_key)
    ordered.extend(remaining)
    return ordered


def build_output_name(src: Path, index: int, total: int, mode: str) -> str:
    pad = max(3, len(str(total)))
    num_str = f"{index:0{pad}d}"
    if mode == "same":
        return f"{src.stem}{src.suffix}"
    if mode == "numbered":
        return f"{num_str}{src.suffix}"
    if mode == "name_numbered":
        return f"{num_str}_{src.stem}{src.suffix}"
    raise ValueError("وضع تسمية غير معروف.")


def speed_single_file(src: Path, dst: Path, audio_filter: str, strip_meta: bool) -> bool:
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-filter:a",
        audio_filter,
    ]
    if strip_meta:
        cmd += ["-map_metadata", "-1"]
    cmd.append(str(dst))

    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        print("   خطأ: لم يتم العثور على ffmpeg في PATH.")
        return False
    if res.returncode != 0:
        print(f"   خطأ في {src.name}: {res.stderr.strip()}")
        return False
    return True


def merge_files_concat(files: list[Path], merged_dst: Path, strip_meta: bool) -> bool:
    merged_dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".txt", delete=False) as tf:
        list_path = Path(tf.name)
        for f in files:
            escaped = str(f.resolve()).replace("'", "'\\''")
            tf.write(f"file '{escaped}'\n")

    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
        ]
        if strip_meta:
            cmd += ["-map_metadata", "-1"]
        cmd.append(str(merged_dst))

        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"خطأ أثناء الدمج النهائي: {res.stderr.strip()}")
            return False
        return True
    finally:
        if list_path.exists():
            list_path.unlink()


def run_pipeline() -> tuple[list, bool]:
    if not INPUT_DIR.exists():
        print(f"مجلد الإدخال غير موجود: {INPUT_DIR}")
        return [], False

    files = get_ordered_files(INPUT_DIR, ORDER_LIST_FILE)
    if not files:
        print("لا توجد ملفات صوتية صالحة للمعالجة.")
        return [], False

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    audio_filter = build_audio_filter(SPEED, USE_RUBBERBAND)

    processed_paths: list[Path] = []
    failed_paths: list[Path] = []
    merge_failed = False
    work_dir = (
        OUTPUT_DIR
        if (not MERGE_TO_SINGLE_FILE or KEEP_INDIVIDUAL_FILES)
        else Path(tempfile.mkdtemp(prefix="mmo_audio_"))
    )

    try:
        for idx, src in enumerate(files, start=1):
            out_name = build_output_name(src, idx, len(files), NAMING_MODE)
            dst = work_dir / out_name
            print(f"[{idx}/{len(files)}] معالجة: {src.name} -> {out_name}")
            if speed_single_file(src, dst, audio_filter, STRIP_METADATA):
                processed_paths.append(dst)
            else:
                failed_paths.append(src)

        if not processed_paths:
            print("لم يتم إنجاز أي ملف بنجاح.")
            return failed_paths, False

        if MERGE_TO_SINGLE_FILE:
            print(f"جاري دمج {len(processed_paths)} ملف في: {MERGED_OUTPUT_FILE}")
            if merge_files_concat(processed_paths, MERGED_OUTPUT_FILE, STRIP_METADATA):
                print("تم الدمج بنجاح.")
            else:
                merge_failed = True
        else:
            print(f"تم حفظ {len(processed_paths)} ملف في: {OUTPUT_DIR}")
    finally:
        if not (not MERGE_TO_SINGLE_FILE or KEEP_INDIVIDUAL_FILES) and work_dir.exists():
            for p in work_dir.iterdir():
                if p.is_file():
                    p.unlink()
            work_dir.rmdir()

    return failed_paths, merge_failed


def report_failures(failed: list, merge_failed: bool = False) -> None:
    """يطبع قائمة واضحة بالملفات التي فشلت في نهاية التشغيل."""
    if not failed and not merge_failed:
        print("\nتمت معالجة كل الملفات بنجاح.")
        return
    if failed:
        print(f"\nفشل في {len(failed)} ملف:")
        for path in failed:
            print(f" - {path.name}")
    if merge_failed:
        print(f"\nفشل الدمج النهائي في الملف: {MERGED_OUTPUT_FILE.name}")


if __name__ == "__main__":
    failed_files, merge_error = run_pipeline()
    report_failures(failed_files, merge_error)
    if failed_files or merge_error:
        sys.exit(1)
