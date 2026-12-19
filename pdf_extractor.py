import re, time, numpy as np, pdfplumber, pytesseract
from collections import Counter
from PIL import Image, ImageOps
from pdf2image import convert_from_path
from db_standards import BLACKLIST_WORDS, WHITELIST_WORDS, TOC_MARKERS, PAINT_PATTERNS

def detect_paint_in_text(text: str) -> str:
    low = text.lower()
    for canonical_name, pat in PAINT_PATTERNS:
        if re.search(pat, low):
            return canonical_name
    return ""

def check_lists(text: str) -> tuple:
    low = text.lower()
    if any(bad in low for bad in BLACKLIST_WORDS):
        return (True, 0)
    return (False, sum(1 for good in WHITELIST_WORDS if good in low))

def detect_table_grid(gray_img: Image.Image) -> tuple:
    arr = np.array(gray_img)
    h, w = arr.shape
    binary = (arr < 170).astype(np.uint8)
    v_lines = int(np.sum(np.diff((binary.sum(axis=0) > h * 0.28).astype(int)) == 1))
    h_lines = int(np.sum(np.diff((binary.sum(axis=1) > w * 0.35).astype(int)) == 1))
    return (v_lines >= 8 and h_lines >= 15, v_lines, h_lines)

def fix_landscape_rotation(gray_img: Image.Image) -> Image.Image:
    thumb = gray_img.copy()
    thumb.thumbnail((1000, 1000))
    try:
        markers = ("gost", "гост", "beam", "angle", "channel", "r90", "r150", "r45", "айсберг", "кедр")
        t0 = pytesseract.image_to_string(thumb, lang="rus+eng", config="--psm 6", timeout=5)
        s0 = sum(1 for w in t0.split() if len(w) >= 3 and w.isalpha()) + sum(15 for m in markers if m in t0.lower())
        thumb_90 = thumb.rotate(-90, expand=True)
        t90 = pytesseract.image_to_string(thumb_90, lang="rus+eng", config="--psm 6", timeout=5)
        s90 = sum(1 for w in t90.split() if len(w) >= 3 and w.isalpha()) + sum(15 for m in markers if m in t90.lower())
        if s90 > s0 * 1.05:
            return gray_img.rotate(-90, expand=True)
    except RuntimeError:
        pass
    return gray_img

def extract_toc_links(text: str, total_pages: int) -> set:
    links = set()
    toc_ban = ["сертификат", "лицензи", "выписк", "свидетельств", "реестр", "охране труда", "согласован"]
    for line in text.splitlines():
        low = line.lower()
        if any(bad in low for bad in BLACKLIST_WORDS) or any(b in low for b in toc_ban):
            continue
        if any(good in low for good in WHITELIST_WORDS) or "ведомость" in low or "схема" in low:
            for n in re.findall(r"\b(\d{1,3})\b", line):
                val = int(n)
                for shift in (0, 1, 2):
                    if 1 <= val + shift <= total_pages:
                        links.add(val + shift)
    return links

