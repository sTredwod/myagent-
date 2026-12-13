"""Conservative, read-only analysis of a Hardware Doctor telemetry session."""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any, Iterable


DEFAULT_THRESHOLDS = {
    "cpu_temperature_c": 90.0,
    "gpu_temperature_c": 85.0,
    "ram_usage_percent": 95.0,
    "gpu_memory_percent": 95.0,
    "gpu_fan_zero_temperature_c": 80.0,
    "high_cpu_load_percent": 85.0,
    "high_gpu_load_percent": 85.0,
}


def _num(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _median_interval(samples: list[dict[str, Any]]) -> float | None:
    deltas = []
    for left, right in zip(samples, samples[1:]):
        a, b = _num(left.get("timestamp")), _num(right.get("timestamp"))
        if a is not None and b is not None and b > a:
            deltas.append(b - a)
    return median(deltas) if deltas else None


def _longest_sustained_run(
    samples: list[dict[str, Any]],
    predicate,
    minimum_duration: float,
    minimum_samples: int = 3,
) -> list[dict[str, Any]]:
    """Return the longest run meeting predicate without crossing large data gaps."""
    interval = _median_interval(samples) or 1.0
    max_gap = max(3.0, interval * 3.5)
    best: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    previous_ts: float | None = None

    for sample in samples:
        timestamp = _num(sample.get("timestamp"))
        if timestamp is None:
            continue
        if previous_ts is not None and timestamp - previous_ts > max_gap:
            if len(current) > len(best):
                best = current
            current = []
        previous_ts = timestamp
        if predicate(sample):
            current.append(sample)
        else:
            if len(current) > len(best):
                best = current
            current = []

    if len(current) > len(best):
        best = current

    if len(best) < minimum_samples:
        return []
    start = _num(best[0].get("timestamp"))
    end = _num(best[-1].get("timestamp"))
    if start is None or end is None or end - start < minimum_duration:
        return []
    return best


def _pearson(samples: list[dict[str, Any]], x_field: str, y_field: str) -> float | None:
    pairs = [
        (x, y)
        for sample in samples
        if (x := _num(sample.get(x_field))) is not None
        and (y := _num(sample.get(y_field))) is not None
    ]
    if len(pairs) < 8:
        return None
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    denominator_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    denominator_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if denominator_x == 0 or denominator_y == 0:
        return None
    return round(numerator / (denominator_x * denominator_y), 3)


def _stats(samples: list[dict[str, Any]], field: str) -> dict[str, float | None]:
    values = [value for sample in samples if (value := _num(sample.get(field))) is not None]
    if not values:
        return {"min": None, "max": None, "avg": None, "latest": None}
    return {
        "min": round(min(values), 1),
        "max": round(max(values), 1),
        "avg": round(sum(values) / len(values), 1),
        "latest": round(values[-1], 1),
    }


def analyze_telemetry(
    samples: Iterable[dict[str, Any]],
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Analyze a chronological telemetry sample sequence using conservative heuristics."""
    rows = sorted(
        [dict(item) for item in samples if isinstance(item, dict)],
        key=lambda item: _num(item.get("timestamp")) or 0.0,
    )
    limits = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        for key, value in thresholds.items():
            parsed = _num(value)
            if parsed is not None and key in limits:
                limits[key] = parsed

    if not rows:
        return {
            "status": "insufficient_data",
            "samples": 0,
            "duration_seconds": 0.0,
            "findings": [],
            "metrics": {},
            "correlations": {},
            "missing_data": ["Нет измерений телеметрии"],
        }

    first_ts = _num(rows[0].get("timestamp")) or 0.0
    last_ts = _num(rows[-1].get("timestamp")) or first_ts
    duration = max(0.0, last_ts - first_ts)
    findings: list[dict[str, Any]] = []

    def add(code: str, severity: str, title: str, evidence: str, recommendation: str) -> None:
        if not any(item["code"] == code for item in findings):
            findings.append({
                "code": code,
                "severity": severity,
                "title": title,
                "evidence": evidence,
                "recommendation": recommendation,
            })

    sustained_checks = (
        (
            "cpu_temperature_high", "warning", "Длительно высокая температура CPU",
            "cpu_temperature_c", limits["cpu_temperature_c"], 10.0,
            "Температура CPU оставалась на уровне порога не менее 10 секунд.",
            "Проверьте охлаждение CPU, обороты вентиляторов, крепление кулера и температуру в корпусе. Сверьте результат с лимитами конкретного процессора.",
            None, None,
        ),
        (
            "gpu_temperature_high", "warning", "Длительно высокая температура GPU",
            "gpu_temperature_c", limits["gpu_temperature_c"], 15.0,
            "Температура GPU оставалась на уровне порога не менее 15 секунд.",
            "Проверьте воздушный поток корпуса, чистоту радиатора и работу вентиляторов. Сверьте температуру с целевыми значениями конкретной видеокарты.",
            None, None,
        ),
        (
            "ram_pressure", "warning", "Высокая занятость оперативной памяти",
            "ram_usage_percent", limits["ram_usage_percent"], 15.0,
            "Использование физической RAM длительно превышало порог.",
            "Посмотрите процессы с наибольшим потреблением памяти и проверьте, не растёт ли использование RAM со временем.",
            None, None,
        ),
        (
            "vram_pressure", "warning", "Почти полностью занята видеопамять",
            "gpu_memory_percent", limits["gpu_memory_percent"], 10.0,
            "Использование VRAM длительно превышало порог.",
            "Проверьте потребление видеопамяти игрой и фоновыми приложениями. При нехватке VRAM возможны подгрузки и снижение плавности.",
            None, None,
        ),
    )
    for code, severity, title, field, threshold, duration_s, evidence, recommendation, _, _ in sustained_checks:
        run = _longest_sustained_run(
            rows,
            lambda item, f=field, t=threshold: (_num(item.get(f)) is not None and _num(item.get(f)) >= t),
            duration_s,
        )
        if run:
            values = [_num(item.get(field)) for item in run]
            valid = [value for value in values if value is not None]
            add(
                code, severity, title,
                f"{evidence} Максимум за участок: {max(valid):.1f}; длительность: "
                f"{(_num(run[-1].get('timestamp')) or 0) - (_num(run[0].get('timestamp')) or 0):.1f} с.",
                recommendation,
            )

    # A zero-RPM GPU fan can be normal at low temperature; flag only sustained hot/high-load cases.
    fan_run = _longest_sustained_run(
        rows,
        lambda item: (
            _num(item.get("gpu_fan_percent")) == 0
            and (_num(item.get("gpu_temperature_c")) or 0) >= limits["gpu_fan_zero_temperature_c"]
            and (_num(item.get("gpu_utilization_percent")) or 0) >= limits["high_gpu_load_percent"]
        ),
        10.0,
    )
    if fan_run:
        add(
            "gpu_fan_zero_under_load", "warning", "Вентилятор GPU не показывает вращение при высокой температуре и нагрузке",
            f"В течение не менее 10 секунд вентилятор сообщал 0% при температуре GPU от "
            f"{limits['gpu_fan_zero_temperature_c']:.0f} °C и загрузке от {limits['high_gpu_load_percent']:.0f}%.",
            "Проверьте вентиляторы визуально и кривую охлаждения. Значение датчика может быть недоступно или некорректно; подтвердите его независимым наблюдением.",
        )

    # Detect a rapid temperature rise only when the component is meaningfully loaded.
    for field, load_field, load_limit, code, label in (
        ("gpu_temperature_c", "gpu_utilization_percent", 60.0, "gpu_rapid_temp_rise", "GPU"),
        ("cpu_temperature_c", "cpu_usage_percent", 60.0, "cpu_rapid_temp_rise", "CPU"),
    ):
        candidate = None
        for end_index, end_sample in enumerate(rows):
            end_ts = _num(end_sample.get("timestamp"))
            end_temp = _num(end_sample.get(field))
            load = _num(end_sample.get(load_field))
            if end_ts is None or end_temp is None or load is None or load < load_limit:
                continue
            for start_sample in rows[max(0, end_index - 100):end_index]:
                start_ts = _num(start_sample.get("timestamp"))
                start_temp = _num(start_sample.get(field))
                if start_ts is None or start_temp is None:
                    continue
                delta_t = end_ts - start_ts
                delta_temp = end_temp - start_temp
                if 1.0 <= delta_t <= 30.0 and delta_temp >= 12.0:
                    if candidate is None or delta_temp > candidate[0]:
                        candidate = (delta_temp, delta_t, start_temp, end_temp, load)
        if candidate:
            delta_temp, delta_t, start_temp, end_temp, load = candidate
            add(
                code, "info", f"Быстрый рост температуры {label}",
                f"Температура выросла на {delta_temp:.1f} °C за {delta_t:.1f} с при загрузке около {load:.0f}%.",
                "Сравните поведение с обычной игровой сессией и проверьте, стабилизируется ли температура.",
            )

    # Frequency drop is a clue only when high temperature and high utilization coincide.
    cpu_frequency_run = _longest_sustained_run(
        rows,
        lambda item: (
            (_num(item.get("cpu_temperature_c")) or 0) >= limits["cpu_temperature_c"]
            and (_num(item.get("cpu_usage_percent")) or 0) >= limits["high_cpu_load_percent"]
            and (_num(item.get("cpu_frequency_percent")) is not None)
            and (_num(item.get("cpu_frequency_percent")) or 0) <= 70.0
        ),
        5.0,
    )
    if cpu_frequency_run:
        add(
            "possible_cpu_clock_limit", "warning", "Возможное ограничение частоты CPU под нагрузкой",
            "Одновременно наблюдались высокая температура, высокая загрузка и частота не выше 70% от максимума, сообщаемого ОС, не менее 5 секунд.",
            "Проверьте охлаждение, режим питания и ограничения мощности.",
        )

    high_gpu_samples = [
        item for item in rows
        if (_num(item.get("gpu_utilization_percent")) or 0) >= limits["high_gpu_load_percent"]
        and _num(item.get("gpu_core_clock_mhz")) is not None
    ]
    gpu_clock_peak = max((_num(item.get("gpu_core_clock_mhz")) or 0) for item in high_gpu_samples) if high_gpu_samples else 0
    gpu_clock_run = _longest_sustained_run(
        rows,
        lambda item: (
            (_num(item.get("gpu_temperature_c")) or 0) >= limits["gpu_temperature_c"]
            and (_num(item.get("gpu_utilization_percent")) or 0) >= limits["high_gpu_load_percent"]
            and gpu_clock_peak > 0
            and (_num(item.get("gpu_core_clock_mhz")) or gpu_clock_peak) <= gpu_clock_peak * 0.70
        ),
        5.0,
    )
    if gpu_clock_run:
        add(
            "possible_gpu_clock_limit", "warning", "Возможное снижение частоты GPU под высокой нагрузкой",
            "При высокой температуре и загрузке частота ядра длительно была ниже 70% от максимума, наблюдавшегося в этой сессии под высокой нагрузкой.",
            "Проверьте температурный режим, лимит мощности и настройки драйвера.",
        )

    metrics = {
        field: _stats(rows, field)
        for field in (
            "cpu_usage_percent", "cpu_temperature_c", "cpu_frequency_mhz",
            "cpu_frequency_percent", "ram_usage_percent", "gpu_utilization_percent",
            "gpu_temperature_c", "gpu_memory_percent", "gpu_power_w",
            "gpu_core_clock_mhz", "gpu_memory_clock_mhz", "gpu_fan_percent",
        )
    }
    correlations = {
        "cpu_load_vs_temperature": _pearson(rows, "cpu_usage_percent", "cpu_temperature_c"),
        "gpu_load_vs_temperature": _pearson(rows, "gpu_utilization_percent", "gpu_temperature_c"),
        "gpu_load_vs_core_clock": _pearson(rows, "gpu_utilization_percent", "gpu_core_clock_mhz"),
    }
    missing = []
    for field, label in (
        ("cpu_temperature_c", "Температура CPU"),
        ("gpu_temperature_c", "Температура GPU"),
        ("cpu_frequency_mhz", "Частота CPU"),
        ("gpu_core_clock_mhz", "Частота ядра GPU"),
        ("gpu_fan_percent", "Обороты вентилятора GPU"),
    ):
        if not any(_num(item.get(field)) is not None for item in rows):
            missing.append(label)

    warnings = [item for item in findings if item["severity"] == "warning"]
    status = "attention" if warnings else ("watch" if findings else "ok")
    interval = _median_interval(rows)
    return {
        "status": status,
        "samples": len(rows),
        "duration_seconds": round(duration, 2),
        "median_sample_interval_seconds": round(interval, 3) if interval is not None else None,
        "findings": findings,
        "metrics": metrics,
        "correlations": correlations,
        "missing_data": missing,
        "thresholds": limits,
    }


def build_auto_doctor_report(
    samples: Iterable[dict[str, Any]],
    *,
    selected_interval_seconds: float | None = None,
) -> dict[str, Any]:
    rows = [dict(item) for item in samples if isinstance(item, dict)]
    analysis = analyze_telemetry(rows)
    return {
        "application": "Hardware Doctor",
        "report_type": "auto_doctor_session",
        "report_created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "selected_interval_seconds": selected_interval_seconds,
        "analysis": analysis,
        "samples": rows,
    }


def save_auto_doctor_report(report: dict[str, Any], directory: str | Path) -> tuple[Path, Path]:
    """Save machine-readable JSON and a human-readable Markdown session report."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "auto_doctor.json"
    markdown_path = target / "auto_doctor.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    analysis = report.get("analysis") or {}
    status_labels = {
        "ok": "Критических признаков по выбранным правилам не выявлено",
        "watch": "Есть признаки, требующие наблюдения",
        "attention": "Обнаружены признаки, требующие внимания",
        "insufficient_data": "Недостаточно данных",
    }
    lines = [
        "# Hardware Doctor — отчёт Auto Doctor",
        "",
        f"- Создан: {report.get('report_created_at', 'н/д')}",
        f"- Статус: **{status_labels.get(analysis.get('status'), analysis.get('status', 'н/д'))}**",
        f"- Измерений: {analysis.get('samples', 0)}",
        f"- Длительность: {analysis.get('duration_seconds', 0)} с",
        f"- Выбранный интервал: {report.get('selected_interval_seconds') or 'не указан'} с",
        "",
        "## Обнаруженные признаки",
        "",
    ]
    findings = analysis.get("findings") or []
    if findings:
        for index, item in enumerate(findings, 1):
            lines.extend([
                f"### {index}. [{str(item.get('severity', 'info')).upper()}] {item.get('title', item.get('code'))}",
                f"- Наблюдение: {item.get('evidence', '')}",
                f"- Рекомендация: {item.get('recommendation', '')}",
                "",
            ])
    else:
        lines.append("По текущим измерениям признаков, требующих внимания, не выявлено.")
    lines.extend(["", "## Сводка показателей", ""])
    for field, stats in (analysis.get("metrics") or {}).items():
        lines.append(
            f"- `{field}`: min={stats.get('min')}, max={stats.get('max')}, "
            f"avg={stats.get('avg')}, latest={stats.get('latest')}"
        )
    lines.extend(["", "## Корреляции", ""])
    for name, value in (analysis.get("correlations") or {}).items():
        lines.append(f"- `{name}`: {value if value is not None else 'недостаточно данных'}")
    lines.extend(["", "## Недоступные показатели", ""])
    missing = analysis.get("missing_data") or []
    lines.extend([f"- {item}" for item in missing] if missing else ["Нет отсутствующих показателей среди отслеживаемых полей."])
    lines.append("")
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, markdown_path
