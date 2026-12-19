import sys, time, shutil, threading

SPINNERS = {
    "blocks": ["⣾", "⣽", "⣻", "⢿", "⡿", "⣟", "⣯", "⣷", "⠋", "⠙", "⠚", "⠞", "⠖", "⠦", "⠴", "⠲", "⠳", "⠓"]
}

def format_smart_time(seconds: float) -> str:
    total_sec = int(seconds)
    hours, mins, secs = total_sec // 3600, (total_sec % 3600) // 60, seconds % 60
    return f"{hours:02d}:{mins:02d}:{int(secs):02d}" if hours > 0 else f"{mins:02d}:{secs:04.1f}"

class LiveSpinner:
    def __init__(self, style: str = "blocks", log_file: str = "pipeline_full.log"):
        self.frames = SPINNERS.get(style, SPINNERS["blocks"])
        self.short_status = "Старт конвейера"
        self.t_start = time.time()
        self.log_file = log_file
        self._stop_event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        open(self.log_file, "w", encoding="utf-8").close()

    def start(self):
        self.t_start = time.time()
        self._stop_event.clear()
        sys.stdout.write("\033[3J\033[2J\033[H")
        sys.stdout.flush()
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def set_stage(self, three_words: str):
        with self._lock:
            self.short_status = " ".join(three_words.split()[:3])

    def log(self, detailed_msg: str):
        ts = format_smart_time(time.time() - self.t_start)
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {detailed_msg}\n")

    def _spin(self):
        idx = 0
        while not self._stop_event.is_set():
            with self._lock:
                frame = self.frames[idx % len(self.frames)]
                t_str = format_smart_time(time.time() - self.t_start)
                term_w = shutil.get_terminal_size((45, 20)).columns
                avail = max(10, term_w - len(t_str) - 6)
                center = self.short_status[:avail].ljust(avail)
                sys.stdout.write(f"\033[H\033[K \033[96m{frame}\033[0m {center} \033[90m{t_str}\033[0m ")
                sys.stdout.flush()
            idx += 1
            time.sleep(0.08)

    def stop(self, final_msg: str = "Готово!"):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=0.5)
        t_str = format_smart_time(time.time() - self.t_start)
        sys.stdout.write(f"\033[3J\033[2J\033[H \033[92m✔\033[0m {final_msg} [{t_str}]\n")
        sys.stdout.flush()
