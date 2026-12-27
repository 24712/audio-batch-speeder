from __future__ import annotations

import os
from dataclasses import dataclass

__version__ = "0.6.2"


@dataclass
class SchedulePlan:
    profile_name: str
    cpu_cores: int
    ram_gb: float | None
    max_workers: int
    large_file_mb: float
    max_concurrent_mb: float


def detect_system_specs() -> tuple[int, float | None]:
    cores = os.cpu_count() or 2
    ram_gb: float | None = None
    try:
        import psutil  # type: ignore
        ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)
    except Exception:
        ram_gb = None
    return cores, ram_gb


def build_schedule_plan(
    device_profile: str,
    large_file_mb: float,
    max_concurrent_mb: float,
) -> SchedulePlan:
    cores, ram_gb = detect_system_specs()
    prof = (device_profile or "auto").strip().lower()

    if prof == "auto":
        if cores <= 2 or (ram_gb is not None and ram_gb < 4.0):
            resolved = "weak"
        elif ram_gb is not None and cores >= 8 and ram_gb >= 12.0:
            # لا نرفع التصنيف إلى strong إلا عند التأكد الفعلي من حجم الرام
            resolved = "strong"
        else:
            resolved = "medium"
    elif prof in {"weak", "medium", "strong"}:
        resolved = prof
    else:
        raise ValueError(f"وضع جهاز غير صالح '{device_profile}'. القيم المسموحة: auto | weak | medium | strong")

    if resolved == "weak":
        max_workers = 1
        eff_large_mb = min(float(large_file_mb), 75.0)
        eff_budget_mb = min(float(max_concurrent_mb), 100.0)
    elif resolved == "strong":
        max_workers = max(2, min(cores, 8))
        eff_large_mb = max(float(large_file_mb), 250.0)
        eff_budget_mb = max(float(max_concurrent_mb), 600.0)
    else:
        max_workers = max(2, min(cores // 2 or 2, 4))
        eff_large_mb = float(large_file_mb)
        eff_budget_mb = float(max_concurrent_mb)

    return SchedulePlan(
        profile_name=resolved,
        cpu_cores=cores,
        ram_gb=ram_gb,
        max_workers=max_workers,
        large_file_mb=eff_large_mb,
        max_concurrent_mb=eff_budget_mb,
    )
