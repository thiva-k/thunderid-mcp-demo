"""Larger-area 2x stills of the console peeks (a taller viewport, same width), for crops without upscaling.
Run on a prepared, live stage (before Maya's agent changes state):  verify/.venv/bin/python verify/peek_tall.py"""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "recording" / "run" / "peeks"
DP, CP, ADMIN = "https://localhost:8190", "https://localhost:8195", ("admin", "admin")
TALL = {"width": 1440, "height": 1800}


def session(p, base):
    b = p.chromium.launch()
    page = b.new_page(ignore_https_errors=True, viewport=TALL, device_scale_factor=2, color_scheme="dark")
    page.set_default_timeout(20000)
    page.goto(f"{base}/console")
    page.locator("input[name=username]").wait_for(timeout=30000)
    page.locator("input[name=username]").fill(ADMIN[0])
    page.locator("input#password").fill(ADMIN[1])
    page.locator("input#password").press("Enter")
    page.wait_for_url(re.compile(r"/console/[a-z]+"), timeout=30000)
    return b, page


def shot(page, name):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    page.screenshot(path=str(OUT / f"{name}-full.png"))
    print("saved", name)


with sync_playwright() as p:
    b, page = session(p, DP)
    page.goto(f"{DP}/console/agents")
    page.get_by_role("tab", name=re.compile("Personal agents")).click()
    shot(page, "dp-personal-agents-list")
    page.get_by_text("Maya's Claude", exact=True).first.click()
    shot(page, "dp-personal-agents-detail")
    b.close()

    b, page = session(p, CP)
    page.goto(f"{CP}/console/project/default/resource-servers")
    page.get_by_text("Harbor Bank MCP", exact=True).first.click()
    shot(page, "cp-resource-server-tools")
    page.goto(f"{CP}/console/project/default/authorization-detail-types")
    page.get_by_text("Transfer", exact=True).first.click()
    shot(page, "cp-intent-transfer")
    page.get_by_role("tab", name="Schema").click()
    shot(page, "cp-intent-schema")
    page.get_by_text("Amount (USD)", exact=True).first.click()
    shot(page, "cp-intent-amount")
    sec = page.get_by_role("button", name=re.compile("Who sets and changes it")).first
    sec.scroll_into_view_if_needed()
    sec.click()
    page.wait_for_timeout(900)
    shot(page, "cp-intent-policy")
    b.close()
