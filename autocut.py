#!/usr/bin/env python3
"""Autocut: pick a video, press one button, get a tighter edit back.

Cuts dead air, removes "um"/"uh" with AI speech recognition (Whisper, runs
offline), and burns in captions. Uses the ffmpeg from the imageio-ffmpeg package,
or the one on PATH.

  python editor.py                  # open the editor
  python autocut.py video.mp4 ...   # no window: auto-edit straight from the terminal
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "ah", "hmm", "mm", "mhm"}
# Whisper drops fillers unless the prompt shows it a verbatim transcript.
VERBATIM_PROMPT = "Umm, so, uh, I was like, hmm... Okay, um, here's the thing."
FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "CaptionFont.ttf")
# Keep ffmpeg from flashing a console window for every call in the Windows app.
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # not installed, or its binary is missing: fall back to PATH
    FFMPEG = shutil.which("ffmpeg")


def _run(args, check=True, binary=False):
    if not FFMPEG:
        raise RuntimeError("ffmpeg isn't installed. Get it from https://ffmpeg.org/download.html")
    text = {} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}
    r = subprocess.run([FFMPEG, *args], capture_output=True, **text, **NO_WINDOW)
    if check and r.returncode:
        err = r.stderr if not binary else r.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"ffmpeg failed:\n{err[-1500:]}")
    return r


def probe(path):
    """(duration_seconds, has_audio)"""
    err = _run(["-hide_banner", "-i", path], check=False).stderr  # no output file: ffmpeg just describes the input
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    if not m:
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else "Not a video ffmpeg can read.")
    h, mi, se = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(se), bool(re.search(r"Stream #.*: Audio:", err))


def silence_threshold(path, aggressiveness):
    """dB level counted as silence: the clip's average loudness minus a margin (1 = gentle, 10 = tight)."""
    err = _run(["-hide_banner", "-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"]).stderr
    mean = float(re.search(r"mean_volume: (-?[\d.]+) dB", err).group(1))
    return max(-60.0, min(-15.0, mean - (22 - 1.6 * aggressiveness)))


def find_silences(path, thr_db, min_pause, dur):
    err = _run(["-hide_banner", "-i", path, "-vn", "-af",
                f"silencedetect=n={thr_db:.1f}dB:d={min_pause}", "-f", "null", "-"]).stderr
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    ends += [dur] * (len(starts) - len(ends))  # silence running to the end of the file
    return [(max(0.0, s), e) for s, e in zip(starts, ends)]


def transcribe(path, model_size, log):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise RuntimeError("AI features need faster-whisper:  pip install faster-whisper")
    log(f"Loading AI speech model '{model_size}' (first run downloads it)…")
    import numpy as np
    model = WhisperModel(model_size, device="auto", compute_type="int8")
    # Decode with our ffmpeg rather than faster-whisper's PyAV path, which breaks with av>=19.
    audio = np.frombuffer(_run(["-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                               binary=True).stdout, np.float32)
    segments, info = model.transcribe(audio, word_timestamps=True, initial_prompt=VERBATIM_PROMPT)
    words = []
    for seg in segments:
        words += [(w.start, w.end, w.word.strip()) for w in seg.words or []]
        log(f"  heard up to {seg.end:.0f}s / {info.duration:.0f}s")
    return words


def is_filler(word):
    return word.lower().strip(" ,.!?…-") in FILLERS


def keep_segments(silences, fillers, dur, pad):
    """Spans of the source to keep. Silences shrink by `pad` so speech isn't clipped; fillers are cut exactly."""
    cuts = [(s if s <= 0 else s + pad, e if e >= dur else e - pad) for s, e in silences]
    cuts = sorted([c for c in cuts if c[1] - c[0] > 0.05] + list(fillers))
    keeps, t = [], 0.0
    for s, e in cuts:
        if s > t:
            keeps.append((t, s))
        t = max(t, e)
    if t < dur:
        keeps.append((t, dur))
    return [(s, e) for s, e in keeps if e - s >= 0.1]


def caption_lines(words, max_words=6, max_len=2.5):
    """Group words into caption lines [start, end, text] in source time; fillers left out."""
    lines, cur = [], []
    for s, e, w in words:
        if is_filler(w):
            continue
        if cur and (len(cur) >= max_words or e - cur[0][0] > max_len or s - cur[-1][1] > 0.6):
            lines.append(cur)
            cur = []
        cur.append((s, e, w))
    if cur:
        lines.append(cur)
    return [[l[0][0], l[-1][1], " ".join(w for _, _, w in l)] for l in lines]


def span(s, e, keeps):
    """Edited-time span of source span s..e (a line cut in the middle is squeezed), or None if all cut."""
    out, offset = [], 0.0
    for ks, ke in keeps:
        a, b = max(s, ks), min(e, ke)
        if a < b:
            out.append((offset + a - ks, offset + b - ks))
        offset += ke - ks
    return (out[0][0], out[-1][1]) if out else None


def make_srt(lines, keeps):
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    entries = [(sp, text) for s, e, text in lines if text.strip() and (sp := span(s, e, keeps))]
    return "\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{text}\n" for i, ((a, b), text) in enumerate(entries, 1))


def _ffmpeg_script_flag():
    major = int(re.search(r"version n?(\d+)", _run(["-version"]).stdout).group(1))
    return "-/filter_complex" if major >= 7 else "-filter_complex_script"


def render(src, keeps, out, srt, progress):
    graph = []
    for i, (s, e) in enumerate(keeps):
        graph.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        graph.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
    graph.append("".join(f"[v{i}][a{i}]" for i in range(len(keeps))) + f"concat=n={len(keeps)}:v=1:a=1[cv][a]")
    style = "FontName=DejaVu Sans,FontSize=18,Bold=1,Outline=2,Shadow=0,MarginV=40"
    graph.append(f"[cv]subtitles=subs.srt:fontsdir=.:force_style='{style}'[v]" if srt else "[cv]null[v]")
    total = sum(e - s for s, e in keeps)

    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "graph.txt"), "w", encoding="utf-8") as f:
            f.write(";\n".join(graph))
        if srt:
            with open(os.path.join(tmp, "subs.srt"), "w", encoding="utf-8") as f:
                f.write(srt)
            shutil.copy(FONT, tmp)  # the bundled ffmpeg can't look up system fonts
        cmd = [FFMPEG, "-y", "-hide_banner", "-nostats", "-i", os.path.abspath(src),
               _ffmpeg_script_flag(), "graph.txt", "-map", "[v]", "-map", "[a]",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
               "-progress", "pipe:1", os.path.abspath(out)]
        # cwd=tmp so the subtitles filter gets a bare filename: no path escaping on Windows.
        p = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
        err = []
        threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
        for line in p.stdout:
            if line.startswith("out_time_us=") and line[12:].strip().isdigit():
                progress(min(1.0, int(line[12:]) / 1e6 / total))
        if p.wait():
            raise RuntimeError("ffmpeg failed while rendering:\n" + "".join(err)[-1500:])


