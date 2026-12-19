import os, sys, json, time, glob
from ui_spinner import LiveSpinner
from pdf_extractor import extract_project_lines, parse_elements_from_lines
from paint_calculator import calculate_smart_element, export_excel
from db_standards import PAINT_TECH_CARDS
from vlm_schematic import ensure_vlm_or_prompt, analyze_cad_pages_with_vlm

def interactive_select() -> tuple:
    pdfs = sorted(glob.glob("/sdcard/Download/*.pdf"), key=os.path.getmtime, reverse=True)
    if not pdfs:
        print("В папке /sdcard/Download не найдено PDF-файлов.")
        sys.exit(1)

    print("\n=== 1. ВЫБЕРИТЕ PDF-ПРОЕКТ ===")
    for i, path in enumerate(pdfs[:15], 1):
        size_mb = os.path.getsize(path) / (1024 * 1024)
        print(f"  {i:2d}. {os.path.basename(path)} ({size_mb:.1f} МБ)")

    choice = input("\nНомер файла [1]: ").strip()
    idx = (int(choice) - 1) if choice.isdigit() and 1 <= int(choice) <= len(pdfs[:15]) else 0
    selected_pdf = pdfs[idx]

    paints = list(PAINT_TECH_CARDS.keys())
    print("\n=== 2. ВЫБЕРИТЕ СОСТАВ ===")
    print("  0. АВТООПРЕДЕЛЕНИЕ ИЗ ПРОЕКТА (рекомендуется)")
    for i, p_name in enumerate(paints, 1):
        print(f"  {i}. {p_name}")

    p_choice = input("\nНомер состава [0]: ").strip()
    selected_paint = paints[int(p_choice) - 1] if (p_choice.isdigit() and 1 <= int(p_choice) <= len(paints)) else "AUTO"

    print("\n=== 3. ПОТЕРИ КРАСКИ ПРИ НАНЕСЕНИИ ===")
    print("  1. Цех / закрытое помещение (20% -> коэф. 1.20)")
    print("  2. Стройплощадка БВР (30% -> коэф. 1.30) [по умолчанию]")
    print("  3. Кисть / валик (10% -> коэф. 1.10)")
    print("  Или введите свой % потерь (например: 25 или 0)")
    loss_in = input("\nВыбор или % потерь [30%]: ").strip().replace("%", "")
    if loss_in == "1":
        loss_coeff = 1.20
    elif loss_in == "2" or loss_in == "":
        loss_coeff = 1.30
    elif loss_in == "3":
        loss_coeff = 1.10
    else:
        try:
            val = float(loss_in.replace(",", "."))
            loss_coeff = round(1.0 + (val / 100.0 if val >= 1.0 or val == 0 else val), 3)
        except ValueError:
            loss_coeff = 1.30

    print("\n=== 4. НАДБАВКА НА ФАСОНКИ И СОЕДИНЕНИЯ ===")
    gusset_in = input("Введите % на фасонки (Enter = 7%, 0 = без надбавки): ").strip().replace("%", "")
    if gusset_in == "":
        gusset_factor = 1.07
    else:
        try:
            g_val = float(gusset_in.replace(",", "."))
            gusset_factor = round(1.0 + g_val / 100.0, 3)
        except ValueError:
            gusset_factor = 1.07

    return selected_pdf, selected_paint, loss_coeff, gusset_factor

def run_pipeline(pdf_path: str, forced_paint: str = "AUTO", loss_coeff: float = 1.30, gusset_factor: float = 1.07):
    

    log_path = "pipeline_full.log"
    spinner = LiveSpinner(style="blocks", log_file=log_path)
    spinner.start()
    t0, total_found = spinner.t_start, 0
    try:
        spinner.log(f"=== СТАРТ: {os.path.basename(pdf_path)} | Краска: {forced_paint} | Потери: x{loss_coeff} | Фасонки: x{gusset_factor} ===")
        raw_lines, auto_main_paint, cad_pages = extract_project_lines(pdf_path, spinner)
        if cad_pages and ensure_vlm_or_prompt(spinner, cad_pages):
            vlm_lines = analyze_cad_pages_with_vlm(pdf_path, cad_pages, spinner)
            raw_lines.extend(vlm_lines)

        elements = parse_elements_from_lines(raw_lines, spinner, default_project_paint=auto_main_paint)
        total_found = len(elements)

        with open("extracted_elements.json", "w", encoding="utf-8") as f:
            json.dump(elements, f, ensure_ascii=False, indent=2)

        t_calc = time.time()
        spinner.set_stage("Считаем расход краски")
        calc_results = []
        for el in elements:
            paint_to_use = el["detected_paint"] if forced_paint == "AUTO" else forced_paint
            if forced_paint == "AUTO" and paint_to_use == "Айсберг-ОСМ" and el["r_limit"] in ("R15", "R45", "R150"):
                paint_to_use = "Айсберг-401"
            mark_label = el["mark"] if f"стр.{el['page']}" in el["mark"] else f"{el['mark']} (стр.{el['page']})"
            calc_results.append(
                calculate_smart_element(
                    mark=mark_label,
                    profile=el["profile"],
                    nums=el["extracted_numbers"],
                    sides=3,
                    r_limit=el["r_limit"],
                    paint_name=paint_to_use,
                    loss_coeff=loss_coeff,
                    gusset_factor=gusset_factor
                )
            )

        # Очистка от дублей и мусорных строк с нулевой площадью, если есть точные ведомости
        vedomost_rows = [r for r in calc_results if "Из ведомости" in r["Источник данных"] and r["Площадь (+7%), м2"] > 0]
        if len(vedomost_rows) >= 5:
            calc_results = vedomost_rows
            total_found = len(calc_results)

        spinner.set_stage("Сохраняем в Excel")
        out_dir = "/sdcard/Download/AI-paint"
        os.makedirs(out_dir, exist_ok=True)
        existing = [f for f in os.listdir(out_dir) if f.endswith(".xlsx")]
        next_num = len(existing) + 1
        safe_pdf_name = os.path.splitext(os.path.basename(pdf_path))[0].replace(" ", "_")[:35]
        out_xlsx = os.path.join(out_dir, f"{next_num:03d}_{safe_pdf_name}.xlsx")
        export_excel(calc_results, out_xlsx)
        spinner.log(f"Расчет и экспорт завершены за {time.time() - t_calc:.3f}с -> {out_xlsx}")
        spinner.log(f"=== КОНВЕЙЕР ЗАВЕРШЕН | Время: {time.time() - t0:.2f}с | Позиций: {total_found} ===")
    finally:
        spinner.stop(final_msg=f"Готово! Позиций: {total_found}")

    print("\n" + "=" * 45)
    print("ПОЛНЫЙ ЛОГ ВЫПОЛНЕНИЯ:")
    print("=" * 45)
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8") as f:
            print(f.read().strip())

if __name__ == "__main__":
    sys.stdout.write("\033[3J\033[2J\033[H")
    sys.stdout.flush()
    if len(sys.argv) >= 2:
        p_arg = sys.argv[1]
        paint_arg = sys.argv[2] if len(sys.argv) > 2 else "AUTO"
        loss_arg = float(sys.argv[3]) if len(sys.argv) > 3 else 1.30
        gusset_arg = float(sys.argv[4]) if len(sys.argv) > 4 else 1.07
        run_pipeline(p_arg, paint_arg, loss_arg, gusset_arg)
    else:
        pdf_sel, paint_sel, loss_sel, gusset_sel = interactive_select()
        run_pipeline(pdf_sel, paint_sel, loss_sel, gusset_sel)
