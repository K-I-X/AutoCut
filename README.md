# Autocut

A video editor where AI makes the first cut. Open a video and press **Auto-edit**. Autocut:

- cuts pauses and dead air
- removes "um", "uh", "hmm" (AI speech recognition: Whisper, runs on your computer)
- writes captions you can edit, burns them into the video, and also saves them as a `.srt` file

Every cut lands on the timeline, so you can watch the edit and fix anything before you export.
The original file is never touched.

## Download

Get the app for **Windows** or **Mac** from the [Releases page](https://github.com/K-I-X/AutoCut/releases/latest).
Nothing else to install. The release page says which file to pick and how to get past the first-launch warning.

## Using it

Open a video (**Ctrl+O** / **Cmd+O**, or drop a file on the window), press **Auto-edit**, press **Space** to watch the result, then **Export**.

If it cuts too much, lower **How tight to cut**. If it leaves short pauses in, lower **Shortest pause to cut**.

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

On a Mac, Ctrl in these shortcuts is Cmd.

## Making a new release

On GitHub, open **Actions → Build apps → Run workflow**, type a version like `v1.0.1`, and press **Run workflow**.
About 10 minutes later the Windows installer and both Mac apps are on the Releases page.
Leave the version empty to only build them (they appear as downloads on the workflow run).

## Running from source

For developers: install Python 3.10+, then `pip install -r requirements.txt` and run `python editor.py`.
`python test_autocut.py` runs the tests, and `python autocut.py video.mp4` auto-edits without opening a window.