def output_path(src):
    base = os.path.splitext(src)[0] + "_autocut"
    out, n = base + ".mp4", 2
    while os.path.exists(out):
        out, n = f"{base}{n}.mp4", n + 1
    return out


def analyze(src, aggressiveness=5, min_pause=0.5, pad=0.12, fillers=True, captions=True,
            model="base", log=print):
    """The AI edit decision: (duration, keep spans, caption lines), all in source time."""
    dur, has_audio = probe(src)
    if not has_audio:
        raise RuntimeError("This video has no sound, so there's nothing to edit by.")

    log("Listening for dead air…")
    thr = silence_threshold(src, aggressiveness)
    silences = find_silences(src, thr, min_pause, dur)
    log(f"  found {len(silences)} pauses (quieter than {thr:.0f} dB for {min_pause}s+)")

    words = transcribe(src, model, log) if (fillers or captions) else []
    filler_cuts = [(s, e) for s, e, w in words if fillers and is_filler(w)]
    if fillers:
        log(f"  found {len(filler_cuts)} filler words")

    keeps = keep_segments(silences, filler_cuts, dur, pad)
    if not keeps:
        raise RuntimeError("Everything looked like silence. Lower the aggressiveness and try again.")
    new_dur = sum(e - s for s, e in keeps)
    log(f"Cut {dur:.1f}s down to {new_dur:.1f}s ({dur - new_dur:.1f}s removed, {len(keeps) - 1} cuts)")
    return dur, keeps, caption_lines(words) if captions else []


def autocut(src, aggressiveness=5, min_pause=0.5, pad=0.12, fillers=True, captions=True,
            model="base", log=print, progress=lambda f: None):
    _, keeps, lines = analyze(src, aggressiveness, min_pause, pad, fillers, captions, model, log)
    srt = make_srt(lines, keeps) if lines else None
    out = output_path(src)
    log("Rendering…")
    render(src, keeps, out, srt, progress)
    if srt:
        with open(os.path.splitext(out)[0] + ".srt", "w", encoding="utf-8") as f:
            f.write(srt)
    log(f"Done: {out}")
    return out


def reveal(path):
    if sys.platform == "win32":
        subprocess.run(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.run(["open", "-R", path])
    else:
        subprocess.run(["xdg-open", os.path.dirname(path)])


def main():
    if len(sys.argv) == 1:
        import editor
        return editor.main()
    ap = argparse.ArgumentParser(description="Auto-edit a video: cut pauses and ums, add captions.")
    ap.add_argument("video")
    ap.add_argument("--tight", type=int, default=5, help="1 gentle – 10 tight (default 5)")
    ap.add_argument("--min-pause", type=float, default=0.5, help="shortest pause to cut, seconds")
    ap.add_argument("--keep-fillers", action="store_true", help="don't remove um/uh")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--model", default="base", help="Whisper size: tiny, base, small, medium")
    a = ap.parse_args()
    autocut(a.video, a.tight, a.min_pause, fillers=not a.keep_fillers, captions=not a.no_captions,
            model=a.model, log=lambda m: print(f"\r{m:<8}"),
            progress=lambda f: print(f"\r  {f:4.0%}", end="", flush=True))


if __name__ == "__main__":
    main()
