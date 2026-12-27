import os

from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"), args=["--no-sandbox"])
    page = b.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(6000)
    page.goto("http://127.0.0.1:" + os.getenv("PORT", "8000"))
    page.locator("[data-q]").first.click()
    page.get_by_text("Continue").click()
    page.locator("#msg:enabled").wait_for()
    page.locator("#feed").get_by_text("Yes", exact=True).click()
    page.get_by_text("Order placed!", exact=False).wait_for()
    page.get_by_text("PLACED", exact=False).last.wait_for()
    page.get_by_text("Sign out").click()
    page.get_by_text("Sign in", exact=True).first.wait_for()
    page.set_viewport_size({"width": 375, "height": 780})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    print("Chromium: guest, preview, checkout, status, logout, mobile width passed")
