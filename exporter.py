from __future__ import annotations

import shutil
import subprocess
import zipfile
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from filters import build_audio_filter_graph, build_codec_and_quality_args, format_speed_suffix
from scanner import MediaItem, adaptive_width
from scheduler import SchedulePlan

__version__ = "0.7.0"


@dataclass
class TaskJob:
    index: int
    total: int
    item: MediaItem
    mode: str
    speed_label: str
    speed_value: float
    output_path: Path


@dataclass
class TaskResult:
    job: TaskJob
    success: bool
    attempts: int
    elapsed_sec: float
    error_message: str = ""
    status: str = "ok"


def resolve_target_extension(item_ext: str, target_format: str) -> str:
    tf = (target_format or "auto").strip().lower().lstrip(".")
    if tf == "auto":
        return ".mp3" if item_ext == ".mp4" else item_ext
    return f".{tf}"


def build_output_name(
    item: MediaItem,
    index: int,
    total: int,
    mode: str,
    speed_value: float,
    target_ext: str,
    naming_cfg: dict,
) -> str:
    width = adaptive_width(total)
    num_str = str(index).zfill(width)
    pattern = naming_cfg.get("pattern", "prefix_num")
    speed_pos = naming_cfg.get("speed_position", "suffix")
    stem = item.path.stem
    tag = "nosilence" if mode == "silence_only" else format_speed_suffix(speed_value)

    if pattern == "numbered_only":
        base = num_str
    elif pattern == "suffix_num":
        base = f"{stem}_{num_str}"
    elif pattern == "same":
        base = stem
    else:  # prefix_num
        base = f"{num_str}_{stem}"

    if mode != "silence_only" and abs(speed_value - 1.0) <= 1e-6:
        return f"{base}{target_ext}"
    if speed_pos == "prefix":
        return f"{tag}_{base}{target_ext}"
    return f"{base}_{tag}{target_ext}"


def check_free_disk_space(output_dir: Path, min_free_mb: float) -> tuple[bool, float]:
    usage = shutil.disk_usage(output_dir)
    free_mb = usage.free / (1024 * 1024)
    return free_mb >= min_free_mb, free_mb


def run_single_job(job: TaskJob, config: dict) -> TaskResult:
    audio_cfg = config.get("audio", {})
    silence_cfg = config.get("silence", {})
    sched_cfg = config.get("scheduling", {})
    safety_cfg = config.get("safety", {})

    retries = max(0, int(sched_cfg.get("auto_retries", 2)))
    retry_delay = max(0.0, float(sched_cfg.get("retry_delay_sec", 1.0)))
    delete_partial = bool(safety_cfg.get("delete_partial_on_fail", True))
    vol_db = float(audio_cfg.get("volume_db", 0.0))

    start_all = time.perf_counter()
    last_err = ""

    for attempt in range(1, retries + 2):
        try:
            job.output_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(job.item.path), "-vn"]
            filter_graph = build_audio_filter_graph(job.mode, job.speed_value, vol_db, silence_cfg)
            if filter_graph:
                cmd.extend(["-af", filter_graph])
            cmd.extend(build_codec_and_quality_args(job.output_path.suffix, audio_cfg))
            cmd.append(str(job.output_path))

            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode == 0 and job.output_path.exists() and job.output_path.stat().st_size > 0:
                return TaskResult(job, True, attempt, time.perf_counter() - start_all)

            last_err = (proc.stderr or "").strip() or f"FFmpeg exited with code {proc.returncode}"
            if delete_partial and job.output_path.exists():
                job.output_path.unlink(missing_ok=True)
        except Exception as exc:
            last_err = str(exc)
            if delete_partial and job.output_path.exists():
                job.output_path.unlink(missing_ok=True)

        if attempt <= retries:
            time.sleep(retry_delay)

    return TaskResult(job, False, retries + 1, time.perf_counter() - start_all, last_err, status="failed")


