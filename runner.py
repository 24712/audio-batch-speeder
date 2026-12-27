from __future__ import annotations

import json
from pathlib import Path

__version__ = "0.6.2"


def _save_config(config: dict, config_path: Path) -> None:
    config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[معلومة] تم حفظ الإعدادات في {config_path.name}")


def run_engine(config: dict, config_path: Path, root_dir: Path) -> int:
    # Lazy imports: لا نستدعي الوحدات إلا عند التشغيل الفعلي
    from exporter import (
        TaskJob,
        build_output_name,
        check_free_disk_space,
        execute_jobs_with_budget,
        resolve_target_extension,
    )
    from filters import format_speed_label, parse_speed_token
    from scanner import collect_items
    from scheduler import build_schedule_plan

    print("\n1) تشغيل مباشر باستخدام إعدادات config.json")
    print("2) تعديل سريع للإعدادات وحفظها في config.json قبل التشغيل")
    choice = input("اختر [1/2] (الافتراضي 1): ").strip() or "1"

    if choice == "2":
        sort_in = input(
            f"طريقة الفرز (alpha_asc/alpha_desc/mtime_asc/mtime_desc/ctime_asc/ctime_desc/ext) [{config['sort_by']}]: "
        ).strip()
        if sort_in:
            config["sort_by"] = sort_in
        mode_in = input(f"الوضع (process/silence_only) [{config['mode']}]: ").strip()
        if mode_in in {"process", "silence_only"}:
            config["mode"] = mode_in
        speeds_in = input(f"السرعات مفصولة بفاصلة مثل 1/2,1/1.5,2 [{','.join(config['speeds'])}]: ").strip()
        if speeds_in:
            config["speeds"] = [s.strip() for s in speeds_in.split(",") if s.strip()]
        fmt_in = input(f"صيغة الإخراج (auto/mp3/wav/m4a/ogg/flac) [{config['target_format']}]: ").strip()
        if fmt_in:
            config["target_format"] = fmt_in
        prof_in = input(f"وضع الجهاز (auto/weak/medium/strong) [{config['scheduling']['device_profile']}]: ").strip()
        if prof_in:
            config["scheduling"]["device_profile"] = prof_in
        if input("هل تريد حفظ التعديلات في config.json؟ [y/N]: ").strip().lower() == "y":
            _save_config(config, config_path)

    input_dir = root_dir / config.get("input_dir", "input")
    output_dir = root_dir / config.get("output_dir", "output")
    logs_dir = root_dir / config.get("logs_dir", "logs")
    output_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    # فحص مساحة القرص الحرة قبل لمس أي ملف: رفض البدء لو المساحة أقل من المطلوب
    min_free_mb = float(config.get("safety", {}).get("min_free_space_mb", 500.0))
    ok_space, free_mb = check_free_disk_space(output_dir, min_free_mb)
    if not ok_space:
        print(
            f"[خطأ] المساحة الحرة غير كافية في {output_dir}: "
            f"المتاح {free_mb / 1024:.2f} GB، المطلوب {min_free_mb / 1024:.2f} GB، "
            f"الناقص {(min_free_mb - free_mb) / 1024:.2f} GB."
        )
        print("[إرشاد] فرّغ مساحة على القرص أو قلّل safety.min_free_space_mb في config.json ثم أعد التشغيل.")
        return 1

    try:
        items = collect_items(
            input_dir=input_dir,
            input_list_file=config.get("input_list_file", ""),
            allowed_extensions=config.get("allowed_extensions", [".mp3", ".wav", ".mp4"]),
            sort_by=config.get("sort_by", "alpha_asc"),
            filter_ext=config.get("filter_extension", "") or None,
        )
    except Exception as exc:
        print(f"[خطأ في المدخلات] {exc}")
        return 1

    if not items:
        print(f"[تنبيه] لا توجد ملفات صالحة في المجلد: {input_dir}")
        return 0

    mode = config.get("mode", "process")
    raw_speeds = config.get("speeds", ["1"]) if config.get("multi_export", False) else [config.get("speeds", ["1"])[0]]
    parsed_speeds: list[tuple[str, float]] = []
    if mode == "silence_only":
        parsed_speeds = [("1", 1.0)]
    else:
        for tok in raw_speeds:
            try:
                val = parse_speed_token(tok)
                parsed_speeds.append((format_speed_label(tok, val), val))
            except ValueError as exc:
                print(f"[خطأ في قيمة السرعة] {exc}")
                return 1

    sched_cfg = config.get("scheduling", {})
    try:
        plan = build_schedule_plan(
            device_profile=sched_cfg.get("device_profile", "auto"),
            large_file_mb=float(sched_cfg.get("large_file_mb", 150.0)),
            max_concurrent_mb=float(sched_cfg.get("max_concurrent_mb", 300.0)),
        )
    except ValueError as exc:
        print(f"[خطأ في إعدادات الجدولة] {exc}")
        return 1

    jobs: list[TaskJob] = []
    total = len(items)
    naming_cfg = config.get("naming", {})
    target_fmt = config.get("target_format", "auto")

    for idx, item in enumerate(items, start=1):
        target_ext = resolve_target_extension(item.ext, target_fmt)
        for sp_label, sp_val in parsed_speeds:
            out_name = build_output_name(item, idx, total, mode, sp_val, target_ext, naming_cfg)
            jobs.append(TaskJob(idx, total, item, mode, sp_label, sp_val, output_dir / out_name))

    print(f"[خطة التنفيذ] ملفات: {total} | مهام: {len(jobs)} | وضع الجهاز: {plan.profile_name} | عمال: {plan.max_workers}")
    _, report_path = execute_jobs_with_budget(jobs, config, plan, logs_dir)
    print(f"[اكتمل] تم حفظ التقرير في: {report_path}")
    return 0
