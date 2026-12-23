"""Record the captioned demo video, using the real demo and console.

    pip install playwright imageio-ffmpeg && playwright install chromium
    python dev/demo_video.py ~/Videos/zevyx-demo.mp4

It starts its own demo stack (project ``asg-video``, port 18090) and removes it
afterwards. The commands really run and their output is what they printed; only
the pace of the lines is slowed down for reading. A voice-over script with the
time of each caption is written next to the video.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PORT = "18090"
ZOOM = 1.2  # as in STAGE below
ENV = {**os.environ, "COMPOSE_PROJECT_NAME": "asg-video", "ASG_DEMO_PORT": PORT}
COMPOSE = ["docker", "compose", "-f", "compose.demo.yaml"]
COMMAND = "docker compose -f compose.demo.yaml run --rm demo"
LOGO = (
    '<svg viewBox="0 0 32 32"><path fill="currentColor" d="M16 1h5v10h-5zM16 21h5v10h-5z'
    'M2 5h10v4H2zM2 23h10v4H2z"/><path fill="#2fd67b" d="M2 14h28v4H2z"/></svg>'
)
STAGE = """
() => {
  const host = document.createElement("div");
  document.documentElement.append(host);
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `<style>
    * { box-sizing: border-box; margin: 0; }
    :host { pointer-events: none; color: #f1f4f0; font-family: Archivo, sans-serif; }
    #caption { position: fixed; z-index: 30; left: 0; right: 0; bottom: 34px;
      display: flex; justify-content: center; }
    #caption span { padding: 13px 26px; font-size: 25px; font-weight: 500; line-height: 1.3;
      background: rgb(20 24 21 / .84); backdrop-filter: blur(14px);
      border: 1px solid rgb(241 244 240 / .16); box-shadow: 0 10px 34px rgb(0 0 0 / .5);
      opacity: 0; transform: translateY(6px); transition: opacity .3s, transform .3s; }
    #caption span.on { opacity: 1; transform: none; }
    #cursor { position: fixed; z-index: 35; left: 0; top: 0; width: 26px; height: 26px;
      opacity: 0; transition: opacity .3s; filter: drop-shadow(0 2px 4px rgb(0 0 0 / .7)); }
    #ring { position: fixed; z-index: 34; width: 44px; height: 44px; margin: -22px;
      border: 2px solid #f1f4f0; border-radius: 50%; opacity: 0; }
    #card { position: fixed; z-index: 40; inset: 0; background: #090b09; display: flex;
      flex-direction: column; justify-content: center; padding: 0 130px;
      transition: opacity .5s; }
    #card .logo { display: flex; align-items: center; gap: 18px; font-size: 38px;
      font-weight: 750; font-stretch: 118%; margin-bottom: 46px; }
    #card svg { width: 58px; height: 58px; }
    #card h1 { font-size: 76px; line-height: 1.08; font-stretch: 112%; letter-spacing: -.025em;
      max-width: 1300px; }
    #card p { font-size: 32px; line-height: 1.45; color: #a3ada4; margin-top: 30px;
      max-width: 1200px; }
    #card p b { color: #f1f4f0; }
    #term { position: fixed; z-index: 20; right: 0; top: 0; bottom: 0; width: 590px;
      background: #0d100d; border-left: 1px solid #667068; padding: 26px 28px;
      font: 16px/1.6 "JetBrains Mono", monospace; font-variant-ligatures: none;
      overflow: hidden; transition: transform .7s cubic-bezier(.4, 0, .2, 1), opacity .5s; }
    #term.away { transform: translateX(100%); }
    #term.full.away { transform: none; opacity: 0; }
    #term.full { left: 0; width: auto; border: 0; padding: 60px 110px; font-size: 24px; }
    #term .bar { color: #a3ada4; margin-bottom: 18px; }
    #term div { white-space: pre-wrap; overflow-wrap: anywhere; }
    #term b { color: #fff; } .ok { color: #2fd67b; } .no { color: #ff6a5e; }
    .hidden { opacity: 0; pointer-events: none; } [hidden] { display: none !important; }
  </style>
  <div id="term" class="away"></div><div id="caption"><span></span></div>
  <div id="ring"></div><svg id="cursor" viewBox="0 0 26 26"><path d="M3 2v19l5-4.6 3.2 7.4 3.6-1.6
    -3.2-7.2H19z" fill="#fff" stroke="#0a0c0a" stroke-width="1.6" stroke-linejoin="round"/></svg>
  <div id="card"></div>`;
  window.stage = {
    q: (id) => root.querySelector(id),
    line(html) { const d = document.createElement("div"); d.innerHTML = html || "&nbsp;";
      root.querySelector("#term").append(d); },
    card(html) { const c = root.querySelector("#card");
      if (html) c.innerHTML = `<div class="logo">LOGO ZEVYX</div>` + html;
      c.classList.toggle("hidden", !html); },
    term(mode) { const t = root.querySelector("#term");
      const shell = document.querySelector(".shell");
      shell.style.marginRight = mode === "side" ? "590px" : "";
      if (!mode) { t.classList.add("away"); return; }
      t.style.transition = "none"; t.className = mode + " away";
      t.innerHTML = '<div class="bar">Terminal</div>'; t.offsetWidth;
      t.style.transition = ""; t.classList.remove("away"); },
    at: { x: 900, y: 520 },
    cursor(on) { root.querySelector("#cursor").style.opacity = on ? 1 : 0; },
    /* Move like a hand: slow at both ends, on a slight curve. */
    move([x, y, ms]) { const c = root.querySelector("#cursor"), from = { ...stage.at };
      const bend = Math.min(60, Math.hypot(x - from.x, y - from.y) * 0.12);
      return new Promise((done) => { const begin = performance.now();
        const step = (now) => { const t = Math.min(1, (now - begin) / ms);
          const e = t < .5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2;
          stage.at = { x: from.x + (x - from.x) * e,
            y: from.y + (y - from.y) * e - Math.sin(Math.PI * e) * bend };
          c.style.transform = `translate(${stage.at.x - 3}px, ${stage.at.y - 2}px)`;
          t < 1 ? requestAnimationFrame(step) : done(); };
        requestAnimationFrame(step); }); },
    press() { const ring = root.querySelector("#ring");
      ring.style.left = stage.at.x + "px"; ring.style.top = stage.at.y + "px";
      ring.animate([{ transform: "scale(.3)", opacity: .9 }, { transform: "scale(1)", opacity: 0 }],
        { duration: 450, easing: "ease-out" }); },
    fade(on) { return document.querySelector(".content").animate(
      [{ opacity: on ? 0 : 1 }, { opacity: on ? 1 : 0 }],
      { duration: on ? 320 : 140, fill: "forwards", easing: "ease-out" }).finished.then(() => 0); },
    prompt(text) { let p = root.querySelector("#typing");
      if (!p) { p = document.createElement("div"); p.id = "typing";
        root.querySelector("#term").append(p); }
      p.textContent = "$ " + text; },
  };
  const style = document.createElement("style");
  style.textContent = `html { zoom: 1.2; scrollbar-width: none; }
    .shell { min-height: calc(100vh / 1.2); transition: margin-right .7s cubic-bezier(.4,0,.2,1); } .content { padding-bottom: 130px; }
    .sidebar { height: calc(100vh / 1.2); }
    tr > td { transition: background .3s; }
    .marked > td { background: #32130f !important; }`;
  document.head.append(style);
}
""".replace("LOGO", LOGO)


def compose(*args: str) -> None:
    subprocess.run([*COMPOSE, *args], cwd=ROOT, env=ENV, check=True, capture_output=True)


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


class Film:
    def __init__(self, page: Page, folder: Path) -> None:
        self.page, self.folder = page, folder
        self.frames: list[tuple[float, Path]] = []
        self.script: list[tuple[float, str]] = []
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)

    def _frame(self, event: dict) -> None:
        path = self.folder / f"{len(self.frames):06}.jpg"
        path.write_bytes(base64.b64decode(event["data"]))
        self.frames.append((event["metadata"]["timestamp"], path))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

    def start(self) -> None:
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 95})

    def wait(self, seconds: float) -> None:
        self.page.wait_for_timeout(seconds * 1000)

    def js(self, code: str, value: object = None) -> None:
        self.page.evaluate(code, value)

    def say(self, text: str) -> None:
        self.script.append((time.time(), text))

    def caption(self, text: str) -> None:
        self.js("() => stage.q('#caption span').classList.remove('on')")
        self.wait(0.3)
        self.js(
            "(t) => { const s = stage.q('#caption span'); s.textContent = t; "
            "s.classList.add('on') }",
            text,
        )
        self.say(text)

    def point(self, target: Locator, seconds: float = 0.9, at: float = 0.5) -> None:
        """Move the drawn cursor, then the real one, so that hover styles show too."""
        box = target.bounding_box()
        assert box is not None
        x, y = box["x"] + box["width"] * at, box["y"] + box["height"] / 2
        self.js("(to) => stage.move(to)", [x / ZOOM, y / ZOOM, seconds * 1000])
        self.page.mouse.move(x, y)
        self.wait(0.15)

    def open(self, link: Locator, ready: Locator) -> None:
        """Click a link as a person would, and let the next page fade in."""
        self.point(link)
        self.js("() => { stage.press(); return stage.fade(false) }")
        self.page.mouse.down()
        self.page.mouse.up()
        ready.wait_for()
        self.js("() => { window.scrollTo(0, 0); return stage.fade(true) }")

    def run(self, scene: str, on_line: Callable[[str], float]) -> None:
        """Type the command, really run it, and show its lines at reading pace."""
        command = f"{COMMAND} {scene}".strip()
        with tempfile.TemporaryFile("w+") as output:
            # Start it while typing, so that the viewer does not wait for containers.
            process = subprocess.Popen(
                [*COMPOSE, "run", "--rm", "demo", *scene.split()],
                cwd=ROOT,
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
            )
            for end in [*range(0, len(command), 2), len(command)]:
                self.js("(t) => stage.prompt(t)", command[:end])
                self.wait(0.035)
            while process.poll() is None:
                self.wait(0.1)
            output.seek(0)
            lines = output.read().splitlines()
        if process.returncode:
            raise SystemExit("The demo failed:\n" + "\n".join(lines))
        for line in lines:
            if "Your turn" in line:  # the rest is the login and further ideas
                break
            heading = line.startswith("\x1b[1m")
            text = escape(re.sub(r"\x1b\[\d*m", "", line))
            pause = on_line(text)
            text = text.replace("✔", '<span class="ok">✔</span>', 1)
            text = re.sub(r"\b(blocked|quarantined)\b", r'<span class="no">\1</span>', text)
            self.js("(h) => stage.line(h)", f"<b>{text}</b>" if heading else text)
            self.wait(pause)

    def save(self, target: Path, size: tuple[int, int] = (1920, 1080)) -> None:
        self.cdp.send("Page.stopScreencast")
        end = time.time()
        first = self.frames[0][0]
        listing = ["ffconcat version 1.0"]
        for (at, path), following in zip(
            self.frames, [f[0] for f in self.frames[1:]] + [end], strict=True
        ):
            listing += [f"file '{path}'", f"duration {max(following - at, 0.001):.4f}"]
        listing.append(f"file '{self.frames[-1][1]}'")
        index = self.folder / "frames.txt"
        index.write_text("\n".join(listing))
        subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error"]
            + ["-f", "concat", "-safe", "0", "-i", str(index), "-t", f"{end - first:.2f}"]
            + [
                "-vf",
                f"fps=30,scale={size[0]}:{size[1]}:out_range=tv,format=yuv420p",
                "-c:v",
                "libx264",
            ]
            + ["-crf", "18", "-preset", "slow", "-movflags", "+faststart", str(target)],
            check=True,
        )
        notes = [
            f"{number:02}  at {int(at - first) // 60}:{int(at - first) % 60:02}  {text}"
            for number, (at, text) in enumerate(self.script, 1)
        ]
        target.with_name(target.stem + "-voiceover.txt").write_text("\n\n".join(notes) + "\n")
        print(f"{target}: {end - first:.0f} seconds, {target.stat().st_size / 1e6:.1f} MB")


def play(film: Film) -> None:
    page = film.page

    def menu(name: str) -> Locator:
        return page.get_by_role("link", name=name, exact=True)

    card = "(h) => stage.card(h)"

    film.js(card, "<h1>Control what your AI agents can touch.</h1>")
    film.start()
    film.say("This is ZEVYX. It controls what your AI agents can touch.")
    film.wait(4)
    film.js(
        card,
        "<h1>An agent with an API key can use everything that key opens.</h1>"
        "<p>ZEVYX sits between your agents and their tools, and checks <b>every call</b>.</p>",
    )
    film.say(
        "An agent with an API key can use everything that key opens. "
        "ZEVYX sits in between, and checks every call."
    )
    film.wait(7)

    film.js("() => stage.term('full')")
    film.caption("This billing agent may read invoice inv-1, and nothing else.")
    film.js(card, None)
    film.wait(1.5)

    def first(text: str) -> float:
        if "asks for two" in text:
            film.caption("It asks for two invoices.")
        if "inv-2 blocked" in text:
            film.caption("The second is blocked before it reaches the tool.")
        return 2.4 if "inv-" in text else 0.7

    film.run("", first)
    film.wait(3)

    page.mouse.move(900 * ZOOM, 548 * ZOOM)  # between two cards
    film.js("() => { stage.move([900, 548, 1]); stage.term(null) }")
    film.caption("Every attempt is recorded, with a reason anyone can read.")
    film.js("() => stage.cursor(true)")
    film.wait(0.6)
    row = page.get_by_role("row").filter(has_text="RESOURCE_SCOPE_MISMATCH").first
    film.open(menu("Audit"), page.get_by_role("heading", name="Audit trail"))
    row.wait_for()
    film.wait(0.4)
    film.point(row.get_by_text("Blocked:"), 1.1)
    row.evaluate("(r) => r.classList.add('marked')")
    film.wait(4)

    film.open(menu("Overview"), page.locator(".chart svg"))
    film.wait(0.4)
    film.js("() => stage.term('side')")
    film.caption("Now the tool's owner quietly changes what the tool does.")
    film.wait(0.6)

    alert = page.get_by_role("heading", name="Quarantined tool versions")
    scroll = "() => window.scrollTo({ top: 270, behavior: 'smooth' })"

    def second(text: str) -> float:
        if alert.is_visible():
            film.js(scroll)  # keep the alert and the chart clear of the caption
        if "Change detected" in text:
            film.caption("ZEVYX sees the change and blocks the tool.")
        return 2.2 if "Now:" in text or "Change detected" in text else 0.9

    film.run("rug-pull", second)
    alert.wait_for(timeout=20_000)
    film.js(scroll)
    film.caption("The console updates by itself, so your team sees it.")
    film.wait(5)

    film.js("() => { stage.term(null); window.scrollTo({ top: 0, behavior: 'smooth' }) }")
    film.caption("It stays blocked until a person reviews exactly what changed.")
    film.wait(0.4)
    changed = page.get_by_role("row").filter(has_text="invoice_read").get_by_role("link").first
    film.open(menu("Proposals"), changed)
    film.wait(0.5)
    difference = page.get_by_role("row").filter(has_text="/description")
    film.open(changed, difference)
    film.wait(0.3)
    film.point(difference, 1.1, at=0.75)
    film.wait(4.5)

    film.js("() => stage.cursor(false)")
    film.js(
        card,
        "<h1>Run it on your own servers.</h1>"
        "<p>Your data stays with you. Try the demo with Docker and one command.<br>"
        "<b>aryan-sujay-tech.github.io/zevyx</b><br>github.com/ARYAN-SUJAY-Tech/zevyx</p>",
    )
    film.say("It runs on your own servers, and your data stays with you. Try the demo today.")
    film.wait(7)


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
                viewport={"width": 1920, "height": 1080}, color_scheme="dark", bypass_csp=True
            )
            page.set_default_timeout(10_000)
            page.goto(f"http://localhost:{PORT}/admin/")
            page.get_by_label("Email").fill("demo@example.com")
            page.get_by_label("Password").fill("demo-gateway")
            page.get_by_role("button", name="Sign in").click()
            page.locator(".chart svg").wait_for()
            page.evaluate(STAGE)
            film = Film(page, Path(folder))
            play(film)
            film.save(target)
            browser.close()
    finally:
        compose("down", "-v")


if __name__ == "__main__":
    main()
