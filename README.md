# Autocut

A timeline video editor where AI makes the first cut. Open a video and press **Auto-edit**. Autocut:

- cuts pauses and dead air
- removes "um", "uh", "hmm" (AI speech recognition: Whisper, runs offline on your computer)
- writes captions you can edit, burns them into the video, and also saves them as a `.srt` file

Every cut lands on the timeline, so you can watch the edit and fix anything before you export.
The original file is never touched.

## Setup (once)

1. Install **Python 3.9+** from python.org. On Windows, tick "Add Python to PATH" during setup.
2. Install **ffmpeg**:
   - Mac: `brew install ffmpeg`
   - Windows: `winget install ffmpeg`
   - Linux: `sudo apt install ffmpeg`
3. Install the app's libraries:

```bash
pip install -r requirements.txt
```

## Use

```bash
python editor.py
```

Open a video (**Ctrl+O**, or drop a file on the window), press **Auto-edit**, press **Space** to watch the result, then **Export**.
The first auto-edit downloads the speech model (about 150 MB).

If it cuts too much, lower **How tight to cut**. If it leaves short pauses in, lower **Shortest pause to cut**.

### On the timeline

| Do this | How |
|---|---|
| Play / pause | Space or K |
| Move the playhead | Click or drag the ruler; ← → step one frame; Home / End |
| Split a clip | Ctrl+K or S (cuts at the playhead) |
| Delete a clip and close the gap | Click it, then Delete |
| Trim a clip | Drag its left or right edge (it can grow back into cut material) |
| Fix a caption | Double-click it |
| Zoom | Ctrl + scroll, or = and -; \ fits the whole edit |
| Undo / redo | Ctrl+Z / Ctrl+Shift+Z |
| Export | Ctrl+M |

## No window

To auto-edit straight from the terminal:

```bash
python autocut.py myvideo.mp4 --tight 7 --model small
```

Run `python autocut.py --help` for all options. `--model small` or `medium` hears words more accurately but runs slower.

## Tests

```bash
python test_autocut.py
```