def extract_project_lines(pdf_path: str, spinner) -> tuple:
    all_lines, cad_pages, toc_found, toc_hints = [], [], False, set()
    detected_paints_counter = Counter()
    skipped_bl, skipped_nogrid, skipped_cad, s100, r235 = 0, 0, 0, 0, 0

    with pdfplumber.open(pdf_path) as pdf:
        total = len(pdf.pages)
        t_scan = time.time()

        for idx, page in enumerate(pdf.pages):
            p_num = idx + 1
            spinner.set_stage(f"Ищем оглавление {p_num}/{total}" if not toc_found else f"Анализ стр. {p_num}/{total}")
            vec_text = (page.extract_text() or "").strip()
            page_area = page.width * page.height
            has_scan = any((im.get("width", 0) * im.get("height", 0)) > (page_area * 0.08) for im in page.images)

            if not toc_found and any(m in vec_text.lower() for m in TOC_MARKERS):
                toc_found = True
                toc_hints.update(extract_toc_links(vec_text, total))
                spinner.log(f"[Стр. {p_num}] Найдено оглавление (вектор) -> целевые листы: {sorted(toc_hints)}")

            if len(vec_text) > 350:
                is_bad, hits = check_lists(vec_text)
                if is_bad:
                    skipped_bl += 1
                    continue
                if hits >= 1 or p_num in toc_hints:
                    spinner.set_stage(f"Вектор стр. {p_num}/{total}")
                    spinner.log(f"[Стр. {p_num}] Вектор принят (белый лист: {hits} совп.)")
                    for l in vec_text.splitlines():
                        if l.strip():
                            all_lines.append((p_num, l.strip()))
                            p_found = detect_paint_in_text(l)
                            if p_found and "ТС" not in p_found:
                                detected_paints_counter[p_found] += 1
                continue

            if not has_scan and len(page.curves) > 400 and p_num not in toc_hints:
                skipped_cad += 1
                cad_pages.append(p_num)
                spinner.log(f"[Стр. {p_num}] Векторный чертеж CAD ({len(page.curves)} кривых) -> в очередь Qwen2.5-VL")
                continue

            if check_lists(vec_text)[0]:
                skipped_bl += 1
                continue

            t_p = time.time()
            imgs_100 = convert_from_path(pdf_path, dpi=100, first_page=p_num, last_page=p_num)
            if not imgs_100:
                continue

            gray_100 = ImageOps.autocontrast(ImageOps.grayscale(imgs_100[0]))
            imgs_100[0].close()
            s100 += 1

            is_grid, v_cnt, h_cnt = detect_table_grid(gray_100)

            if not is_grid and p_num not in toc_hints and (toc_found or p_num > 8):
                skipped_nogrid += 1
                continue

            try:
                prev_txt = pytesseract.image_to_string(gray_100, lang="rus+eng", config="--psm 11", timeout=5)
            except RuntimeError:
                prev_txt = ""

            if not toc_found and any(m in prev_txt.lower() for m in TOC_MARKERS):
                toc_found = True
                toc_hints.update(extract_toc_links(prev_txt, total))
                spinner.log(f"[Стр. {p_num}] Найдено оглавление (скан 100 DPI) -> целевые листы: {sorted(toc_hints)}")

            is_bad, hits = check_lists(prev_txt)
            if is_bad:
                skipped_bl += 1
                continue

            if p_num in toc_hints or (hits >= 1 and is_grid) or hits >= 2 or 'условные обозначения' in prev_txt.lower():
                spinner.set_stage(f"Таблица 235DPI стр.{p_num}")
                imgs_235 = convert_from_path(pdf_path, dpi=235, first_page=p_num, last_page=p_num)
                if imgs_235:
                    gray_235 = ImageOps.autocontrast(ImageOps.grayscale(imgs_235[0]))
                    imgs_235[0].close()
                    if max(gray_235.size) > 2800:
                        gray_235.thumbnail((2800, 2800))
                    gray_235 = fix_landscape_rotation(gray_235)
                    try:
                        full_txt = pytesseract.image_to_string(gray_235, lang="rus+eng", config="--psm 6", timeout=20)
                        for l in full_txt.splitlines():
                            if l.strip():
                                all_lines.append((p_num, l.strip()))
                                p_found = detect_paint_in_text(l)
                                if p_found and "ТС" not in p_found:
                                    detected_paints_counter[p_found] += 1
                        r235 += 1
                        reason = f"слов: {hits}, сетка: {v_cnt}x{h_cnt}" + (", оглавл." if p_num in toc_hints else "")
                        spinner.log(f"[Стр. {p_num}] Таблица прочитана в 235 DPI ({reason}) за {time.time() - t_p:.2f}с")
                    except RuntimeError:
                        spinner.log(f"[Стр. {p_num}] Пропущена по таймауту OCR (>20с)")

        project_main_paint = detected_paints_counter.most_common(1)[0][0] if detected_paints_counter else "Айсберг-401"
        spinner.log(f"Обход {total} стр. за {time.time() - t_scan:.2f}с | 235 DPI: {r235}, CAD-схем: {skipped_cad}, без сетки: {skipped_nogrid}, черный лист: {skipped_bl}")
        spinner.log(f"Основная краска проекта: {project_main_paint}")
    return all_lines, project_main_paint, cad_pages

