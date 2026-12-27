# Resona Batch Engine — legacy script v0.0
__version__ = "0.0"

import subprocess
import sys
from pathlib import Path

INPUT_DIR = Path(r"C:\Audio_Input")
OUTPUT_DIR = Path(r"C:\Audio_SpedUp")
SPEED = 1.5  # غيّر القيمة حسب السرعة المطلوبة (مثلاً 1.25 أو 1.5 أو 2.0)
EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
USE_RUBBERBAND = False  # True لاستخدام فلتر rubberband بدل سلسلة atempo (جودة أعلى)


def build_atempo_filter(speed: float) -> str:
    if speed <= 0:
        raise ValueError("السرعة يجب أن تكون أكبر من صفر.")
    filters = []
    remaining = speed
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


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
            print(f"   استخدام فلتر rubberband بسرعة {speed}.")
            return f"rubberband=tempo={speed}"
        print(
            "   تنبيه: فلتر rubberband غير متوفر في ffmpeg — سيتم استخدام atempo بدلاً منه."
        )
    return build_atempo_filter(speed)


def process_folder(
    input_dir: Path,
    output_dir: Path,
    speed: float,
    use_rubberband: bool = False,
) -> list:
    output_dir.mkdir(parents=True, exist_ok=True)
    tempo_filter = build_audio_filter(speed, use_rubberband)

    files = [
        p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in EXTS
    ]
    if not files:
        print("لا توجد ملفات صوتية في مجلد الإدخال.")
        return []

    failed = []
    for idx, src in enumerate(files, start=1):
        dst = output_dir / f"{src.stem}_x{speed}{src.suffix}"
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-filter:a",
            tempo_filter,
            str(dst),
        ]
        print(f"[{idx}/{len(files)}] جاري معالجة: {src.name}")
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
        except FileNotFoundError:
            print("   خطأ: لم يتم العثور على ffmpeg في PATH.")
            failed.append((src, "ffmpeg غير موجود في PATH"))
            continue
        if result.returncode == 0:
            print(f"   تم الحفظ: {dst.name}")
        else:
            print(f"   فشل في {src.name}: {result.stderr.strip()}")
            failed.append((src, result.stderr.strip()))
    return failed


def report_failures(failed: list) -> None:
    """يطبع قائمة واضحة بالملفات التي فشلت في نهاية التشغيل."""
    if not failed:
        print("\nتمت معالجة كل الملفات بنجاح.")
        return
    print(f"\nفشل في {len(failed)} ملف:")
    for path, error in failed:
        print(f" - {path.name}")
        if error:
            print(f"   السبب: {error}")


if __name__ == "__main__":
    failures = process_folder(INPUT_DIR, OUTPUT_DIR, SPEED, USE_RUBBERBAND)
    report_failures(failures)
    if failures:
        sys.exit(1)
