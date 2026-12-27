from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

__version__ = "0.7.0"

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ROOT_DIR / "config.json"
INPUT_DIR = ROOT_DIR / "input"
OUTPUT_DIR = ROOT_DIR / "output"
LOGS_DIR = ROOT_DIR / "logs"

EXPECTED_VERSIONS: dict[str, str] = {
    "main.py": "0.7.0",
    "runner.py": "0.7.0",
    "scanner.py": "0.7.0",
    "filters.py": "0.7.0",
    "scheduler.py": "0.7.0",
    "exporter.py": "0.7.0",
    "playlist.py": "0.7.0",
}

DEFAULT_CONFIG: dict = {
    "version": "0.7.0",
    "input_dir": "input",
    "input_list_file": "",
    "output_dir": "output",
    "logs_dir": "logs",
    "sort_by": "alpha_asc",
    "allowed_extensions": [".mp3", ".wav", ".m4a", ".ogg", ".flac", ".mp4"],
    "filter_extension": "",
    "extract_video_audio": True,
    "target_format": "auto",
    "mode": "process",
    "speeds": ["1/2", "1/1.5", "1", "2"],
    "multi_export": False,
    "silence": {
        "min_silence_sec": 1.5,
        "silence_thresh_db": -35.0,
        "padding_sec": 0.15,
    },
    "audio": {
        "sample_rate": "auto",
        "bitrate_or_depth": "auto",
        "volume_db": 0.0,
    },
    "naming": {
        "pattern": "prefix_num",
        "speed_position": "suffix",
    },
    "scheduling": {
        "device_profile": "auto",
        "large_file_mb": 150.0,
        "max_concurrent_mb": 300.0,
        "auto_retries": 2,
        "retry_delay_sec": 1.0,
    },
    "safety": {
        "delete_partial_on_fail": True,
        "min_free_space_mb": 500.0,
    },
    "output_zip": False,
}


def ensure_directories() -> None:
    """ينشئ مجلدات الإدخال والإخراج والسجلات إذا لم تكن موجودة."""
    for folder in (INPUT_DIR, OUTPUT_DIR, LOGS_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def ensure_config() -> dict:
    """يولّد ملف config.json في أول تشغيل أو يستعيد الافتراضي بأمان عند التلف."""
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[معلومة] تم إنشاء ملف الإعدادات الافتراضي: {CONFIG_PATH.name}")
        return json.loads(json.dumps(DEFAULT_CONFIG))

    try:
        loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("يجب أن يكون جذر config.json كائن JSON.")
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        for k, v in loaded.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
        return merged
    except Exception as exc:
        backup = CONFIG_PATH.with_suffix(".json.bak")
        shutil.copy2(CONFIG_PATH, backup)
        print(f"[تحذير] ملف config.json تالف ({exc}) — تم حفظ نسخة احتياطية {backup.name} واستعادة الافتراضي.")
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
        return json.loads(json.dumps(DEFAULT_CONFIG))


def check_modules_and_versions() -> list[str]:
    """يتحقق من وجود جميع وحدات المشروع ومطابقة أرقام إصداراتها."""
    missing: list[str] = []
    for filename, expected_ver in EXPECTED_VERSIONS.items():
        path = ROOT_DIR / filename
        if not path.exists():
            missing.append(filename)
            continue
        content = path.read_text(encoding="utf-8", errors="ignore")
        if f'__version__ = "{expected_ver}"' not in content:
            print(f"[تنبيه] الملف {filename} إصداره مختلف عن {expected_ver} (سيتم الاستمرار).")
    return missing


def check_ffmpeg() -> bool:
    """يتحقق من وجود FFmpeg في متغير النظام PATH."""
    return shutil.which("ffmpeg") is not None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Resona Batch Engine — تحويل دفعات صوتية عبر FFmpeg.",
    )
    parser.add_argument("--playlist", metavar="FILE", help="ملف قائمة تشغيل (m3u/m3u8/pls/xspf/wpl/asx/txt/cue) بدل مجلد الإدخال.")
    parser.add_argument("--zip", action="store_true", help="تجميع النواتج الناجحة في ملف zip داخل مجلد الإخراج.")
    parser.add_argument("--retry-failed", action="store_true", help="إعادة تشغيل الملفات الفاشلة فقط حسب آخر تقرير.")
    parser.add_argument("--non-interactive", action="store_true", help="تخطي القائمة التفاعلية واستخدام الإعدادات كما هي.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print(f"=== Resona Batch Engine (RBE) v{__version__} ===")
    ensure_directories()
    config = ensure_config()

    if not check_ffmpeg():
        print("[خطأ] لم يتم العثور على FFmpeg في PATH. يرجى تثبيته أولاً.")
        return 1

    missing = check_modules_and_versions()
    if missing:
        print(f"[خطأ] الملفات التالية غير موجودة في مجلد المشروع: {', '.join(missing)}")
        print("[إرشاد] أضف الملفات الناقصة إلى نفس المجلد ثم أعد تشغيل main.py.")
        return 1

    # استدعاء runner عند الحاجة فقط بعد اجتياز جميع فحوصات البداية
    from runner import run_engine
    kwargs = dict(
        config=config,
        config_path=CONFIG_PATH,
        root_dir=ROOT_DIR,
        playlist_path=args.playlist,
        zip_output=True if args.zip else None,
        retry_failed=args.retry_failed,
    )
    if args.non_interactive:
        import builtins

        real_input = builtins.input
        builtins.input = lambda *_a, **_k: "1"
        try:
            return run_engine(**kwargs)
        finally:
            builtins.input = real_input
    return run_engine(**kwargs)


if __name__ == "__main__":
    sys.exit(main())
