from __future__ import annotations

__version__ = "0.7.0"


def parse_speed_token(token: str | int | float) -> float:
    """
    يدعم الكسور مثل '1/2', '1/3', '1/4', '1/8', '1/1.5' والأرقام مثل '0.5', '1.5', '2', '16'.
    يرفع ValueError مع رسالة واضحة عند أي إدخال خاطئ.
    """
    raw = str(token).strip().lower().removesuffix("x").strip()
    if not raw:
        raise ValueError("قيمة السرعة فارغة.")

    if "/" in raw:
        parts = raw.split("/")
        if len(parts) != 2:
            raise ValueError(f"صيغة كسر غير صحيحة: '{token}'. مثال صحيح: 1/2 أو 1/1.5")
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
        except ValueError:
            raise ValueError(f"قيم الكسر يجب أن تكون أرقاماً: '{token}'")
        if num <= 0 or den <= 0:
            raise ValueError(f"البسط والمقام يجب أن يكونا أكبر من الصفر: '{token}'")
        speed = num / den
    else:
        try:
            speed = float(raw)
        except ValueError:
            raise ValueError(f"قيمة سرعة غير صالحة: '{token}'. مثال صحيح: 1/2 أو 1.5 أو 2")
        if speed <= 0:
            raise ValueError(f"السرعة يجب أن تكون أكبر من الصفر: '{token}'")

    if speed < 0.05 or speed > 20.0:
        raise ValueError(f"السرعة خارج النطاق الآمن [0.05x .. 20.0x]: '{token}' -> {speed:.4f}x")
    return speed


def format_speed_label(raw_token: str | int | float, speed: float) -> str:
    clean_raw = str(raw_token).strip()
    if "/" in clean_raw and not clean_raw.lower().endswith("x"):
        return f"{clean_raw}x ({speed:.2f}x)"
    return f"{speed:.2f}x"


def format_speed_suffix(speed: float) -> str:
    base = f"{speed:.2f}".rstrip("0").rstrip(".")
    return f"{base}x"


def build_atempo_chain(speed: float) -> list[str]:
    """يبني سلسلة فلاتر atempo المتسلسلة لتغطية السرعات أقل من 0.5x أو أعلى من 100x."""
    if abs(speed - 1.0) < 1e-6:
        return []
    filters: list[str] = []
    remaining = speed
    while remaining < 0.5 - 1e-9:
        filters.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 100.0:
        filters.append("atempo=100.0")
        remaining /= 100.0
    if abs(remaining - 1.0) > 1e-6:
        filters.append(f"atempo={remaining:.6f}")
    return filters


def build_audio_filter_graph(
    mode: str,
    speed: float,
    volume_db: float,
    silence_cfg: dict,
) -> str | None:
    chain: list[str] = []

    if mode == "silence_only":
        min_dur = float(silence_cfg.get("min_silence_sec", 1.5))
        thresh = float(silence_cfg.get("silence_thresh_db", -35.0))
        pad = float(silence_cfg.get("padding_sec", 0.15))
        if min_dur <= 0:
            raise ValueError("قيمة min_silence_sec يجب أن تكون أكبر من الصفر.")
        if pad < 0:
            raise ValueError("قيمة padding_sec لا يمكن أن تكون سالبة.")
        chain.append(
            f"silenceremove=start_periods=1:start_duration={pad}:start_threshold={thresh}dB:"
            f"stop_periods=-1:stop_duration={min_dur}:stop_threshold={thresh}dB"
        )
    else:
        chain.extend(build_atempo_chain(speed))

    if abs(float(volume_db)) > 1e-6:
        chain.append(f"volume={float(volume_db):+.2f}dB")

    return ",".join(chain) if chain else None


def build_codec_and_quality_args(target_ext: str, audio_cfg: dict) -> list[str]:
    """يولّد معاملات FFmpeg للتردد (-ar) والبِت ريت أو عمق البِت مع دعم 'auto'."""
    args: list[str] = []
    sr = audio_cfg.get("sample_rate", "auto")
    if str(sr).strip().lower() != "auto":
        sr_int = int(sr)
        if sr_int <= 0:
            raise ValueError(f"تردد غير صالح (sample_rate): {sr}")
        args.extend(["-ar", str(sr_int)])

    br = str(audio_cfg.get("bitrate_or_depth", "auto")).strip().lower()
    ext = target_ext.lower()
    if ext == ".wav":
        if br in {"24", "24-bit", "24bit"}:
            args.extend(["-c:a", "pcm_s24le"])
        elif br in {"32", "32-bit", "32bit"}:
            args.extend(["-c:a", "pcm_s32le"])
        else:
            args.extend(["-c:a", "pcm_s16le"])
    elif ext == ".mp3":
        args.extend(["-c:a", "libmp3lame"])
        if br != "auto":
            args.extend(["-b:a", br])
    elif ext == ".m4a":
        args.extend(["-c:a", "aac"])
        if br != "auto":
            args.extend(["-b:a", br])
    elif ext == ".ogg":
        args.extend(["-c:a", "libvorbis"])
        if br != "auto":
            args.extend(["-b:a", br])
    elif ext == ".flac":
        args.extend(["-c:a", "flac"])
    return args


def parse_speed_token_open(token: str | int | float, warn_above: float = 10.0) -> tuple[float, str | None]:
    """
    يقبل أي عدد موجب: صحيح (2, 10, 1024)، عشري (0.5, 1.35)، أو كسر (1/2, 1/1.5).
    يرفض الصفر، السالب، الحروف، أو القسمة على صفر.
    يعيد: (السرعة العشرية, رسالة تحذير اختيارية للسرعات العالية جداً).
    """
    raw = str(token).strip().lower().removesuffix("x").strip()
    if not raw:
        raise ValueError("قيمة السرعة فارغة.")

    if "/" in raw:
        parts = raw.split("/")
        if len(parts) != 2:
            raise ValueError(f"صيغة كسر غير صحيحة: '{token}'. مثال: 1/2 أو 1/1.5")
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
        except ValueError:
            raise ValueError(f"الكسر يجب أن يحتوي على أرقام فقط: '{token}'")
        if num <= 0 or den <= 0:
            raise ValueError(f"البسط والمقام يجب أن يكونا أكبر من الصفر: '{token}'")
        speed = num / den
    else:
        try:
            speed = float(raw)
        except ValueError:
            raise ValueError(f"إدخال سرعة غير صالح: '{token}'. أدخل رقماً أو كسراً.")
        if speed <= 0:
            raise ValueError(f"السرعة يجب أن تكون أكبر من الصفر: '{token}'")

    warning = None
    if speed > warn_above or speed < 0.125:
        warning = (
            f"تنبيه: السرعة {speed:.4g}x خارج النطاق المعتاد (0.125x..{warn_above:g}x) "
            "وقد تضغط الترددات بشدة أو تخرج الصوت عن النطاق المسموع."
        )
    return speed, warning
