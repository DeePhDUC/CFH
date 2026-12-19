"""Record the demo video automatically: a narrated, captioned screen recording of the real app.

    make demo                     # or, by hand:
    rm -f /tmp/demo.db*; cp data/waterpulse.db /tmp/demo.db
    WATERPULSE_DB=/tmp/demo.db WATERPULSE_UPLOADS=/tmp/demo-uploads .venv/bin/uvicorn server.main:app --port 8767 &
    .venv/bin/python docs/record_demo.py http://localhost:8767 docs/demo [--piper PIPER_BIN --voice VOICE.onnx]

Needs requirements-dev.txt + `playwright install chromium`, and ffmpeg for the mp4.
With --piper/--voice (Piper, open-source offline text-to-speech: https://github.com/rhasspy/piper)
each scene is narrated and timed to its voice-over. Without them the video is captions-only.
Output: <out>/waterpulse-demo.mp4 (1280x720, under 3 minutes).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

PHOTO = Path(__file__).with_name("demo-photo.jpg")

# key: (caption shown on screen, words spoken). {served} is filled from the data.
SCRIPT = {
    "title": ("", "WaterPulse. Find it. Fix it. Prove it."),
    "problem": ("Governments have mapped <b>440,266</b> rural water points in 19 countries. But <b>93%</b> haven't been checked in 5+ years.",
                "Governments have mapped over four hundred and forty thousand rural water points across nineteen countries, "
                "and the data is public. But ninety-three percent of these records haven't been checked in five years. "
                "Nobody knows which pumps work today."),
    "predict": ("Machine learning on 411,000 real inspections predicts which pumps are broken <b>now</b>.",
                "WaterPulse uses machine learning, trained on four hundred and eleven thousand real inspections, "
                "to predict which pumps are broken right now."),
    "rank": ("Where to act first: in Arua district, ~99,000 people rely on likely-broken water points.",
             "It ranks where to act first. In Arua district, about ninety-nine thousand people rely on water points "
             "that are likely broken."),
    "maint": ("Working pumps likely to fail next: service them before they break.",
              "It also flags working pumps that are likely to fail next, so they can be serviced before they break."),
    "model": ("Tested on districts it never saw: <b>80%</b> of flagged pumps really were broken. <b>72% fewer wasted field visits.</b>",
              "We tested it on whole districts it had never seen. Eighty percent of the pumps it flags really were broken. "
              "That means seventy-two percent fewer wasted field visits."),
    "route": ("One mechanic, one motorbike, one day: the repairs that bring water back to the most people.",
              "A mechanic has one motorbike and one day. WaterPulse solves the routing problem, "
              "and picks the repairs that bring water back to the most people."),
    "inspect": ("Smart inspection: visit the pumps where one check tells us the most.",
                "And where the model is unsure, it plans smart inspections, visiting the pumps where one check tells us the most."),
    "report": ("Report by web (works offline), SMS, a free USSD menu on any phone, or KoboToolbox forms.",
               "Anyone can update the data: on the web, even offline, by plain SMS, with a free USSD menu on any phone, "
               "or with KoboToolbox forms. Every broken report opens a repair job."),
    "join": ("Local mechanics can <b>earn</b>, volunteers give time, sponsors fund specific pumps.",
             "Local mechanics can earn. Volunteers give their time. And sponsors fund a specific pump."),
    "pledge": ("A sponsor pledges $120 to this exact pump. The money is <b>not</b> released yet.",
               "A sponsor pledges one hundred and twenty dollars to this pump. But the money is not released yet."),
    "evidence": ("The mechanic fixes it and adds photo evidence (camera metadata stripped for privacy).",
                 "The mechanic fixes it and uploads photo evidence. Camera metadata is stripped for privacy."),
    "complete": ("Two community members <b>outside the team</b> must confirm water flows.",
                 "Saying done is not enough. Two community members outside the team must confirm the water flows."),
    "verified": ("Verified: the map updates, payment is released, everything goes on a public ledger.",
                 "Verified. The map updates, the payment is released, and everything is written to a public ledger."),
    "earned": ("Amina earned $120 for a verified repair. {served} people have water again.",
               "Amina earned one hundred and twenty dollars, and {served} people have water again."),
    "open": ("100% open source, no API keys. Open API, webhooks, SMS, USSD, KoboToolbox, exports back to WPdx.",
             "WaterPulse is one hundred percent open source, with no API keys. It has an open API, webhooks, "
             "and exports back to the global water dataset, so the data gets better every time it's used."),
    "end": ("", "WaterPulse. Find it. Fix it. Prove it."),
}

OVERLAY = """
window.__cap = (text, title) => {
  let el = document.getElementById('__cap');
  if (!el) {
    el = document.createElement('div'); el.id = '__cap';
    el.style.cssText = 'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:99999;max-width:1100px;' +
      'background:rgba(10,25,45,.92);color:#fff;font:600 22px/1.35 system-ui,sans-serif;padding:14px 22px;border-radius:12px;' +
      'box-shadow:0 6px 24px rgba(0,0,0,.35);text-align:center;transition:opacity .3s;pointer-events:none';
    document.body.appendChild(el);
  }
  el.style.opacity = text ? 1 : 0; el.innerHTML = text || '';
  let t = document.getElementById('__title');
  if (title) {
    if (!t) { t = document.createElement('div'); t.id = '__title'; document.body.appendChild(t); }
    t.style.cssText = 'position:fixed;inset:0;z-index:99998;display:flex;flex-direction:column;align-items:center;justify-content:center;' +
      'background:linear-gradient(135deg,#0b5cad,#063a70);color:#fff;font-family:system-ui,sans-serif;text-align:center;padding:40px';
    t.innerHTML = title;
  } else if (t) t.remove();
};
// Sync marker: a 12px square whose colour encodes the scene number. The recorder finds it
// in the video to place each voice clip exactly, then blurs it away (ffmpeg delogo).
window.__mark = (rgb) => {
  let m = document.getElementById('__mark');
  if (!m) { m = document.createElement('div'); m.id = '__mark';
    m.style.cssText = 'position:fixed;left:2px;top:2px;width:12px;height:12px;z-index:100000;pointer-events:none';
    document.documentElement.appendChild(m); }
  m.style.background = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
};
window.__flash = (sel) => {
  const el = document.querySelector(sel); if (!el) return;
  el.scrollIntoView({block: 'center', behavior: 'instant'});
  const o = el.style.outline, s = el.style.boxShadow;
  el.style.outline = '4px solid #ffb300'; el.style.boxShadow = '0 0 0 8px rgba(255,179,0,.35)';
  setTimeout(() => { el.style.outline = o; el.style.boxShadow = s; }, 700);
};
"""

TITLE = ("<div style='font-size:64px;font-weight:800'>WaterPulse</div>"
         "<div style='font-size:30px;margin-top:12px'>Find it. Fix it. Prove it.</div>"
         "<div style='font-size:20px;margin-top:28px;opacity:.85'>{sub}</div>")


def marker_rgb(i: int) -> tuple[int, int, int]:
    """Distinct, compression-robust colour per scene (far from white UI and the blue title card)."""
    return (30 + (i * 37) % 200, 230 - (i * 53) % 180, 20 + (i % 3) * 90)


def find_markers(video: Path, n: int, fps: int = 50) -> list[float | None]:
    """First time (s) each scene's marker colour appears in the recording."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(video), "-vf", f"fps={fps},crop=6:6:5:5,scale=1:1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    found: list[float | None] = [None] * n
    for f in range(len(raw) // 3):
        px = raw[3 * f:3 * f + 3]
        for i in range(n):
            if found[i] is None and sum(abs(a - b) for a, b in zip(px, marker_rgb(i))) < 36:
                found[i] = f / fps
                break
    return found


def duration(wav: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def synthesize(script: dict, piper: str | None, voice: str | None, folder: Path) -> dict:
    """Return {key: (wav or None, seconds)}; estimate reading time when there's no TTS."""
    folder.mkdir(parents=True, exist_ok=True)
    clips = {}
    for key, (_, speech) in script.items():
        if piper and voice:
            wav = folder / f"{key}.wav"
            subprocess.run([piper, "-m", voice, "-f", str(wav), "--length-scale", "1.02"], input=speech,
                           text=True, check=True, capture_output=True)
            clips[key] = (wav, duration(wav))
        else:
            clips[key] = (None, max(3.0, len(speech.split()) / 2.6))
    return clips


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="http://localhost:8767")
    ap.add_argument("out", nargs="?", default="docs/demo")
    ap.add_argument("--piper", help="path to the piper executable")
    ap.add_argument("--voice", help="path to a Piper .onnx voice")
    args = ap.parse_args()
    base, out = args.base, Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw = out / "raw"
    shutil.rmtree(raw, ignore_errors=True)

    top = json.load(urlopen(base + "/api/priorities?country=Uganda&adm1=Northern&adm2=Arua&limit=1"))[0]
    pid, served = top["id"], top["served_population"]
    script = {k: (c.format(served=f"{served:,}"), s.format(served=served)) for k, (c, s) in SCRIPT.items()}
    clips = synthesize(script, args.piper, args.voice, raw / "audio")
    timeline: list[tuple[float, Path]] = []

    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(viewport={"width": 1280, "height": 720}, record_video_dir=str(raw),
                             record_video_size={"width": 1280, "height": 720})
        ctx.add_init_script(OVERLAY)
        pg = ctx.new_page()
        t_video = time.monotonic()
        pending = {"until": 0.0}

        def wait_voice():
            """Block until the previous narration has finished playing."""
            left = pending["until"] - time.monotonic()
            if left > 0:
                pg.wait_for_timeout(int(left * 1000))

        def say(key, title=None, hold=0.0):
            """Show the caption and start the narration; actions may continue while it plays."""
            wait_voice()
            caption = script[key][0]
            idx = len(timeline)
            pg.evaluate("([t, h, m]) => { __cap(t, h); __mark(m); }", [caption, title, list(marker_rgb(idx))])
            wav, secs = clips[key]
            timeline.append((time.monotonic() - t_video, wav))
            pending["until"] = time.monotonic() + secs + 0.35
            if hold:
                pg.wait_for_timeout(int(hold * 1000))

        def click(sel, pause=0.7):
            pg.evaluate("s => __flash(s)", sel)
            pg.wait_for_timeout(450)
            pg.click(sel)
            pg.wait_for_timeout(int(pause * 1000))

        def typ(sel, text):
            pg.click(sel)
            pg.type(sel, text, delay=30)

        pg.goto(base)
        pg.wait_for_function("document.querySelector('#s-points').textContent !== '–'")
        pg.wait_for_timeout(1200)
        say("title", TITLE.format(sub="Predicting and fixing broken rural water points with open government data"))
        wait_voice()
        pg.wait_for_timeout(600)
        say("problem")
        pg.select_option("#country", "Uganda")
        pg.wait_for_selector("#regions li")
        say("predict")
        click("#regions li", 1.5)
        click("#regions li:nth-child(2)", 1.5)
        say("rank")
        wait_voice()
        click("#maint-go", 0.5)
        say("maint")
        click("[data-view=impact]", 0.5)
        pg.wait_for_selector("#model-card h3")
        say("model")
        pg.wait_for_timeout(1500)
        pg.evaluate("document.querySelector('.savings')?.scrollIntoView({block:'center'})")
        click("[data-view=plan]", 1)
        box = pg.locator("#plan-map").bounding_box()
        pg.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        pg.fill("#plan-km", "")
        typ("#plan-km", "150")
        say("route")
        click("#plan-go")
        pg.wait_for_selector(".stops li", timeout=20000)
        wait_voice()
        pg.select_option("#plan-mode", "inspect")
        pg.fill("#plan-stops", "10")
        say("inspect")
        click("#plan-go", 1)
        pg.wait_for_function("document.querySelector('#plan-result').textContent.includes('least sure')", timeout=20000)
        wait_voice()
        click("[data-view=report]", 0.5)
        say("report")
        typ("#r-id", str(pid))
        pg.check("input[value=broken]")
        typ("#r-note", "Handle broken, no water for 2 weeks")
        click("#report-form button[type=submit]", 1.2)
        wait_voice()
        click("[data-view=join]", 0.5)
        say("join")
        typ("#j-name", "Amina Okello")
        pg.check("input[name=j-mode][value=paid]")
        pg.check(".skills input[value=mechanic]")
        click("#join-form button[type=submit]", 0.8)
        mechanic = pg.evaluate("localStorage.getItem('wp:user')")
        click("[data-view=jobs]", 0.8)
        click("#jobs [data-open]", 0.8)
        pg.select_option("#jm-role", "lead mechanic")
        pg.check("#jm-paid")
        click("#jm-go", 0.8)
        # sponsor: a different person (signed out)
        pg.evaluate("localStorage.removeItem('wp:user')")
        click("#modal .close", 0.3)
        click("#jobs [data-open]", 0.6)
        say("pledge")
        typ("#pl-amt", "120")
        typ("#pl-name", "Rotary Club Kampala")
        click("#pl-go", 1)
        # mechanic fixes it and adds evidence
        pg.evaluate("u => localStorage.setItem('wp:user', u)", mechanic)
        click("#modal .close", 0.3)
        click("#jobs [data-open]", 0.6)
        say("evidence")
        pg.uncheck("#ev-gps")
        pg.set_input_files("#ev-file", str(PHOTO))
        typ("#ev-note", "New cup seals and rising main fitted")
        click("#ev-form button", 1.2)
        wait_voice()
        click("#jm-done", 0.8)
        say("complete")
        pg.evaluate("localStorage.removeItem('wp:user')")
        for name, phone in [("Teacher Grace", "+256700000001"), ("Pastor John", "+256700000002")]:
            click("#modal .close", 0.3)
            click("#jobs [data-open]", 0.5)
            typ("#v-name", name)
            typ("#v-contact", phone)
            pg.uncheck("#v-gps")
            click("[data-v=working]", 1)
        say("verified", hold=1.5)
        pg.evaluate("document.querySelector('#modal-body h2')?.scrollIntoView({block:'start'})")
        wait_voice()
        pg.evaluate("u => localStorage.setItem('wp:user', u)", mechanic)
        click("#modal .close", 0.3)
        click("[data-view=join]", 0.8)
        say("earned")
        wait_voice()
        click("[data-view=integrations]", 0.5)
        say("open")
        wait_voice()
        say("end", TITLE.format(sub="MIT licensed · Data: Water Point Data Exchange (WPdx+) · OpenStreetMap"))
        wait_voice()
        pg.wait_for_timeout(2500)
        print(f"scenes took {time.monotonic() - t_video:.1f}s")
        video = pg.video.path()
        ctx.close()
        br.close()

    total = time.monotonic() - t_video
    print(f"recorded {total:.0f}s, {len(timeline)} narration clips")
    if not shutil.which("ffmpeg"):
        print("ffmpeg not found; raw video at", video)
        return
    mp4 = out / "waterpulse-demo.mp4"
    marks = find_markers(Path(video), len(timeline))
    fixed = [(m if m is not None else t, wav) for (t, wav), m in zip(timeline, marks)]
    print("sync drift by scene (s):", [round(t - m, 1) if m is not None else "missing" for (t, _), m in zip(timeline, marks)])
    timeline, prev_end, shifted = [], 0.0, 0
    for t, wav in fixed:  # never let two voice clips overlap
        if not wav:
            continue
        if t < prev_end + 0.15:
            t, shifted = prev_end + 0.15, shifted + 1
        timeline.append((t, wav))
        prev_end = t + duration(wav)
    print(f"clips shifted to avoid overlap: {shifted}; narration ends at {prev_end:.1f}s")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(video)]
    vf = ["-vf", "delogo=x=1:y=1:w=15:h=15"]
    if timeline:
        for _, wav in timeline:
            cmd += ["-i", str(wav)]
        delays = "".join(f"[{i + 1}:a]adelay={int(t * 1000)}|{int(t * 1000)}[a{i}];" for i, (t, _) in enumerate(timeline))
        mix = "".join(f"[a{i}]" for i in range(len(timeline)))
        cmd += ["-filter_complex", f"{delays}{mix}amix=inputs={len(timeline)}:normalize=0,apad[aout]",
                "-map", "0:v", "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += vf + ["-c:v", "libx264", "-preset", "slow", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)]
    subprocess.run(cmd, check=True)
    shutil.rmtree(raw, ignore_errors=True)
    print("wrote", mp4)


if __name__ == "__main__":
    main()
