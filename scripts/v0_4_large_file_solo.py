# Resona Batch Engine — legacy script v0.4
__version__ = "0.4"

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# ================= الإعدادات =================
INPUT_DIR = Path(r"C:\Audio_In")
OUTPUT_DIR = Path(r"C:\Audio_Out")
ORDER_LIST_FILE = Path(r"C:\Audio_In\order.txt")  # اختياري: ضع None للترتيب التلقائي
SPEED = 1.5
NAMING_MODE = "name_numbered"  # "same" | "numbered" | "name_numbered"
STRIP_METADATA = True

# فلتر rubberband (اختياري ومقفول افتراضياً)
USE_RUBBERBAND = False

# منع إعادة المعالجة
FORCE_OVERWRITE = False

# جودة الترميز
AUDIO_BITRATE: str | None = "192k"

# التوازي للملفات العادية
MAX_WORKERS = max(1, (os.cpu_count() or 2) // 2)

# جديد في v0.4: تشغيل الملفات الكبيرة منفردة (Solo Mode)
SOLO_LARGE_FILES = True
LARGE_FILE_THRESHOLD_MB = 100.0  # أي ملف >= هذا الحجم يعمل منفرداً
LARGE_FILE_RATIO_TO_AVG = 3.0    # أو أي ملف >= 3 أضعاف متوسط حجم الملفات (ضع None لتعطيل المقارنة النسبية)

# الدمج في ملف واحد
MERGE_TO_SINGLE_FILE = False
MERGED_OUTPUT_FILE = Path(r"C:\Audio_Out\merged_output.mp3")
KEEP_INDIVIDUAL_FILES = False

EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
LOSSY_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
# =============================================


def natural_sort_key(path: Path):
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", path.name)
    ]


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


def has_rubberband_filter() -> bool:
    try:
        res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
        )
        return res.returncode == 0 and re.search(r"\brubberband\b", res.stdout) is not None
    except OSError:
        return False


def build_audio_filter(speed: float, use_rubberband: bool) -> str:
    if use_rubberband:
        if has_rubberband_filter():
            return f"rubberband=tempo={speed:.6f}"
        print(
            "تنبيه: فلتر rubberband غير متوفر في نسخة ffmpeg المثبتة على جهازك. "
            "سيتم الرجوع تلقائياً إلى سلسلة atempo."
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
                print(
                    f"تنبيه: العنصر '{entry}' في قائمة الترتيب غير موجود في مجلد الإدخال."
                )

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


def speed_single_file(
    src: Path,
    dst: Path,
    audio_filter: str,
    strip_meta: bool,
    bitrate: str | None,
) -> tuple[bool, str]:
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
    if bitrate and dst.suffix.lower() in LOSSY_EXTS:
        cmd += ["-b:a", bitrate]
    cmd.append(str(dst))

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        err = res.stderr.strip() or f"Exit code {res.returncode}"
        return False, err
    return True, ""


def merge_files_concat(
    files: list[Path],
    merged_dst: Path,
    strip_meta: bool,
    bitrate: str | None,
) -> tuple[bool, str]:
    merged_dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".txt", delete=False
    ) as tf:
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
        if bitrate and merged_dst.suffix.lower() in LOSSY_EXTS:
            cmd += ["-b:a", bitrate]
        cmd.append(str(merged_dst))

        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            err = res.stderr.strip() or f"Exit code {res.returncode}"
            return False, err
        return True, ""
    finally:
        if list_path.exists():
            list_path.unlink()


def split_normal_and_large(
    tasks: list[tuple[int, Path, Path, str]],
    threshold_mb: float,
    ratio_to_avg: float | None,
) -> tuple[list[tuple[int, Path, Path, str]], list[tuple[int, Path, Path, str]]]:
    sizes = [t[1].stat().st_size for t in tasks]
    avg_size = sum(sizes) / len(sizes) if sizes else 0
    threshold_bytes = threshold_mb * 1024 * 1024

    normal_tasks = []
    large_tasks = []
    for task, size in zip(tasks, sizes):
        is_abs_large = size >= threshold_bytes
        is_rel_large = (
            ratio_to_avg is not None and avg_size > 0 and size >= avg_size * ratio_to_avg
        )
        if is_abs_large or is_rel_large:
            large_tasks.append(task)
        else:
            normal_tasks.append(task)
    return normal_tasks, large_tasks


def validate_environment() -> bool:
    if shutil.which("ffmpeg") is None:
        print("خطأ: برنامج ffmpeg غير موجود في PATH. تأكد من تثبيته وإضافته لمتغيرات البيئة.")
        return False
    if not INPUT_DIR.exists() or not INPUT_DIR.is_dir():
        print(f"خطأ: مجلد الإدخال غير موجود أو ليس مجلداً: {INPUT_DIR}")
        return False
    return True


