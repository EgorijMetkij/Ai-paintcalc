import os, json, base64, urllib.request
from PIL import Image, ImageOps
from pdf2image import convert_from_path

SERVER_HEALTH_URL = "http://localhost:8080/health"
SERVER_CHAT_URL = "http://localhost:8080/v1/chat/completions"

def is_vlm_server_running() -> bool:
    """Проверяет, запущен ли локальный llama-server с Qwen2.5-VL на порту 8080."""
    try:
        req = urllib.request.Request(SERVER_HEALTH_URL, method="GET")
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status in (200, 503)
    except Exception:
        # Запасная проверка через корневой URL /v1/models
        try:
            with urllib.request.urlopen("http://localhost:8080/v1/models", timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

def ensure_vlm_or_prompt(spinner, cad_pages: list) -> bool:
    """
    Если найдены графические чертежи (CAD-схемы), но Qwen2.5-VL не запущена —
    останавливает спиннер, выводит инструкцию запуска и ждет решения пользователя.
    Возвращает True (если сервер запущен и можно анализировать) или False (если пользователь выбрал пропустить).
    """
    if not cad_pages:
        return False

    if is_vlm_server_running():
        return True

    # Останавливаем спиннер, чтобы вывести интерактивное предупреждение
    spinner.stop(final_msg="Пауза: требуются графические чертежи")
    print("\n" + "!" * 50)
    print(f"ВНИМАНИЕ: Найдены графические чертежи/схемы (стр. {cad_pages}),")
    print("для чтения которых нужна локальная нейросеть Qwen2.5-VL, но сервер не запущен!")
    print("!" * 50)
    print("\nОткройте ВТОРУЮ вкладку Termux (свайп слева -> New session) и запустите:\n")
    print("  cd ~/llama.cpp/build/bin && LD_LIBRARY_PATH=../lib ./llama-server \\")
    print("    -m /sdcard/Download/Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf \\")
    print("    --mmproj /sdcard/Download/mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf \\")
    print("    --host 127.0.0.1 --port 8080 -c 4096 -np 1 -ngl 99\n")

    while True:
        ans = input("Нажмите [Enter], когда запустите Qwen2.5-VL (или введите 's' чтобы пропустить чертежи): ").strip().lower()
        if ans == "s":
            spinner.start()
            spinner.log(f"[VLM] Пользователь пропустил анализ графических схем (стр. {cad_pages}).")
            return False
        if is_vlm_server_running():
            spinner.start()
            spinner.log("[VLM] Соединение с Qwen2.5-VL успешно установлено!")
            return True
        print("  [!] Сервер на порту 8080 пока не отвечает. Дождитесь надписи 'server is listening' и нажмите Enter.")

def analyze_cad_pages_with_vlm(pdf_path: str, cad_pages: list, spinner) -> list:
    """Отправляет отобранные графические чертежи в Qwen2.5-VL и возвращает извлеченные строки."""
    vlm_lines = []
    for p_num in cad_pages:
        spinner.set_stage(f"VLM анализ стр.{p_num}")
        imgs = convert_from_path(pdf_path, dpi=180, first_page=p_num, last_page=p_num)
        if not imgs:
            continue

        img = imgs[0]
        # Ограничиваем размер до 1400px (оптимально для >=1024 визуальных токенов без зацикливания)
        if max(img.size) > 1400:
            img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        img = ImageOps.autocontrast(img)

        tmp_jpg = f"tmp_vlm_p{p_num}.jpg"
        img.save(tmp_jpg, "JPEG", quality=90)
        img.close()

        with open(tmp_jpg, "rb") as f:
            img_b64 = base64.b64encode(f.read()).decode("utf-8")
        os.remove(tmp_jpg)

        prompt = (
            "Перед тобой строительный чертеж металлоконструкций (схема расположения элементов). "
            "Выпиши списком все марки элементов (например, К1, Б1, Р1, Ф1) и их профили (двутавры, швеллеры, трубы), "
            "а также требования к окраске или пределу огнестойкости R, если они указаны на листе. "
            "Формат каждой строки: Марка | Профиль | R_предел | Примечание"
        )

        payload = {
            "model": "qwen2.5-vl",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
                    ]
                }
            ],
            "temperature": 0.1,
            "repeat_penalty": 1.15,
            "max_tokens": 800
        }

        req = urllib.request.Request(
            SERVER_CHAT_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                ans = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"]
                spinner.log(f"[VLM Стр. {p_num}] Распознано строк со схемы: {len(ans.splitlines())}")
                for line in ans.splitlines():
                    if line.strip():
                        vlm_lines.append((p_num, line.strip()))
        except Exception as e:
            spinner.log(f"[VLM Стр. {p_num}] Ошибка запроса: {e}")

    return vlm_lines
