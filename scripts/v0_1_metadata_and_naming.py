# Resona Batch Engine — legacy script v0.1
__version__ = "0.1"

import subprocess
import sys
from pathlib import Path

INPUT_DIR = Path(r"C:\Audio_In")
OUTPUT_DIR = Path(r"C:\Audio_Out")
SPEED = 1.5  # السرعة المطلوبة (مثلاً 1.25 أو 1.5 أو 2.0 أو 0.5)
NAMING_MODE = "name_numbered"  # "same" | "numbered" | "name_numbered"
STRIP_METADATA = True
EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
USE_RUBBERBAND = False  # True لاستخدام فلتر rubberband بدل سلسلة atempo (جودة أعلى)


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


def run_batch(
    input_dir: Path,
    output_dir: Path,
    speed: float,
    mode: str,
    strip_meta: bool,
    use_rubberband: bool = False,
) -> list:
    if input_dir.resolve() == output_dir.resolve() and mode == "same":
        raise ValueError("لا يمكن استخدام نفس الاسم في نفس المجلد دون استبدال الملفات.")

    output_dir.mkdir(parents=True, exist_ok=True)
    audio_filter = build_audio_filter(speed, use_rubberband)
    files = sorted(
        [p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in EXTS]
    )

    if not files:
        print("لا توجد ملفات صوتية صالحة في مجلد الإدخال.")
        return []

    failed = []
    for i, src in enumerate(files, start=1):
        out_name = build_output_name(src, i, len(files), mode)
        dst = output_dir / out_name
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
            print(f"[{i}/{len(files)}] خطأ: لم يتم العثور على ffmpeg في PATH.")
            failed.append((src, "ffmpeg غير موجود في PATH"))
            continue
        if res.returncode == 0:
            print(f"[{i}/{len(files)}] تم: {out_name}")
        else:
            print(f"[{i}/{len(files)}] خطأ في {src.name}: {res.stderr.strip()}")
            failed.append((src, res.stderr.strip()))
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
    failures = run_batch(
        INPUT_DIR, OUTPUT_DIR, SPEED, NAMING_MODE, STRIP_METADATA, USE_RUBBERBAND
    )
    report_failures(failures)
    if failures:
        sys.exit(1)
