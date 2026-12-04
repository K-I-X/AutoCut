#!/usr/bin/env python3
"""Autocut editor: a timeline video editor where AI makes the first cut.

  python editor.py [video]
"""
import array
import copy
import glob
import os
import queue
import subprocess
import sys
import tempfile
import threading

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollBar,
                               QSlider, QSplitter, QToolBar, QVBoxLayout, QWidget)

import autocut as ac

FPS = 30
PEAKS_PER_SEC = 100
C = {k: QColor(v) for k, v in dict(
    bg="#1b1d21", panel="#24272c", track="#2a2e34", line="#3a3f47", text="#d6dae0", dim="#7d848e",
    clip="#2f7d8c", sel="#7fe3f5", audio="#2c5e44", wave="#8fdcb0", cap="#6e5320", cap_text="#f5e6c4",
    head="#ff4d3d").items()}


def tc(t):
    f = int(round(t * FPS))
    return f"{f // (3600 * FPS):02}:{f // (60 * FPS) % 60:02}:{f // FPS % 60:02}:{f % FPS:02}"


def load_peaks(src):
    """Loudness per 1/100 s, 0..1, for drawing the waveform."""
    raw = subprocess.run([ac.FFMPEG, "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "4000",
                          "-f", "s16le", "-"], capture_output=True, **ac.NO_WINDOW).stdout
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    n = 4000 // PEAKS_PER_SEC
    peaks = [max(map(abs, a[i:i + n]), default=0) for i in range(0, len(a), n)]
    top = max(peaks, default=0) or 1
    return [p / top for p in peaks]


def load_thumbs(src, dur, folder):
    step = max(1.0, dur / 300)
    subprocess.run([ac.FFMPEG, "-v", "error", "-i", src, "-vf", f"fps=1/{step},scale=-2:52", "-q:v", "5",
                    os.path.join(folder, "t%05d.jpg")], **ac.NO_WINDOW)
    return step, sorted(glob.glob(os.path.join(folder, "t*.jpg")))


