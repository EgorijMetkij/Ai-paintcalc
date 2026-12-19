import math
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from db_standards import STEEL_PROFILES, PAINT_TECH_CARDS

def interpolate_paint(paint_name: str, r_limit: str, ptm: float) -> tuple:
    card = PAINT_TECH_CARDS.get(paint_name, {}).get(r_limit)
    if not card and "Айсберг" in paint_name:
        card = PAINT_TECH_CARDS.get("Айсберг-401", {}).get(r_limit)
    elif not card and "КЕДР" in paint_name:
        card = PAINT_TECH_CARDS.get("КЕДР-S ВМ", {}).get(r_limit)
    if not card:
        return (0.0, 0.0)
    pts = sorted(card, key=lambda x: x[0])
    if ptm <= pts[0][0]:
        return (pts[0][1], pts[0][2])
    if ptm >= pts[-1][0]:
        return (pts[-1][1], pts[-1][2])
    for i in range(len(pts) - 1):
        x1, dft1, cons1 = pts[i]
        x2, dft2, cons2 = pts[i + 1]
        if x1 <= ptm <= x2:
            ratio = (ptm - x1) / (x2 - x1)
            return (round(dft1 + ratio * (dft2 - dft1), 2), round(cons1 + ratio * (cons2 - cons1), 2))
    return (0.0, 0.0)

def calculate_smart_element(mark: str, profile: str, nums: list, sides: int, r_limit: str, paint_name: str, loss_coeff: float = 1.30, gusset_factor: float = 1.07) -> dict:
    if "ТС" in paint_name:
        return {
            "Марка": mark, "Профиль": profile, "Источник данных": "Конструктив (плита)",
            "Длина, м": 0, "Площадь, м2": 0, "ПТМ, мм": 0, "Предел R": r_limit,
            "Состав": paint_name, "ТСП, мм": 0, "Расход база, кг/м2": 0,
            "Коэф. потерь": 1.0, "Итого краски, кг": 0.0
        }

    prof = STEEL_PROFILES.get(profile)
    perim_mm = (prof["P3_mm"] if sides == 3 else prof["P4_mm"]) if prof else 0.0
    gost_ptm = round(prof["F_mm2"] / perim_mm, 2) if (prof and perim_mm) else 0.0

    area_m2, length_m, ptm_mm = 0.0, 0.0, gost_ptm
    source_mode = "По умолчанию (10м)"

    # Случай 1: Полная таблица КМ/ОГЗ (>= 5 чисел: ПТМ, Длина, Площадь, Толщина, Расход...)
    if len(nums) >= 5 and 1.5 <= nums[0] <= 20.0 and nums[2] > nums[0]:
        ptm_mm = nums[0]
        length_m = nums[1]
        area_m2 = nums[2]
        source_mode = "Из таблицы (ПТМ + L + S)"
    # Случай 2: Графическая ведомость [Площадь_м2, ПТМ_мм, ...] (даже если площадь < 20 м2!)
    elif len(nums) >= 2 and 1.5 <= nums[1] <= 20.0:
        area_m2 = nums[0]
        ptm_mm = nums[1]
        length_m = round(area_m2 / (perim_mm / 1000.0), 2) if perim_mm else 0.0
        source_mode = "Из ведомости (S + ПТМ)"
    elif len(nums) == 1:
        length_m = nums[0]
        area_m2 = round(length_m * (perim_mm / 1000.0), 2) if perim_mm else 0.0
        source_mode = "Расчет по длине КМ"
    else:
        length_m = 10.0
        area_m2 = round(length_m * (perim_mm / 1000.0), 2) if perim_mm else 0.0

    # Учитываем +7% на фасонки (gusset_factor=1.07), если площадь взята не из готовой сводки
    calc_area = round(area_m2 * gusset_factor, 2) if "Из ведомости" not in source_mode else area_m2
    dft_mm, base_cons = interpolate_paint(paint_name, r_limit, ptm_mm)
    total_kg = round(calc_area * base_cons * loss_coeff, 2)

    return {
        "Марка": mark, "Профиль": profile, "Источник данных": source_mode,
        "Длина, м": length_m, "Площадь (+7%), м2": calc_area, "ПТМ, мм": ptm_mm,
        "Предел R": r_limit, "Состав": paint_name, "ТСП, мм": dft_mm,
        "Расход база, кг/м2": base_cons, "Коэф. потерь": loss_coeff, "Итого краски, кг": total_kg
    }

def export_excel(rows: list, out_path: str):
    if not rows:
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Смета окраски"
    headers = list(rows[0].keys())
    ws.append(headers)

    fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col)
        c.fill = fill
        c.font = font
        c.alignment = Alignment(horizontal="center")

    total_area = sum(float(r.get("Площадь (+7%), м2", 0) or 0) for r in rows)
    total_kg = sum(float(r.get("Итого краски, кг", 0) or 0) for r in rows)
    for r in rows:
        ws.append([r.get(h, "") for h in headers])

    buckets_25kg = math.ceil(total_kg / 25.0) if total_kg > 0 else 0
    primer_kg = round(total_area * 0.18 * 1.30, 2)
    ws.append([
        "ИТОГО ПО ПРОЕКТУ:", "", "", "", round(total_area, 2), "", "",
        f"Ведер (по 25 кг): {buckets_25kg} шт. | Грунт: ~{primer_kg} кг", "", "", "", round(total_kg, 2)
    ])
    last_row = ws.max_row
    sum_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=last_row, column=col)
        c.fill = sum_fill
        c.font = Font(bold=True)

    wb.save(out_path)
