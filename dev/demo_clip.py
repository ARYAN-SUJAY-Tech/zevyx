"""Record the 30-second square clip for social media, from the real demo.

    python dev/demo_clip.py ~/Videos/zevyx-clip.mp4

Uses the same stage and stack as ``demo_video.py``: one allowed and one
blocked request, then the audit entry, framed for phones.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from demo_video import COMMAND, COMPOSE, ENV, PORT, ROOT, STAGE, Film, compose, escape
from playwright.sync_api import Page, sync_playwright

SIZE = 1080
SQUARE = """(css) => { const s = document.createElement("style"); s.textContent = css;
  stage.q("#card").getRootNode().append(s);
  const page = document.createElement("style");
  page.textContent = "html { zoom: 1 } .sidebar { height: 100vh }"
    + " .shell { transition: none; } .content { padding-bottom: 40px; }";
  document.head.append(page); }"""
SQUARE_CSS = """
  #card { padding: 0 80px; } #card .logo { font-size: 34px; margin-bottom: 40px; }
  #card h1 { font-size: 74px; } #card p { font-size: 36px; }
  #caption { bottom: 48px; padding: 0 60px; }
  #caption span { font-size: 36px; padding: 16px 28px; text-align: center; }
  #term.full { padding: 60px 64px; font-size: 29px; line-height: 1.5; }
"""
ZOOM_IN = """(row) => {
  // Scale so that the outcome label and the whole reason fit, with a margin.
  const left = row.cells[2].getBoundingClientRect().left;
  const text = document.createRange(); text.selectNodeContents(row.cells[3]);
  const right = text.getBoundingClientRect().right;
  const scale = Math.min(1.8, 1020 / (right - left));
  const x = (scale * right - 1050) / (scale - 1);
  const box = row.getBoundingClientRect();
  const shell = document.querySelector(".shell");
  shell.style.transformOrigin = `${x}px ${box.top + box.height / 2}px`;
  return shell.animate([{ transform: "scale(1)" }, { transform: `scale(${scale})` }],
    { duration: 1600, fill: "forwards", easing: "cubic-bezier(.4, 0, .2, 1)" }).finished
    .then(() => 0); }"""


def play(film: Film, page: Page) -> None:
    card = "(h) => stage.card(h)"
    film.js(card, "<h1>What happens when your AI agent asks for data it should not see?</h1>")
    film.start()
    film.say("What happens when your AI agent asks for data it should not see?")
    # The demo runs while the first cards are on screen; its output is shown after.
    with tempfile.TemporaryFile("w+") as output:
        process = subprocess.Popen(
            [*COMPOSE, "run", "--rm", "demo"],
            cwd=ROOT,
            env=ENV,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
        )
        film.wait(3.5)
        film.js(card, "<h1>ZEVYX checks every tool call.</h1><p>Before it reaches the tool.</p>")
        film.say("ZEVYX checks every tool call, before it reaches the tool.")
        film.wait(2.5)
        while process.poll() is None:
            film.wait(0.1)
        output.seek(0)
        lines = output.read().splitlines()
    if process.returncode:
        raise SystemExit("The demo failed:\n" + "\n".join(lines))

    film.js("() => stage.term('full')")
    film.js("(t) => stage.prompt(t)", COMMAND)
    film.js(card, None)
    film.caption("This agent may read invoice inv-1 only.")
    film.wait(1)
    for line in lines:
        if "Your turn" in line:
            break
        text = escape(re.sub(r"\x1b\[\d*m", "", line))
        if "inv-2 blocked" in text:
            film.caption("inv-2 is blocked before it reaches the tool.")
        text = text.replace("✔", '<span class="ok">✔</span>', 1)
        text = re.sub(r"\b(blocked)\b", r'<span class="no">\1</span>', text)
        film.js("(h) => stage.line(h)", f"<b>{text}</b>" if line.startswith("\x1b[1m") else text)
        film.wait(1.7 if "inv-" in text else 0.3)
    film.wait(1.5)

    # Underneath the terminal, open the audit trail; then reveal it.
    page.get_by_role("link", name="Audit", exact=True).click()
    row = page.get_by_role("row").filter(has_text="RESOURCE_SCOPE_MISMATCH").first
    reason = row.get_by_text("Blocked:")
    reason.wait_for()
    row.evaluate("(r) => window.scrollTo(0, r.getBoundingClientRect().top - 420)")
    film.js("() => stage.term(null)")
    film.caption("Every attempt is recorded, with the reason.")
    film.wait(0.8)
    row.evaluate("(r) => r.classList.add('marked')")
    row.evaluate(ZOOM_IN)
    film.wait(3.2)

    film.js(
        card,
        "<h1>Control what your AI agents can touch.</h1>"
        "<p>Self-hosted. Free 30-day trial.<br><b>aryan-sujay-tech.github.io/zevyx</b></p>",
    )
    film.say("Control what your AI agents can touch. Self-hosted, with a free 30-day trial.")
    film.wait(4.5)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    target = Path(sys.argv[1]).expanduser().resolve()
    compose("down", "-v")
    try:
        compose("run", "--rm", "demo")
        with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                viewport={"width": SIZE, "height": SIZE}, color_scheme="dark", bypass_csp=True
            )
            page.set_default_timeout(10_000)
            page.goto(f"http://localhost:{PORT}/admin/")
            page.get_by_label("Email").fill("demo@example.com")
            page.get_by_label("Password").fill("demo-gateway")
            page.get_by_role("button", name="Sign in").click()
            page.locator(".chart svg").wait_for()
            page.evaluate(STAGE)
            page.evaluate(SQUARE, SQUARE_CSS)
            film = Film(page, Path(folder))
            play(film, page)
            film.save(target, size=(SIZE, SIZE))
            browser.close()
    finally:
        compose("down", "-v")


if __name__ == "__main__":
    main()
