"""Run via stdin in a disposable offline NAS container without business mounts."""
from importlib.metadata import version
import os
from pathlib import Path
import resource
import subprocess
import time

from playwright.sync_api import sync_playwright


def check():
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    if (os.getuid(), os.getgid()) != (65532, 65532) or int(status["CapEff"], 16):
        raise RuntimeError("Unexpected identity or capabilities")
    if int(status["NoNewPrivs"]) != 1 or int(status["Seccomp"]) != 2:
        raise RuntimeError("Expected no-new-privileges and seccomp filtering")
    if not os.statvfs("/").f_flag & os.ST_RDONLY or os.listdir("/sys/class/net") != ["lo"]:
        raise RuntimeError("Expected read-only root and offline network")
    print("Playwright", version("playwright"))
    subprocess.run(["chromium", "--version"], check=True)
    started = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path="/usr/bin/chromium",
                                     chromium_sandbox=True, timeout=30000)
        try:
            page = browser.new_page(offline=True, service_workers="block")
            page.goto("chrome://sandbox")
            report = page.locator("body").inner_text()
            print(report)
            if "adequately sandboxed" not in report.lower() or "not adequately" in report.lower():
                raise RuntimeError("Chromium sandbox status unconfirmed")
            print("startup_seconds", round(time.monotonic() - started, 3))
        finally:
            browser.close()
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    print("child_peak_kib", usage.ru_maxrss, "child_cpu_seconds", usage.ru_utime + usage.ru_stime)


if __name__ == "__main__":
    check()