class Timeline(QWidget):
    LABEL, RULER, VH, AH, CH, GAP = 52, 26, 62, 54, 30, 4

    def __init__(self, ed):
        super().__init__()
        self.ed, self.pps, self.scroll, self.drag = ed, 50.0, 0.0, None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(self.RULER + self.VH + self.AH + self.CH + 4 * self.GAP + 10)
        self.bar = QScrollBar(Qt.Horizontal)
        self.bar.valueChanged.connect(self.on_bar)

    def rows(self):
        v = self.RULER + self.GAP
        a = v + self.VH + self.GAP
        return (v, self.VH), (a, self.AH), (a + self.AH + self.GAP, self.CH)

    def x(self, t):
        return self.LABEL + t * self.pps - self.scroll

    def t(self, x):
        return max(0.0, (x - self.LABEL + self.scroll) / self.pps)

    def view_w(self):
        return max(1, self.width() - self.LABEL)

    def sync_bar(self):
        self.bar.blockSignals(True)
        self.bar.setRange(0, max(0, int(self.ed.seq_dur() * self.pps + 200 - self.view_w())))
        self.bar.setPageStep(self.view_w())
        self.bar.setValue(int(self.scroll))
        self.bar.blockSignals(False)
        self.update()

    def on_bar(self, v):
        self.scroll = float(v)
        self.update()

    def fit(self):
        d = self.ed.seq_dur()
        if d:
            self.pps = max(0.5, (self.view_w() - 30) / d)
        self.scroll = 0.0
        self.sync_bar()

    def zoom(self, f, at_x=None):
        at_x = self.x(self.ed.playhead) if at_x is None else at_x
        t = self.t(at_x)
        self.pps = min(800.0, max(0.5, self.pps * f))
        self.scroll = max(0.0, t * self.pps - (at_x - self.LABEL))
        self.sync_bar()

    def follow(self):
        x = self.x(self.ed.playhead)
        if x > self.width() - 20 or x < self.LABEL:
            self.scroll = max(0.0, self.ed.playhead * self.pps - 40)
            self.sync_bar()

    def resizeEvent(self, e):
        self.sync_bar()

    def paintEvent(self, _):
        ed, p, W, H = self.ed, QPainter(self), self.width(), self.height()
        (vy, vh), (ay, ah), (cy, ch) = self.rows()
        p.fillRect(self.rect(), C["bg"])
        for y, h in self.rows():
            p.fillRect(self.LABEL, y, W, h, C["track"])
        p.fillRect(0, 0, W, self.RULER, C["panel"])
        if not ed.src:
            p.setPen(C["dim"])
            p.drawText(self.rect(), Qt.AlignCenter, "Open a video to start  (Ctrl+O, or drop a file on the window)")
            return
        f = QFont(p.font())
        f.setPointSizeF(8)
        p.setFont(f)

        # ruler: pick a tick spacing that keeps labels ~80px apart
        step = next((s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * self.pps >= 80), 1200)
        t = int(self.t(self.LABEL) / step) * step
        while (x := self.x(t)) < W:
            if x >= self.LABEL:
                p.setPen(C["dim"])
                p.drawLine(QPointF(x, 12), QPointF(x, self.RULER))
                p.drawText(QPointF(x + 3, 11), tc(t) if step < 1 else tc(t)[3:8])
            for k in range(1, 5):
                xm = self.x(t + step * k / 5)
                if self.LABEL <= xm < W:
                    p.drawLine(QPointF(xm, self.RULER - 5), QPointF(xm, self.RULER))
            t += step

        p.save()
        p.setClipRect(self.LABEL, 0, W, H)
        for i, (a, b, s, e) in enumerate(ed.layout()):
            x0, x1 = self.x(a), self.x(b)
            if x1 < self.LABEL or x0 > W:
                continue
            sel = i == ed.sel
            vr, ar = QRectF(x0, vy, x1 - x0, vh), QRectF(x0, ay, x1 - x0, ah)
            p.save()
            p.setClipRect(vr.intersected(QRectF(self.LABEL, 0, W, H)))
            p.fillRect(vr, C["clip"])
            if ed.thumbs:
                tw = ed.thumbs[0].width() or 90
                k = max(0, int((self.LABEL - x0) // tw))
                xx = x0 + k * tw
                while xx < min(x1, W):
                    idx = min(len(ed.thumbs) - 1, int((s + (xx - x0) / self.pps) / ed.tstep))
                    p.drawPixmap(QPointF(xx, vy + 5), ed.thumbs[idx])
                    xx += tw
                p.fillRect(vr, QColor(47, 125, 140, 70))
            p.restore()
            p.fillRect(ar, C["audio"])
            if ed.peaks:
                p.setPen(C["wave"])
                mid, half = ay + ah / 2, ah / 2 - 4
                for px in range(int(max(x0, self.LABEL)), int(min(x1, W))):
                    t0 = s + (px - x0) / self.pps
                    i0 = int(t0 * PEAKS_PER_SEC)
                    v = max(ed.peaks[i0:max(i0 + 1, int((t0 + 1 / self.pps) * PEAKS_PER_SEC))], default=0)
                    p.drawLine(QPointF(px, mid - v * half), QPointF(px, mid + v * half))
            for r in (vr, ar):
                p.setPen(QPen(C["sel"], 2) if sel else QPen(C["bg"], 1))
                p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))

        for sp, (_, _, text) in zip(ed.cap_spans, ed.lines):
            if not sp or self.x(sp[1]) < self.LABEL or self.x(sp[0]) > W:
                continue
            r = QRectF(self.x(sp[0]), cy + 3, max(2.0, (sp[1] - sp[0]) * self.pps - 1), ch - 6)
            p.fillRect(r, C["cap"])
            p.setPen(C["cap_text"])
            tr = r.adjusted(4, 0, -2, 0)
            p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(text, Qt.ElideRight, int(tr.width())))
        p.restore()

        x = self.x(ed.playhead)
        if x >= self.LABEL:
            p.setPen(QPen(C["head"], 1.5))
            p.drawLine(QPointF(x, self.RULER - 2), QPointF(x, H))
            p.setBrush(C["head"])
            p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x + 6, 14),
                                     QPointF(x, 22), QPointF(x - 6, 14)]))
        p.fillRect(0, 0, self.LABEL, H, C["panel"])
        p.setPen(C["text"])
        for (y, h), name in zip(self.rows(), ("V1", "A1", "Captions")):
            p.drawText(QRectF(0, y, self.LABEL, h), Qt.AlignCenter, name)

    def hit(self, pos):
        (vy, _), (ay, ah), (cy, ch) = self.rows()
        x, y = pos.x(), pos.y()
        if y < self.RULER:
            return "ruler", None
        if cy <= y <= cy + ch:
            for j, sp in enumerate(self.ed.cap_spans):
                if sp and self.x(sp[0]) <= x <= self.x(sp[1]):
                    return "cap", j
        elif vy <= y <= ay + ah:
            for i, (a, b, _, _) in enumerate(self.ed.layout()):
                xa, xb = self.x(a), self.x(b)
                if xa <= x <= xa + 5:
                    return "trim_l", i
                if xb - 5 <= x <= xb:
                    return "trim_r", i
                if xa < x < xb:
                    return "clip", i
        return "empty", None

    def mousePressEvent(self, e):
        if not self.ed.clips or e.position().x() < self.LABEL:
            return
        kind, i = self.hit(e.position())
        if kind.startswith("trim"):
            a, _, s, _ = self.ed.layout()[i]
            self.ed.push_undo()
            self.drag = (kind, i, a, s)
            return
        self.ed.sel = i if kind == "clip" else None
        self.drag = ("scrub",) if kind in ("ruler", "empty") else None
        self.ed.seek(self.t(e.position().x()))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self.drag and self.drag[0] == "scrub":
            self.ed.seek(self.t(x))
        elif self.drag:
            kind, i, a, s = self.drag
            self.ed.trim(i, kind[-1], s + self.t(x) - a)
        else:
            trim = self.hit(e.position())[0].startswith("trim")
            self.setCursor(Qt.SizeHorCursor if trim else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self.drag and self.drag[0] != "scrub" and self.ed.undo and self.ed.undo[-1][0] == self.ed.clips:
            self.ed.undo.pop()  # a click on an edge without dragging isn't an edit
        self.drag = None

    def mouseDoubleClickEvent(self, e):
        kind, j = self.hit(e.position())
        if kind == "cap":
            self.ed.edit_caption(j)

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.25 if d > 0 else 0.8, e.position().x())
        else:
            self.scroll = max(0.0, min(float(self.bar.maximum()), self.scroll - d))
            self.sync_bar()