def parse_elements_from_lines(lines: list, spinner, default_project_paint: str = "Айсберг-401") -> list:
    t_op = time.time()
    spinner.set_stage("Парсинг профилей ГОСТ")
    parsed = []

    prof_pat = re.compile(
        r"(?:(Двутавр|Швеллер|Уголок|Профиль\s*(?:гнутый\s*замкнутый\s*)?|"
        r"Welded\s*I-beam|I-beam|C-channel|Equal\s*leg\s*angle|Closed-type\s*bent\s*shape)\s*)?"
        r"\b([1-9]\d\s*[БШКBK]\s*\d|(?:[1-4]\d|8)\s*[ПУPY]|\d{2,3}\s*[xхX]\s*\d{2,3}\s*[xхX]\s*\d{1,2}|\d{2,3}\s*[xхX]\s*\d{1,2}|\d{3}\s+\d{1,2}\s+\d{3})(?!\d)\b",
        re.IGNORECASE
    )
    welded_only_pat = re.compile(r"\b(Welded\s*I-beam|Сварной\s*двутавр|Двутавр\s*сварн\w*|Двутавр(?=\s*\d+[.,]\d+))\b", re.IGNORECASE)
    r_pat = re.compile(r"\bR\s*(15|30|45|60|90|120|150)\b", re.IGNORECASE)
    mark_pat = re.compile(r"\b([РБКПФС][Р]?\s*[-]?\s*\d+[а-яa-z]?(?:,\s*[РБКПФС][Р]?\s*[-]?\s*\d+[а-яa-z]?)*|Косоуры|Прогоны|Балки|Колонны)\b")
    pages_with_osm = {p for p, l in lines if detect_paint_in_text(l) == "Айсберг-ОСМ"}

    for i in range(len(lines)):
        p_num, line = lines[i]
        m = prof_pat.search(line)
        mw = welded_only_pat.search(line) if not m else None
        if not m and not mw:
            continue

        combined_line = line
        if i + 1 < len(lines) and lines[i + 1][0] == p_num:
            next_line = lines[i + 1][1]
            if not prof_pat.search(next_line) and not welded_only_pat.search(next_line) and re.search(r"\d+[.,]\d+", next_line):
                combined_line = line + " " + next_line

        if m:
            raw_prefix = (m.group(1) or "").strip().lower()
            code_str = re.sub(r"\s+", "", m.group(2)).replace("х", "x").replace("X", "x").upper()
            code_str = code_str.replace("B", "Б").replace("K", "К").replace("P", "П").replace("Y", "У")

            if "welded" in raw_prefix:
                norm_prof = "Сварной двутавр"
            elif "i-beam" in raw_prefix or "двутавр" in raw_prefix or any(ch in code_str for ch in ("Б", "Ш", "К")):
                norm_prof = f"Двутавр {code_str}"
            elif "c-channel" in raw_prefix or "швеллер" in raw_prefix or any(ch in code_str for ch in ("П", "У")):
                norm_prof = f"Швеллер {code_str}"
            elif "angle" in raw_prefix or "уголок" in raw_prefix:
                norm_prof = f"Уголок {code_str.lower()}"
            else:
                norm_prof = f"Профиль {code_str.lower()}"
            tail_start = m.end()
        else:
            norm_prof = "Сварной двутавр"
            tail_start = mw.end()

        rm = r_pat.search(combined_line)
        r_val = f"R{rm.group(1)}" if rm else "R45"

        mm = mark_pat.search(combined_line)
        mark_val = mm.group(1).strip() if mm else "Элемент"

        after_prof = combined_line[tail_start:]
        after_prof = re.sub(r"57837[-.]2017|30245[-.]2003|8240[-.]97|8509[-.]93", "", after_prof)
        before_r = re.split(r"\bR\s*(?:15|30|45|60|90|120|150)\b", after_prof, flags=re.IGNORECASE)[0]
        nums = [float(n.replace(",", ".")) for n in re.findall(r"\b\d+[.,]\d+\b", before_r)]

        if (not nums and norm_prof != "Сварной двутавр") or len(norm_prof) > 22 or re.search(r"\d{6,}", norm_prof):
            continue

        win_txt = " ".join(lines[j][1] for j in range(max(0, i - 1), min(len(lines), i + 2)) if lines[j][0] == p_num)
        explicit_paint = detect_paint_in_text(combined_line) or detect_paint_in_text(win_txt)
        all_line_nums = [float(n.replace(",", ".")) for n in re.findall(r"\b\d+[.,]\d+\b", combined_line)]
        has_osm_sig = any(3.45 <= x <= 3.85 or 5.20 <= x <= 5.75 for x in all_line_nums)
        has_401_sig = any(1.15 <= x <= 1.45 or 1.75 <= x <= 2.15 for x in all_line_nums)

        if explicit_paint:
            row_paint = explicit_paint
        elif r_val == "R90" and has_osm_sig and not has_401_sig:
            row_paint = "Айсберг-ОСМ"
        elif r_val == "R90" and has_401_sig:
            row_paint = "Айсберг-401"
        elif p_num in pages_with_osm and r_val == "R90" and "401" not in combined_line:
            row_paint = "Айсберг-ОСМ"
        else:
            row_paint = default_project_paint

        parsed.append({
            "page": p_num,
            "mark": mark_val,
            "profile": norm_prof,
            "r_limit": r_val,
            "detected_paint": row_paint,
            "extracted_numbers": nums,
            "raw_line": combined_line
        })

    spinner.log(f"Парсинг профилей завершен за {time.time() - t_op:.3f}с (найдено позиций: {len(parsed)})")
    return parsed