def run_pipeline() -> int:
    if not validate_environment():
        return 1

    files = get_ordered_files(INPUT_DIR, ORDER_LIST_FILE)
    if not files:
        print(f"خطأ: لا توجد ملفات صوتية مدعومة في المجلد: {INPUT_DIR}")
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    audio_filter = build_audio_filter(SPEED, USE_RUBBERBAND)
    total = len(files)

    work_dir = (
        OUTPUT_DIR
        if (not MERGE_TO_SINGLE_FILE or KEEP_INDIVIDUAL_FILES)
        else Path(tempfile.mkdtemp(prefix="audio_speed_"))
    )

    tasks: list[tuple[int, Path, Path, str]] = []
    for idx, src in enumerate(files, start=1):
        out_name = build_output_name(src, idx, total, NAMING_MODE)
        dst = work_dir / out_name
        tasks.append((idx, src, dst, out_name))

    if SOLO_LARGE_FILES:
        normal_tasks, large_tasks = split_normal_and_large(
            tasks, LARGE_FILE_THRESHOLD_MB, LARGE_FILE_RATIO_TO_AVG
        )
    else:
        normal_tasks, large_tasks = tasks, []

    print(
        f"بدء معالجة {total} ملف (عادي بالتوازي: {len(normal_tasks)} | كبير منفرد: {len(large_tasks)}) "
        f"| الفلتر: {audio_filter} | التوازي: {MAX_WORKERS} | البِت ريت: {AUDIO_BITRATE or 'افتراضي'}"
    )

    results_by_idx: dict[int, Path] = {}
    failed_files: list[tuple[str, str]] = []
    skipped_count = 0
    done_count = 0
    lock = threading.Lock()

    def worker(item: tuple[int, Path, Path, str], tag: str = ""):
        nonlocal done_count, skipped_count
        idx, src, dst, out_name = item

        if dst.exists() and not FORCE_OVERWRITE:
            with lock:
                done_count += 1
                skipped_count += 1
                print(f"[{done_count}/{total}] تم التخطي (موجود مسبقاً): {out_name}")
            return idx, dst, True, ""

        ok, err = speed_single_file(
            src, dst, audio_filter, STRIP_METADATA, AUDIO_BITRATE
        )
        with lock:
            done_count += 1
            if ok:
                print(f"[{done_count}/{total}] تم{tag}: {src.name} -> {out_name}")
            else:
                print(f"[{done_count}/{total}] فشل{tag}: {src.name}")
        return idx, dst, ok, err

    try:
        # 1) معالجة الملفات العادية بالتوازي
        if normal_tasks:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = [executor.submit(worker, task, "") for task in normal_tasks]
                for future in as_completed(futures):
                    idx, dst, ok, err = future.result()
                    if ok:
                        results_by_idx[idx] = dst
                    else:
                        src_name = tasks[idx - 1][1].name
                        failed_files.append((src_name, err))

        # 2) معالجة الملفات الكبيرة منفردة (Solo)
        if large_tasks:
            print(f"\nبدء معالجة {len(large_tasks)} ملف كبير منفرداً للحفاظ على استقرار القرص والذاكرة...")
            for task in large_tasks:
                size_mb = task[1].stat().st_size / (1024 * 1024)
                idx, dst, ok, err = worker(task, f" [منفرد - {size_mb:.1f} MB]")
                if ok:
                    results_by_idx[idx] = dst
                else:
                    src_name = tasks[idx - 1][1].name
                    failed_files.append((src_name, err))

        processed_paths = [results_by_idx[i] for i in sorted(results_by_idx)]

        if MERGE_TO_SINGLE_FILE and processed_paths:
            if MERGED_OUTPUT_FILE.exists() and not FORCE_OVERWRITE:
                print(f"تم تخطي الدمج (ملف الإخراج موجود مسبقاً): {MERGED_OUTPUT_FILE}")
            else:
                print(f"جاري دمج {len(processed_paths)} ملف في: {MERGED_OUTPUT_FILE}")
                ok, err = merge_files_concat(
                    processed_paths, MERGED_OUTPUT_FILE, STRIP_METADATA, AUDIO_BITRATE
                )
                if ok:
                    print("تم الدمج بنجاح.")
                else:
                    failed_files.append((MERGED_OUTPUT_FILE.name, f"خطأ أثناء الدمج: {err}"))

        print(
            f"\nالملخص: إجمالي={total} | نجح={len(processed_paths) - skipped_count} | "
            f"تم تخطيه={skipped_count} | فشل={len(failed_files)}"
        )
        if failed_files:
            print("\nقائمة الملفات التي فشلت وأسبابها:")
            for fname, reason in failed_files:
                print(f" - {fname}: {reason}")
            return 1

        return 0
    finally:
        if not (not MERGE_TO_SINGLE_FILE or KEEP_INDIVIDUAL_FILES) and work_dir.exists():
            for p in work_dir.iterdir():
                if p.is_file():
                    p.unlink()
            work_dir.rmdir()


if __name__ == "__main__":
    sys.exit(run_pipeline())
