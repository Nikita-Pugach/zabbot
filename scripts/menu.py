"""Interactive launcher for local development.

Run: uv run python scripts/menu.py  (or double-click zabbot.cmd)
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
LOGS = ROOT / "logs"
PID_FILE = LOGS / "app.pid"
APP_LOG = LOGS / "app.log"
ZABBIX_COMPOSE = ROOT / "dev" / "zabbix" / "docker-compose.yml"

ZABBIX_URL = "http://localhost:8080"
APP_URL = "http://localhost:8000"
OLLAMA_URL = "http://localhost:11434"
OLLAMA_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"

PRESETS = {
    "1": ("OpenRouter (Nemotron, бесплатно)", "openrouter",
          "https://openrouter.ai/api/v1", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    "2": ("Ollama qwen2.5:3b (быстро)", "ollama",
          "http://localhost:11434/v1", "qwen2.5:3b"),
    "3": ("Ollama qwen2.5:7b (точнее, медленнее)", "ollama",
          "http://localhost:11434/v1", "qwen2.5:7b"),
}


def run(args: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=ROOT, text=True, capture_output=True, check=check, encoding="utf-8", errors="replace"
    )


def docker_ok() -> bool:
    try:
        return run(["docker", "info"]).returncode == 0
    except FileNotFoundError:
        return False


def docker_desktop() -> Path | None:
    """Find Docker Desktop in the usual install locations."""
    local = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates = [
        os.environ.get("DOCKER_DESKTOP_EXE"),
        os.path.join(program_files, "Docker", "Docker", "Docker Desktop.exe"),
        os.path.join(local, "Programs", "DockerDesktop", "Docker Desktop.exe"),
        os.path.join(local, "Programs", "Docker", "Docker", "Docker Desktop.exe"),
        os.path.join(program_files, "Docker", "Docker Desktop.exe"),
    ]
    for value in candidates:
        if value and Path(value).exists():
            return Path(value)
    return None


def ensure_docker() -> bool:
    """Start Docker Desktop on demand; the daemon takes a while to come up."""
    if docker_ok():
        return True

    exe = docker_desktop()
    if exe is None:
        print("Docker Desktop не найден. Запустите его вручную или задайте DOCKER_DESKTOP_EXE.")
        return False

    answer = input("Docker не запущен. Запустить Docker Desktop? (y/n) ").strip().lower()
    if answer != "y":
        print("Без Docker это действие недоступно.")
        return False

    print("Запускаю Docker Desktop…")
    subprocess.Popen([str(exe)])
    for _ in range(90):
        if docker_ok():
            print("Docker готов.")
            return True
        time.sleep(1)
    print("Docker не поднялся за 90 секунд.")
    return False


def http_ok(url: str, *, post: dict | None = None, timeout: float = 3.0) -> bool:
    try:
        if post is None:
            return httpx.get(url, timeout=timeout).status_code < 400
        return httpx.post(url, json=post, timeout=timeout).status_code < 400
    except Exception:  # noqa: BLE001
        return False


def zabbix_ok() -> bool:
    return http_ok(
        f"{ZABBIX_URL}/api_jsonrpc.php",
        post={"jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1},
    )


def port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def ollama_ok() -> bool:
    return http_ok(f"{OLLAMA_URL}/api/version", timeout=0.8)


def start_ollama() -> bool:
    """Ollama may be removed from autostart, so bring the server up on demand."""
    if ollama_ok():
        return True
    if not OLLAMA_EXE.exists():
        print(f"Ollama не найдена: {OLLAMA_EXE}")
        return False

    print("Запускаю Ollama…")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP

    subprocess.Popen(
        [str(OLLAMA_EXE), "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )

    for _ in range(40):
        if ollama_ok():
            print("Ollama запущена.")
            return True
        time.sleep(0.5)
    print("Ollama не ответила за 20 секунд.")
    return False


def stop_ollama() -> None:
    if not ollama_ok():
        print("Ollama уже не запущена.")
        return
    for image in ("ollama app.exe", "ollama.exe"):
        run(["taskkill", "/IM", image, "/F"])
    print("Ollama остановлена.")


def toggle_ollama() -> None:
    if ollama_ok():
        stop_ollama()
    else:
        start_ollama()


def app_ok() -> bool:
    # A socket probe fails instantly when nothing listens; the HTTP call alone
    # can hang for seconds on connection retries.
    if not port_open("127.0.0.1", 8000):
        return False
    return http_ok(f"{APP_URL}/health", timeout=0.8)


def app_source() -> str:
    """Where the running app lives: docker container, local process, or unknown."""
    try:
        result = run(["docker", "ps", "--filter", "name=zabbot-app", "--format", "{{.Names}}"])
        if result.returncode == 0 and "zabbot-app" in result.stdout:
            return "docker"
    except FileNotFoundError:
        pass
    if app_pid():
        return "локальный процесс"
    return "источник неизвестен"


def app_info() -> dict | None:
    """Provider and model the running app is actually using."""
    try:
        response = httpx.get(f"{APP_URL}/info", timeout=0.8)
        if response.status_code == 200:
            return response.json()
    except Exception:  # noqa: BLE001
        pass
    return None


def env_value(key: str) -> str:
    if not ENV_FILE.exists():
        return ""
    for line in ENV_FILE.read_text("utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def set_env(values: dict[str, str]) -> None:
    text = ENV_FILE.read_text("utf-8")
    for key, value in values.items():
        pattern = rf"^{key}=.*$"
        if re.search(pattern, text, re.M):
            text = re.sub(pattern, f"{key}={value}", text, flags=re.M)
        else:
            text = text.rstrip() + f"\n{key}={value}\n"
    ENV_FILE.write_text(text, "utf-8")


def app_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        pid = int(PID_FILE.read_text().strip())
    except ValueError:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def start_zabbix() -> None:
    if not ensure_docker():
        return
    print("\nПоднимаю Zabbix (первый раз может занять несколько минут)…")
    result = run(["docker", "compose", "-f", str(ZABBIX_COMPOSE), "up", "-d"])
    if result.returncode != 0:
        print("Не удалось:\n" + (result.stderr or result.stdout)[-800:])
        return
    print("Готово.")


def start_demo() -> None:
    if app_ok() and app_source() != "docker":
        print(
            "На порту 8000 уже работает локальное приложение.\n"
            "Остановите его (пункт 3) и повторите, иначе контейнер не сможет занять порт."
        )
        return

    if not ensure_docker():
        return
    print("\nПоднимаю демо: Zabbix + приложение в контейнерах…")
    result = run(
        ["docker", "compose", "-f", str(ROOT / "compose.demo.yaml"), "up", "-d", "--build"]
    )
    if result.returncode != 0:
        print("Не удалось:\n" + (result.stderr or result.stdout)[-800:])
        return
    print("Жду готовности приложения…")
    for _ in range(90):
        if app_ok():
            print(f"Готово: {APP_URL}")
            webbrowser.open(APP_URL)
            return
        time.sleep(1)
    print("Приложение не ответило за 90 секунд. Смотрите пункт 4 — логи.")


def start_app() -> None:
    if app_ok():
        print(f"\nПриложение уже работает: {APP_URL}")
        webbrowser.open(APP_URL)
        return

    LOGS.mkdir(exist_ok=True)
    log = APP_LOG.open("a", encoding="utf-8")
    log.write(f"\n=== start {time_stamp()} ===\n")
    log.flush()

    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP

    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "zabbot.api:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    PID_FILE.write_text(str(process.pid))
    print(f"\nЗапускаю приложение (pid {process.pid})…")

    for _ in range(30):
        if app_ok():
            print(f"Работает: {APP_URL}")
            webbrowser.open(APP_URL)
            return
        time.sleep(0.5)
    print("Не поднялось за 15 секунд. Смотрите пункт 4 — логи.")


def stop_app() -> bool:
    """Stop the locally started app process, if any."""
    pid = app_pid()
    stopped = False
    if pid:
        try:
            if os.name == "nt":
                run(["taskkill", "/PID", str(pid), "/F"])
            else:
                os.kill(pid, 15)
            stopped = True
        except Exception as exc:  # noqa: BLE001
            print(f"Не удалось остановить: {exc}")
    PID_FILE.unlink(missing_ok=True)
    return stopped


def stop_all() -> None:
    print("Приложение остановлено." if stop_app() else "Локальное приложение не запущено.")

    if docker_ok():
        print("Останавливаю контейнеры приложения и Zabbix…")
        run(["docker", "compose", "-f", str(ROOT / "compose.yaml"), "down"])
        run(["docker", "compose", "-f", str(ZABBIX_COMPOSE), "down"])
        print("Готово.")
    else:
        print("Docker не запущен — контейнеры и так остановлены.")

    if ollama_ok():
        stop_ollama()


def tail_app_log() -> None:
    if not APP_LOG.exists():
        print("\nЛогов пока нет.")
        return
    lines = APP_LOG.read_text("utf-8", errors="replace").splitlines()[-20:]
    print("\n" + "\n".join(lines))


def tail_zabbix_log() -> None:
    result = run(
        ["docker", "compose", "-f", str(ZABBIX_COMPOSE), "logs", "--tail", "20"]
    )
    print("\n" + (result.stdout or result.stderr or "пусто"))


def health() -> None:
    print("\nZabbix:      " + ("ok" if zabbix_ok() else "недоступен"))
    print("Приложение:  " + ("ok" if app_ok() else "не запущено"))


def switch_model() -> None:
    print("\nТекущая модель: " + (env_value("LLM_MODEL") or "не задана"))
    for key, (title, *_rest) in PRESETS.items():
        print(f"  {key}. {title}")
    choice = input("\nВыберите: ").strip()
    preset = PRESETS.get(choice)
    if not preset:
        return
    _title, provider, base_url, model = preset
    if provider == "ollama" and not start_ollama():
        print("Модель не изменена: Ollama недоступна.")
        return
    set_env({"LLM_PROVIDER": provider, "LLM_BASE_URL": base_url, "LLM_MODEL": model})
    print(f"Переключено на {model}.")

    if not app_ok():
        print("Приложение не запущено — новый выбор применится при старте (пункт 2).")
        return

    print("Перезапускаю приложение, чтобы оно прочитало .env…")
    if app_source() == "docker" and docker_ok():
        run(
            ["docker", "compose", "-f", str(ROOT / "compose.yaml"), "up", "-d", "--force-recreate", "app"]
        )
        print("Контейнер пересоздан.")
    else:
        stop_app()
        start_app()


def time_stamp() -> str:
    import datetime

    return datetime.datetime.now().isoformat(timespec="seconds")


def show_status() -> None:
    docker = docker_ok()
    zbx = zabbix_ok() if docker else False
    app = app_ok()
    source = f" ({app_source()})" if app else ""
    info = app_info() if app else None
    provider = (info or {}).get("provider") or env_value("LLM_PROVIDER")
    model = (info or {}).get("model") or env_value("LLM_MODEL")

    print("=" * 52)
    print(" zabbot")
    print("=" * 52)
    print(f" Docker:      {'работает' if docker else 'не запущен'}")
    print(f" Zabbix:      {ZABBIX_URL}  {'ok' if zbx else '—'}")
    print(f" Ollama:      {OLLAMA_URL}  {'ok' if ollama_ok() else 'не запущена'}")
    print(f" Приложение:  {APP_URL}  {'ok' if app else 'не запущено'}{source}")
    print(f" Модель:      {provider} / {model}")
    if info and info.get("model") != env_value("LLM_MODEL"):
        print("              ! приложение работает на другой модели — перезапустите (3, затем 2)")
    print("-" * 52)
    print("  1. Поднять Zabbix-стенд")
    print("  2. Запустить приложение (откроется браузер)")
    print("  3. Остановить всё")
    print("  4. Логи приложения (20 строк)")
    print("  5. Логи Zabbix")
    print("  6. Проверка здоровья")
    print("  7. Сменить модель")
    print("  8. Ollama: запустить / остановить")
    print("  9. Запустить всё в Docker (демо)")
    print("  0. Выход")
    print("-" * 52)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    LOGS.mkdir(exist_ok=True)

    actions = {
        "1": (start_zabbix, False),
        "2": (start_app, False),
        "3": (stop_all, False),
        "4": (tail_app_log, True),
        "5": (tail_zabbix_log, True),
        "6": (health, True),
        "7": (switch_model, False),
        "8": (toggle_ollama, False),
        "9": (start_demo, False),
    }

    while True:
        os.system("cls" if os.name == "nt" else "clear")
        show_status()
        choice = input(" Выберите пункт: ").strip()
        if choice == "0":
            return
        if not choice:
            continue
        entry = actions.get(choice)
        if not entry:
            continue
        action, pause = entry
        action()
        if pause:
            input("\nEnter — вернуться в меню…")
        else:
            time.sleep(1.2)


if __name__ == "__main__":
    main()