def execute_jobs_with_budget(
    jobs: list[TaskJob],
    config: dict,
    plan: SchedulePlan,
    logs_dir: Path,
    extra_rows: list[tuple[str, str]] | None = None,
) -> tuple[list[TaskResult], Path]:
    """ينفذ المهام مع احترام ميزانية الحجم المتزامن ووضع Drain & Solo للملفات الكبيرة."""
    results: list[TaskResult] = []
    pending = list(jobs)
    active: dict[Future[TaskResult], TaskJob] = {}
    active_mb = 0.0

    with ThreadPoolExecutor(max_workers=plan.max_workers) as executor:
        while pending or active:
            # تشغيل الملفات الكبيرة منفردة بعد تفريغ المهام النشطة (Drain & Solo)
            if pending and pending[0].item.size_mb >= plan.large_file_mb:
                if active:
                    done, _ = wait(active.keys(), return_when=FIRST_COMPLETED)
                    for fut in done:
                        j = active.pop(fut)
                        active_mb = max(0.0, active_mb - j.item.size_mb)
                        results.append(fut.result())
                    continue
                solo_job = pending.pop(0)
                print(f"[SOLO] معالجة ملف كبير منفرداً ({solo_job.item.size_mb:.1f} MB): {solo_job.item.path.name}")
                results.append(run_single_job(solo_job, config))
                continue

            # إرسال مهام عادية ضمن ميزانية الحجم وعدد العمال
            while pending and len(active) < plan.max_workers:
                nxt = pending[0]
                if nxt.item.size_mb >= plan.large_file_mb:
                    break
                if active and (active_mb + nxt.item.size_mb) > plan.max_concurrent_mb:
                    break
                pending.pop(0)
                fut = executor.submit(run_single_job, nxt, config)
                active[fut] = nxt
                active_mb += nxt.item.size_mb

            if active:
                done, _ = wait(active.keys(), return_when=FIRST_COMPLETED)
                for fut in done:
                    j = active.pop(fut)
                    active_mb = max(0.0, active_mb - j.item.size_mb)
                    res = fut.result()
                    results.append(res)
                    status = "نجح" if res.success else "فشل"
                    print(f"[{status}] {j.item.path.name} -> {j.output_path.name} ({res.elapsed_sec:.2f}s, محاولات: {res.attempts})")

    report_path = write_report(results, plan, logs_dir, extra_rows=extra_rows)
    return results, report_path


def zip_outputs(results: list[TaskResult], output_dir: Path) -> Path | None:
    """يجمع النواتج الناجحة في ملف zip واحد بعد انتهاء الدفعة."""
    ok = [r for r in results if r.success and r.job.output_path.exists()]
    if not ok:
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive = output_dir / f"resona_batch_{ts}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for res in ok:
            zf.write(res.job.output_path, arcname=res.job.output_path.name)
    return archive


def write_report(
    results: list[TaskResult],
    plan: SchedulePlan,
    logs_dir: Path,
    extra_rows: list[tuple[str, str]] | None = None,
) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = logs_dir / f"report_{ts}.txt"
    ok_count = sum(1 for r in results if r.success)
    fail_count = len(results) - ok_count

    lines = [
        f"Resona Batch Engine v{__version__} — تقرير التنفيذ",
        f"التاريخ: {datetime.now().isoformat(timespec='seconds')}",
        f"وضع الجهاز: {plan.profile_name} | أنوية: {plan.cpu_cores} | RAM: {plan.ram_gb} GB | عمال: {plan.max_workers}",
        f"حد الملف الكبير (Solo): {plan.large_file_mb:.1f} MB | ميزانية التزامن: {plan.max_concurrent_mb:.1f} MB",
        f"الإجمالي: {len(results)} | نجح: {ok_count} | فشل: {fail_count}",
        "-" * 60,
    ]
    for r in results:
        state = "OK" if r.success else "FAIL"
        status = r.status if r.success else (r.status or "failed")
        line = (
            f"[{state}] status={status} {r.job.item.path.name} -> {r.job.output_path.name} "
            f"| {r.elapsed_sec:.2f}s | attempts={r.attempts}"
        )
        if r.error_message:
            line += f" | error={r.error_message}"
        lines.append(line)

    for status, detail in (extra_rows or []):
        lines.append(f"[SKIP] status={status} {detail}")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path
