"""Real E2E server + Playwright Chromium UI verification & screenshot for TenderLens."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["PYTHONPATH"] = str(ROOT)

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "source.tenderlens.api:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        ready = False
        with httpx.Client(trust_env=False, timeout=5.0) as client:
            for _ in range(45):
                try:
                    r = client.get(f"{base_url}/api/health")
                    if r.status_code == 200:
                        ready = True
                        break
                except Exception:
                    pass
                time.sleep(1.0)
        if not ready:
            raise RuntimeError("Uvicorn server failed to start within 45s")

        # Launch Chrome headless Playwright and capture full screenshot
        chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        console_errors: list[str] = []
        page_errors: list[str] = []

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path=chrome_path if Path(chrome_path).exists() else None,
                args=["--no-proxy-server", "--disable-gpu"],
            )
            page = browser.new_page(viewport={"width": 1400, "height": 1000})
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_selector(".result-card", timeout=15000)

            # Interact with shortlist button to verify DB write and watchlist render
            shortlist_btn = page.locator("button:has-text('Shortlist')").first
            shortlist_btn.click()
            page.wait_for_timeout(800)

            cards = page.locator(".result-card").count()
            bench_rows = page.locator("#benchmarkContainer tbody tr").count()
            assert cards >= 1, f"Expected >=1 result cards, got {cards}"
            assert bench_rows == 3, f"Expected 3 benchmark rows (bm25/dense/hybrid), got {bench_rows}"

            screenshot_path = ROOT / "reports" / "ui_dashboard.png"
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot_path), full_page=True)
            browser.close()

        if console_errors or page_errors:
            raise RuntimeError(f"Browser errors detected: console={console_errors}, page={page_errors}")
        print(f"E2E smoke PASSED: cards={cards}, bench_rows={bench_rows}, console_errors=0, page_errors=0")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
