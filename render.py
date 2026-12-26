"""Turn 7 still images + one narration WAV into a vertical MP4 under 5 MB."""
import subprocess, sys, textwrap, wave
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W, H, FPS, LIMIT = 720, 1280, 25, 4_800_000

def run(*a): subprocess.run(a, check=True, capture_output=True)

def seconds(p):
    with wave.open(str(p)) as w: return w.getnframes() / w.getframerate()

def font(size):
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf"):
        try: return ImageFont.truetype(f, size)
        except OSError: pass
    return ImageFont.load_default(size)

def caption(text, out):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(img)
    y = 900
    for line in textwrap.wrap(text, 30):
        d.text((W / 2, y), line, font=font(38), anchor="ma", fill="white", stroke_width=4, stroke_fill="black")
        y += 52
    img.save(out)

def render(images, lines, voice, out):
    work = Path(out).parent
    total = seconds(voice)
    words = [max(len(l.split()), 1) for l in lines]
    clips = []
    for i, (img, line, n) in enumerate(zip(images, lines, words)):
        frames = max(int(total * n / sum(words) * FPS), FPS)
        cap, clip = work / f"cap{i}.png", work / f"clip{i}.mp4"
        caption(line, cap)
        zoom = f"1+0.12*on/{frames}" if i % 2 == 0 else f"1.12-0.12*on/{frames}"
        graph = (f"[0:v]scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
                 f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}[bg];"
                 f"[bg][1:v]overlay=0:0,format=yuv420p[v]")
        run("ffmpeg", "-y", "-i", str(img), "-i", str(cap), "-filter_complex", graph, "-map", "[v]",
            "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(clip))
        clips.append(clip)
    listing = work / "clips.txt"
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in clips))
    kbps = min(int(LIMIT * 8 / total / 1000) - 80, 1500)
    run("ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(voice),
        "-c:v", "libx264", "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps*2}k",
        "-c:a", "aac", "-b:a", "64k", "-shortest", "-movflags", "+faststart", str(out))
    size = Path(out).stat().st_size
    if size >= 5_000_000: sys.exit(f"video too large: {size}")
    return size
