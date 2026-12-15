# Test DaListener with a recording

The replay harness runs the native worker's English Moonshine engine, transcript callback, question detector and duplicate suppression. PyAV supplies mono 48 kHz frames from the first audio track in place of Windows process loopback. A temporary in-memory store catches recognition revisions in place of the live SQLite meeting store. This is an offline throughput test. It does not measure live Zoom latency or exercise Windows audio permissions.

From the project root, use a local model cache with the same layout as the Windows application. The default isolated cache is `build/native-check`. The speech engine can download missing speech assets. Replace the example path with your file.

```powershell
$Video = "C:\Videos\Meeting.mp4"
.\.venv\Scripts\python.exe scripts/replay-recording.py $Video
```

Open `build/replay/DaListener.html` in Edge. The page references the original video by a relative path when possible. If the recording moves, choose the MP4 again in the page. No web server is needed. The player displays actual draft text and final transcript events at the audio offsets where the speech engine produced them. The highlighted transcript follows the start of each utterance.

To generate suggestions from the configured LAN service for flagged questions, explicitly add `--answers`. This step sends each question and up to three preceding transcript lines (at most 1,000 characters of context) to the answer server over HTTP. It transmits no audio or video. It saves model output for normal, short and clarifying responses. The first-output times measure the request through the first text returned, excluding speech recognition. Replaying these cached results requires no API access.

```powershell
.\.venv\Scripts\python.exe scripts/replay-recording.py $Video --reuse --answers
```

For a fully offline showcase, `--examples` accepts a local JSON object keyed by line start in milliseconds. Each value maps style names to example text. The page and Markdown export distinguish these written examples from server output.

Use a new `--output` directory per recording. Use `--reuse` only with the same recording. The cache, HTML, transcript and exports contain private meeting text and may include recognition mistakes. Keep them local. Bookmarks are stored in the browser when local storage is available. **Export** downloads Markdown including the transcript, bookmarked lines and any AI suggestions.

The replay UI is a separate test viewer. Its highlights, waveform, bookmark storage, draft view and export controls do not change the installed Windows app.