class Editor(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Autocut")
        self.resize(1280, 820)
        self.setAcceptDrops(True)
        self.src, self.dur, self.clips, self.lines, self.cap_spans = None, 0.0, [], [], []
        self.peaks, self.thumbs, self.tstep = [], [], 1.0
        self.sel, self.playhead, self.cur, self.undo, self.redo = None, 0.0, 0, [], []
        self.tmp = tempfile.TemporaryDirectory()
        self.q = queue.Queue()  # worker threads hand results to the UI thread through this
        QTimer(self, interval=50, timeout=self.pump).start()

        self.video = QVideoWidget()
        self.video.setStyleSheet("background:black")
        self.player, self.audio = QMediaPlayer(self), QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.playbackStateChanged.connect(self.on_state)
        self.timer = QTimer(self, interval=15, timeout=self.tick)
        self.tl = Timeline(self)
        self.build_ui()
        self.changed()

    # ---- layout ----
    def build_ui(self):
        tb = QToolBar("Edit")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.acts = {}
        for name, keys, fn, show in [
                ("Open…", ["Ctrl+O"], self.open_dialog, True),
                ("Undo", ["Ctrl+Z"], self.do_undo, True),
                ("Redo", ["Ctrl+Shift+Z", "Ctrl+Y"], self.do_redo, True),
                ("Split at playhead", ["Ctrl+K", "S"], self.split, True),
                ("Ripple delete", ["Delete", "Backspace"], self.delete, True),
                ("Zoom in", ["=", "+"], lambda: self.tl.zoom(1.5), True),
                ("Zoom out", ["-"], lambda: self.tl.zoom(1 / 1.5), True),
                ("Fit", ["\\"], self.tl.fit, True),
                ("Export…", ["Ctrl+M"], self.export, True),
                ("Play/Pause", ["Space", "K"], self.toggle_play, False),
                ("Back 1 frame", ["Left"], lambda: self.seek(self.playhead - 1 / FPS), False),
                ("Forward 1 frame", ["Right"], lambda: self.seek(self.playhead + 1 / FPS), False),
                ("Go to start", ["Home"], lambda: self.seek(0), False),
                ("Go to end", ["End"], lambda: self.seek(self.seq_dur()), False)]:
            act = QAction(name, self)
            act.setShortcuts([QKeySequence(k) for k in keys])
            act.setToolTip(f"{name}  ({keys[0]})")
            act.triggered.connect(fn)
            self.addAction(act)
            if show:
                tb.addAction(act)
            self.acts[name] = act

        side = QWidget()
        side.setFixedWidth(290)
        sl = QVBoxLayout(side)
        title = QLabel("Auto Edit")
        title.setStyleSheet("font-size:18px;font-weight:600")
        sl.addWidget(title)
        hint = QLabel("AI finds the pauses and ums and makes the cuts. Fix anything on the timeline after.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9aa1ab")
        sl.addWidget(hint)
        self.tight = self.slider(sl, "How tight to cut", 1, 10, 5, lambda v: f"{v} / 10")
        self.pause = self.slider(sl, "Shortest pause to cut", 2, 20, 5, lambda v: f"{v / 10:.1f} s")
        self.fill_cb = QCheckBox("Remove “um” and “uh” (AI)")
        self.cap_cb = QCheckBox("Make captions (AI)")
        for cb in (self.fill_cb, self.cap_cb):
            cb.setChecked(True)
            sl.addWidget(cb)
        self.auto_btn = QPushButton("Auto-edit")
        self.auto_btn.setObjectName("primary")
        self.auto_btn.clicked.connect(self.auto_edit)
        sl.addWidget(self.auto_btn)
        self.bar = QProgressBar(maximum=1000, textVisible=False)
        self.bar.setFixedHeight(6)
        sl.addWidget(self.bar)
        self.logbox = QPlainTextEdit(readOnly=True)
        sl.addWidget(self.logbox, 1)
        self.burn = QCheckBox("Burn captions into video")
        self.burn.setChecked(True)
        sl.addWidget(self.burn)
        self.export_btn = QPushButton("Export…")
        self.export_btn.clicked.connect(self.export)
        sl.addWidget(self.export_btn)

        mon = QWidget()
        ml = QVBoxLayout(mon)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(self.video, 1)
        self.cap_label = QLabel()
        self.cap_label.setAlignment(Qt.AlignCenter)
        self.cap_label.setFixedHeight(34)
        self.cap_label.setStyleSheet("background:black;color:white;font-size:17px;font-weight:600")
        ml.addWidget(self.cap_label)
        row = QHBoxLayout()
        row.setContentsMargins(8, 4, 8, 4)
        self.timecode = QLabel()
        self.timecode.setStyleSheet("font-family:monospace;font-size:15px;color:#7fe3f5")
        row.addWidget(self.timecode)
        row.addStretch()
        for text, tip, fn in [("⏮", "Go to start (Home)", lambda: self.seek(0)),
                              ("◀", "Back 1 frame (Left)", lambda: self.seek(self.playhead - 1 / FPS)),
                              ("▶", "Play/Pause (Space)", self.toggle_play),
                              ("▶|", "Forward 1 frame (Right)", lambda: self.seek(self.playhead + 1 / FPS)),
                              ("⏭", "Go to end (End)", lambda: self.seek(self.seq_dur()))]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFixedSize(44, 32)
            b.setFocusPolicy(Qt.NoFocus)  # keep Space for play/pause
            b.clicked.connect(fn)
            row.addWidget(b)
            if text == "▶":
                self.play_btn = b
        row.addStretch()
        self.stats = QLabel()
        self.stats.setStyleSheet("color:#9aa1ab")
        row.addWidget(self.stats)
        ml.addLayout(row)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(side)
        top.addWidget(mon)
        top.setStretchFactor(1, 1)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self.tl, 1)
        bl.addWidget(self.tl.bar)
        main = QSplitter(Qt.Vertical)
        main.addWidget(top)
        main.addWidget(bottom)
        main.setSizes([540, 240])
        self.setCentralWidget(main)
        self.tl.setFocus()

    def slider(self, layout, label, lo, hi, val, fmt):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        out = QLabel(fmt(val))
        row.addStretch()
        row.addWidget(out)
        layout.addLayout(row)
        s = QSlider(Qt.Horizontal, minimum=lo, maximum=hi, value=val)
        s.valueChanged.connect(lambda v: out.setText(fmt(v)))
        layout.addWidget(s)
        return s

    # ---- edit model: clips are [source_start, source_end], in order, never overlapping ----
    def layout(self):
        out, t = [], 0.0
        for s, e in self.clips:
            out.append((t, t + e - s, s, e))
            t += e - s
        return out

    def seq_dur(self):
        return sum(e - s for s, e in self.clips)

    def locate(self, T):
        """Edited time -> (clip index, source time)."""
        t = 0.0
        for i, (s, e) in enumerate(self.clips):
            if T < t + e - s or i == len(self.clips) - 1:
                return i, min(e, s + max(0.0, T - t))
            t += e - s
        return 0, 0.0

    def changed(self):
        self.cap_spans = [ac.span(s, e, self.clips) for s, e, _ in self.lines]
        if self.sel is not None and self.sel >= len(self.clips):
            self.sel = None
        n, sd = len(self.clips), self.seq_dur()
        self.stats.setText(f"{n} clip{'s' * (n != 1)} · {sd:.1f}s of {self.dur:.1f}s" if self.src else "")
        for w in (self.auto_btn, self.export_btn, self.acts["Export…"]):
            w.setEnabled(bool(self.src))
        self.acts["Undo"].setEnabled(bool(self.undo))
        self.acts["Redo"].setEnabled(bool(self.redo))
        self.tl.sync_bar()
        self.seek(self.playhead)

    def push_undo(self):
        self.undo.append((copy.deepcopy(self.clips), copy.deepcopy(self.lines)))
        self.redo.clear()

    def do_undo(self):
        if self.undo:
            self.redo.append((self.clips, self.lines))
            self.clips, self.lines = self.undo.pop()
            self.changed()

    def do_redo(self):
        if self.redo:
            self.undo.append((self.clips, self.lines))
            self.clips, self.lines = self.redo.pop()
            self.changed()

    def split(self):
        if not self.clips:
            return
        i, t = self.locate(self.playhead)
        s, e = self.clips[i]
        if t - s < 0.05 or e - t < 0.05:
            return
        self.push_undo()
        self.clips[i:i + 1] = [[s, t], [t, e]]
        self.sel = i + 1
        self.changed()

    def delete(self):
        if self.sel is None or len(self.clips) < 2:
            return
        self.push_undo()
        self.playhead = self.layout()[self.sel][0]
        del self.clips[self.sel]
        self.sel = None
        self.changed()

    def trim(self, i, side, value):
        """Ripple trim; an edge can grow back into cut material but never past its neighbour."""
        s, e = self.clips[i]
        if side == "l":
            lo = self.clips[i - 1][1] if i else 0.0
            self.clips[i][0] = min(max(value, lo), e - 0.1)
        else:
            hi = self.clips[i + 1][0] if i + 1 < len(self.clips) else self.dur
            self.clips[i][1] = max(min(value, hi), s + 0.1)
        self.changed()

    def edit_caption(self, j):
        text, ok = QInputDialog.getText(self, "Edit caption", "Caption text (leave empty to delete):",
                                        text=self.lines[j][2])
        if ok:
            self.push_undo()
            if text.strip():
                self.lines[j][2] = text.strip()
            else:
                del self.lines[j]
            self.changed()

    # ---- playback: the player plays the source; we hop over the cuts ----
    def seek(self, T):
        if not self.clips:
            return self.tl.update()
        self.playhead = max(0.0, min(T, self.seq_dur()))
        self.cur, s = self.locate(self.playhead)
        self.player.setPosition(int(s * 1000))
        self.after_move()

    def after_move(self):
        self.timecode.setText(f"{tc(self.playhead)}  /  {tc(self.seq_dur())}")
        src_t = self.locate(self.playhead)[1] if self.clips else 0
        self.cap_label.setText(next((x for s, e, x in self.lines if s <= src_t <= e), ""))
        self.tl.update()

    def toggle_play(self):
        if not self.clips:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.playhead >= self.seq_dur() - 0.05:
                self.seek(0)
            self.player.play()

    def on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.play_btn.setText("❚❚" if playing else "▶")
        self.timer.start() if playing else self.timer.stop()

    def tick(self):
        pos = self.player.position() / 1000
        if pos >= self.clips[self.cur][1] - 0.015:
            if self.cur + 1 >= len(self.clips):
                self.player.pause()
                self.playhead = self.seq_dur()
                return self.after_move()
            self.cur += 1
            self.player.setPosition(int(self.clips[self.cur][0] * 1000))
            pos = self.clips[self.cur][0]
        s, e = self.clips[self.cur]
        self.playhead = sum(b - a for a, b in self.clips[:self.cur]) + min(max(pos - s, 0.0), e - s)
        self.tl.follow()
        self.after_move()

    # ---- files and background work ----
    def pump(self):
        while not self.q.empty():
            fn, args = self.q.get()
            fn(*args)

    def post(self, fn, *args):
        self.q.put((fn, args))

    def run(self, work, on_done, busy=True):
        if busy:
            self.set_busy(True)

        def target():
            try:
                self.post(on_done, work())
            except Exception as e:  # report in the log instead of killing the thread silently
                self.post(self.log, f"Error: {e}")
            if busy:
                self.post(self.set_busy, False)
        threading.Thread(target=target, daemon=True).start()

    def set_busy(self, busy):
        for w in (self.auto_btn, self.export_btn, self.acts["Export…"], self.acts["Open…"]):
            w.setEnabled(not busy)
        if busy:
            self.bar.setRange(0, 0)  # indeterminate until real progress arrives
        else:
            self.bar.setRange(0, 1000)

    def progress(self, f):
        self.bar.setRange(0, 1000)
        self.bar.setValue(int(f * 1000))

    def log(self, msg):
        self.logbox.appendPlainText(msg)

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open video", "",
                                              "Video (*.mp4 *.mov *.m4v *.mkv *.webm *.avi);;All files (*)")
        if path:
            self.load(path)

    def load(self, path):
        try:
            dur, _ = ac.probe(path)
        except Exception as e:
            return QMessageBox.warning(self, "Can't open video", f"{os.path.basename(path)}\n\n{e}")
        self.player.pause()
        self.src, self.dur, self.clips, self.lines = path, dur, [[0.0, dur]], []
        self.peaks, self.thumbs, self.undo, self.redo, self.sel, self.playhead = [], [], [], [], None, 0.0
        self.player.setSource(QUrl.fromLocalFile(os.path.abspath(path)))
        self.setWindowTitle(f"{os.path.basename(path)} – Autocut")
        self.logbox.clear()
        self.log(f"Opened {os.path.basename(path)} ({dur:.1f}s). Press Auto-edit.")
        self.changed()
        self.tl.fit()
        folder = tempfile.mkdtemp(dir=self.tmp.name)
        self.run(lambda: (load_peaks(path), load_thumbs(path, dur, folder)),
                 lambda r: self.media_loaded(path, r), busy=False)

    def media_loaded(self, path, result):
        if path != self.src:
            return
        self.peaks, (self.tstep, files) = result
        self.thumbs = [QPixmap(f) for f in files]
        self.tl.update()

    def auto_edit(self):
        src, tight, pause = self.src, self.tight.value(), self.pause.value() / 10
        fill, cap = self.fill_cb.isChecked(), self.cap_cb.isChecked()
        self.logbox.clear()
        self.run(lambda: ac.analyze(src, tight, pause, fillers=fill, captions=cap,
                                    log=lambda m: self.post(self.log, m)),
                 lambda r: self.apply_auto(src, r))

    def apply_auto(self, src, result):
        if src != self.src:
            return
        _, keeps, lines = result
        self.push_undo()
        self.clips, self.lines, self.sel, self.playhead = [list(k) for k in keeps], lines, None, 0.0
        self.changed()
        self.tl.fit()
        self.log("Done. Press Space to watch the edit. Ctrl+Z undoes it.")

    def export(self):
        if not self.src:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export video", ac.output_path(self.src), "MP4 video (*.mp4)")
        if not out:
            return
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
        if os.path.abspath(out) == os.path.abspath(self.src):
            return QMessageBox.warning(self, "Export", "Pick a different name so the original isn't overwritten.")
        src, clips = self.src, copy.deepcopy(self.clips)
        srt = ac.make_srt(self.lines, clips) if self.lines else None

        def work():
            ac.render(src, clips, out, srt if self.burn.isChecked() else None,
                      lambda f: self.post(self.progress, f))
            if srt:
                with open(os.path.splitext(out)[0] + ".srt", "w", encoding="utf-8") as f:
                    f.write(srt)
            return out
        self.log(f"Exporting {os.path.basename(out)}…")
        self.run(work, self.exported)

    def exported(self, out):
        self.progress(1)
        self.log(f"Exported {out}")
        if QMessageBox.question(self, "Export finished", f"Saved {os.path.basename(out)}.\n\nShow it in its folder?") \
                == QMessageBox.Yes:
            ac.reveal(out)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.load(e.mimeData().urls()[0].toLocalFile())


