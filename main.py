from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

__version__ = "0.6.2"

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ROOT_DIR / "config.json"
INPUT_DIR = ROOT_DIR / "input"
OUTPUT_DIR = ROOT_DIR / "output"
LOGS_DIR = ROOT_DIR / "logs"

EXPECTED_VERSIONS: dict[str, str] = {
    "main.py": "0.6.2",
    "runner.py": "0.6.2",
    "scanner.py": "0.6.2",
    "filters.py": "0.6.2",
    "scheduler.py": "0.6.2",
    "exporter.py": "0.6.2",
}

DEFAULT_CONFIG: dict = {
    "version": "0.6.2",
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


def main() -> int:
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
    return run_engine(config=config, config_path=CONFIG_PATH, root_dir=ROOT_DIR)


if __name__ == "__main__":
    sys.exit(main())
