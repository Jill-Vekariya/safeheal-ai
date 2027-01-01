"""Exercise the recorded replay in CI using the runner's installed Chrome."""
from pathlib import Path
import shutil

from playwright.sync_api import sync_playwright


def main():
    path = Path(__file__).resolve().parents[1] / "docs" / "demo" / "kfp.html"
    chrome = shutil.which("google-chrome")
    if not chrome:
        raise SystemExit("Google Chrome required")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        for width in (375, 1160):
            page = browser.new_page(viewport={"width": width, "height": 880})
            page.goto(path.as_uri())
            assert page.locator("output").last.inner_text() == "ImagePullBackOff"
            for index, seconds in enumerate((0, 8, 33, 41, 57)):
                page.locator("button").nth(index).click()
                assert page.locator("[aria-pressed=true]").count() == 1
                assert page.locator("#elapsed").inner_text() == f"+{seconds} s"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if seconds == 41:
                    assert page.locator("output").last.inner_text() == "ErrImagePull"
            page.close()
            print(f"Five recorded samples verified at {width}px")
        browser.close()


if __name__ == "__main__":
    main()