def dark(app):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [("Window", "#24272c"), ("WindowText", "#d6dae0"), ("Base", "#1b1d21"),
                      ("AlternateBase", "#2a2e34"), ("Text", "#d6dae0"), ("Button", "#2f333a"),
                      ("ButtonText", "#d6dae0"), ("Highlight", "#2f8fa3"), ("HighlightedText", "#ffffff"),
                      ("ToolTipBase", "#2f333a"), ("ToolTipText", "#d6dae0"), ("PlaceholderText", "#7d848e")]:
        pal.setColor(getattr(QPalette.ColorRole, role), QColor(col))
    for role in ("WindowText", "Text", "ButtonText"):
        pal.setColor(QPalette.Disabled, getattr(QPalette.ColorRole, role), QColor("#6b7179"))
    app.setPalette(pal)
    app.setStyleSheet("QPushButton#primary{background:#2f8fa3;color:white;border:0;border-radius:4px;"
                      "padding:9px;font-weight:600}QPushButton#primary:disabled{background:#3a3f47;color:#7d848e}"
                      "QToolBar{border:0;spacing:2px;padding:4px}QSplitter::handle{background:#15171a}")


def main():
    for name in ("stdout", "stderr"):  # the windowed app has none; download progress bars write to them
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))
    app = QApplication(sys.argv)
    app.setApplicationName("Autocut")
    app.setWindowIcon(QIcon(os.path.join(os.path.dirname(ac.FONT), "icon.png")))
    dark(app)
    w = Editor()
    w.show()
    if not ac.FFMPEG:
        QMessageBox.critical(w, "ffmpeg missing", "Autocut needs ffmpeg.\nGet it from https://ffmpeg.org/download.html")
    elif len(sys.argv) > 1:
        w.load(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
