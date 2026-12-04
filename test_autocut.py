"""Run: python test_autocut.py [video.mp4]  (with a video it also renders, using fake AI word timings)"""
import sys

import autocut as ac

# pauses are padded, fillers cut exactly, edges not padded
k = ac.keep_segments([(0, 1), (3, 5), (9, 10)], [(6, 6.4)], dur=10, pad=0.1)
assert k == [(0.9, 3.1), (4.9, 6), (6.4, 9.1)], k
assert ac.span(1.5, 2, k) == (0.6, 1.1) and ac.span(3.2, 4.8, k) is None
a, b = ac.span(2.5, 5.5, k)  # a line across a cut gets squeezed, not dropped
assert abs(a - 1.6) < 1e-9 and abs(b - 2.8) < 1e-9, (a, b)

lines = ac.caption_lines([(1.2, 1.5, "Hello"), (1.5, 2.0, "there."), (6.0, 6.4, "Um,"), (6.5, 7.0, "okay")])
assert lines == [[1.2, 2.0, "Hello there."], [6.5, 7.0, "okay"]], lines
srt = ac.make_srt(lines, k)
assert "00:00:00,300 --> 00:00:01,100\nHello there." in srt, srt
assert ac.is_filler("Uh,") and not ac.is_filler("under")
print("logic ok")

if len(sys.argv) > 1:
    # stand-in for Whisper so the full pipeline (filler cuts + burned captions) runs offline
    ac.transcribe = lambda path, model, log: [(0.1, 0.5, "Hello"), (0.5, 1.0, "everyone,"),
                                              (2.95, 3.25, "Um."), (3.4, 3.9, "Today")]
    ac.autocut(sys.argv[1])
