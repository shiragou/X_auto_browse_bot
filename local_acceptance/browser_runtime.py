"""Shared DrissionPage Chromium launcher with isolated persistent profiles."""
import os
import shutil
import socket
import time
from pathlib import Path

import psutil
from DrissionPage import Chromium, ChromiumOptions


def free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def chromium_executable() -> str | None:
    configured = os.environ.get('CHROMIUM_PATH')
    if configured and Path(configured).is_file():
        return configured
    discovered = shutil.which('chromium') or shutil.which('chromium-browser')
    if discovered:
        return discovered
    candidates = [
        Path(os.environ.get('LOCALAPPDATA', '')) / 'Chromium/Application/chrome.exe',
        Path(os.environ.get('PROGRAMFILES', '')) / 'Chromium/Application/chrome.exe',
        Path(os.environ.get('PROGRAMFILES(X86)', '')) / 'Chromium/Application/chrome.exe',
    ]
    return str(next((path for path in candidates if path.is_file()), '')) or None


def launch_browser(profile: Path, channel: str = 'chrome',
                   proxy: str | None = None, headless: bool = False) -> Chromium:
    if channel not in ('chrome', 'chromium'):
        raise RuntimeError('BROWSER_CHANNEL_INVALID')
    profile.mkdir(parents=True, exist_ok=True)
    options = ChromiumOptions(read_file=False)
    options.set_user_data_path(str(profile.resolve()))
    options.set_local_port(free_local_port())
    options.set_timeouts(base=20, page_load=45, script=20)
    options.set_load_mode('normal')
    options.headless(headless)
    if headless:
        options.set_argument('--window-size', '1280,900')
    if proxy:
        options.set_proxy(proxy)
    if channel == 'chromium':
        executable = chromium_executable()
        if not executable:
            raise RuntimeError('CHROMIUM_EXECUTABLE_NOT_FOUND')
        options.set_browser_path(executable)
    return Chromium(options)


def close_browser(browser: Chromium) -> None:
    processes = []
    try:
        process = psutil.Process(browser.process_id)
        processes = process.children(recursive=True) + [process]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    browser.quit(timeout=10)
    _, alive = psutil.wait_procs(processes, timeout=5)
    for process in alive:
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(alive, timeout=3)
    for process in alive:
        try:
            process.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    psutil.wait_procs(alive, timeout=3)
    time.sleep(.1)
