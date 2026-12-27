from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

__version__ = "0.7.0"


def _save_config(config: dict, config_path: Path) -> None:
    config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[معلومة] تم حفظ الإعدادات في {config_path.name}")


def _build_media_item(path: Path):
    from scanner import MediaItem

    st = path.stat()
    return MediaItem(
        path=path,
        size_bytes=st.st_size,
        mtime=st.st_mtime,
        ctime=st.st_ctime,
        ext=path.suffix.lower(),
    )


def _last_failed_inputs(logs_dir: Path) -> set[str]:
    """يقرأ أحدث تقرير ويجمع أسماء الملفات اللي فشلت، عشان إعادة تشغيل الفاشلين فقط."""
    reports = sorted(logs_dir.glob("report_*.txt"))
    if not reports:
        return set()
    failed: set[str] = set()
    for line in reports[-1].read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.startswith("[FAIL]"):
            continue
        body = line[len("[FAIL]"):].strip()
        m = re.match(r"status=\S+\s+(.*)", body)
        if m:
            body = m.group(1)
        if "->" in body:
            failed.add(body.split("->", 1)[0].strip())
    return failed


def run_engine(
    config: dict,
    config_path: Path,
    root_dir: Path,
    playlist_path: str | None = None,
    zip_output: bool | None = None,
    retry_failed: bool = False,
) -> int:
    # Lazy imports: لا نستدعي الوحدات إلا عند التشغيل الفعلي
    from exporter import (
        TaskJob,
        build_output_name,
        check_free_disk_space,
        execute_jobs_with_budget,
        resolve_target_extension,
        write_report,
        zip_outputs,
    )
    from filters import format_speed_label, parse_speed_token_open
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
    # فحص مساحة القرص الحرة قبل لمس أي ملف: رفض البدء لو المساحة أقل من المطلوب
    # (بنفحص أقرب مجلد موجود فعلاً، عشان ما نعملش output/ أو logs/ قبل الموافقة)
    min_free_mb = float(config.get("safety", {}).get("min_free_space_mb", 500.0))
    probe_dir = output_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    ok_space, free_mb = check_free_disk_space(probe_dir, min_free_mb)
    if not ok_space:
        print(
            f"[خطأ] المساحة الحرة غير كافية في {output_dir}: "
            f"المتاح {free_mb / 1024:.2f} GB، المطلوب {min_free_mb / 1024:.2f} GB، "
            f"الناقص {(min_free_mb - free_mb) / 1024:.2f} GB."
        )
        print("[إرشاد] فرّغ مساحة على القرص أو قلّل safety.min_free_space_mb في config.json ثم أعد التشغيل.")
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    allowed = config.get("allowed_extensions", [".mp3", ".wav", ".mp4"])
    allowed_set = {e.lower() if str(e).startswith(".") else f".{str(e).lower()}" for e in allowed}
    extra_rows: list[tuple[str, str]] = []

    if playlist_path:
        from playlist import STATUS_OK, load_playlist, summarize

        pl_path = Path(playlist_path).expanduser()
        if not pl_path.exists():
            print(f"[خطأ] ملف القائمة غير موجود: {pl_path}")
            return 1
        try:
            fmt, entries = load_playlist(pl_path, allowed_set)
        except Exception as exc:
            print(f"[خطأ] فشل قراءة القائمة ({fmt if 'fmt' in dir() else '?'}): {exc}")
            return 1
        counts = summarize(entries)
        print(
            f"[قائمة] الصيغة: {fmt} | الإجمالي: {len(entries)} | جاهز: {counts.get(STATUS_OK, 0)} | "
            f"مفقود: {counts.get('missing', 0)} | غير مدعوم: {counts.get('unsupported', 0)}"
        )
        items = []
        for entry in entries:
            if entry.status == STATUS_OK and entry.resolved is not None:
                items.append(_build_media_item(entry.resolved))
            else:
                extra_rows.append((entry.status, f"{entry.title} | {entry.raw_path} | {entry.message}"))
                print(f"[{entry.status}] {entry.title} — {entry.message}")
    else:
        try:
            items = collect_items(
                input_dir=input_dir,
                input_list_file=config.get("input_list_file", ""),
                allowed_extensions=allowed,
                sort_by=config.get("sort_by", "alpha_asc"),
                filter_ext=config.get("filter_extension", "") or None,
            )
        except Exception as exc:
            print(f"[خطأ في المدخلات] {exc}")
            return 1

    if retry_failed:
        failed_names = _last_failed_inputs(logs_dir)
        if not failed_names:
            print("[معلومة] مفيش تقرير سابق فيه ملفات فاشلة، فهيتم تشغيل كل الملفات.")
        else:
            before = len(items)
            items = [it for it in items if it.path.name in failed_names]
            print(f"[إعادة الفاشلين] {len(items)} من {before} ملف (حسب آخر تقرير).")

    if not items:
        where = f"قائمة {playlist_path}" if playlist_path else f"المجلد {input_dir}"
        print(f"[تنبيه] لا توجد ملفات صالحة للتحويل في: {where}")
        if extra_rows:
            plan_placeholder = None  # لا خطة بدون مهام
            print("[تنبيه] كل مدخلات القائمة كانت مفقودة أو غير مدعومة — اتسجلت في التقرير.")
        return 0

    mode = config.get("mode", "process")
    raw_speeds = config.get("speeds", ["1"]) if config.get("multi_export", False) else [config.get("speeds", ["1"])[0]]
    parsed_speeds: list[tuple[str, float]] = []
    if mode == "silence_only":
        parsed_speeds = [("1", 1.0)]
    else:
        for tok in raw_speeds:
            try:
                val, warning = parse_speed_token_open(tok)
            except ValueError as exc:
                print(f"[خطأ في قيمة السرعة] {exc}")
                return 1
            if warning:
                print(f"[تحذير سرعة] {warning}")
            parsed_speeds.append((format_speed_label(tok, val), val))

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

    cancelled = False
    results = []
    try:
        results, report_path = execute_jobs_with_budget(jobs, config, plan, logs_dir, extra_rows=extra_rows)
    except KeyboardInterrupt:
        cancelled = True
        done = 0
        print("\n[إلغاء] تم إيقاف الدفعة بطلب من المستخدم — الملفات الجارية اتسابت، والمهام اللي ما بدأتش اتلغت.")
        report_path = write_report(
            [],
            plan,
            logs_dir,
            extra_rows=extra_rows + [("cancelled", f"{len(jobs)} مهمة لم تُنفَّذ بسبب الإلغاء")],
        )
        print(f"[اكتمل] تم حفظ التقرير في: {report_path}")
        return 130

    zip_enabled = config.get("output_zip", False) if zip_output is None else zip_output
    if zip_enabled and results:
        archive = zip_outputs(results, output_dir)
        if archive:
            print(f"[zip] تم تجميع النواتج في: {archive}")
        else:
            print("[zip] مفيش نواتج ناجحة لتجميعها.")

    print(f"[اكتمل] تم حفظ التقرير في: {report_path}")
    return 0
