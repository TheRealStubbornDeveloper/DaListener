import { useEffect, useState } from "react";
import { api, inboxApi } from "./api";
import { startBrowserCapture, stopBrowserCapture } from "./capture";
import { ActivityChip, Icon } from "./Brand";
import type { CaptureDetail, CaptureList, CaptureUpdate, ListeningSettings, ListeningStatus, NotesJob, SourceMode } from "./inboxTypes";

const initialList: CaptureList = {items: [], sources: [], collections: [], more: false};
const clock = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
const calendar = new Intl.DateTimeFormat(undefined, {dateStyle: "full"});
const offset = (ms: number) => `${Math.floor(ms / 60_000)}:${String(Math.floor(ms / 1_000) % 60).padStart(2, "0")}`;

function dayBoundary(date: string, next = false) {
  const [year, month, day] = date.split("-").map(Number);
  return String(new Date(year, month - 1, day + Number(next)).getTime() / 1_000);
}

interface ListeningProps {
  token: string;
  status: ListeningStatus;
  update: (status: ListeningStatus) => void;
}

function SoundSources({token, status, update}: ListeningProps) {
  const [draft, setDraft] = useState<ListeningSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [sharedTabs, setSharedTabs] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const settings = draft || status.settings;
  const select = (changes: Partial<ListeningSettings>) => setDraft({...settings, ...changes});
  const apps = new Map(status.sources.map(app => [app.id, app]));
  for (const app of settings.applications) {
    if (!apps.has(app.id)) apps.set(app.id, {...app, active: false});
  }

  async function change(task: () => Promise<void>) {
    setError("");
    setBusy(true);
    try {
      await task();
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function apply(next: ListeningSettings) {
    const updated = await inboxApi.configure(next);
    update(updated);
    setDraft(null);
    if (!next.enabled || next.mode !== "browser") {
      Object.keys(sharedTabs).forEach(stopBrowserCapture);
      setSharedTabs({});
    }
  }

  async function shareTab() {
    setSharing(true);
    setError("");
    try {
      const tab = await startBrowserCapture(token, true);
      setSharedTabs(previous => ({...previous, [tab.meetingId]: tab.title}));
    } catch (reason) {
      if (!String(reason).includes("Capture cancelled")) setError(String(reason));
    } finally {
      setSharing(false);
    }
  }

  useEffect(() => {
    function removeTab(event: Event) {
      const id = (event as CustomEvent<string>).detail;
      setSharedTabs(previous => Object.fromEntries(Object.entries(previous).filter(([key]) => key !== id)));
    }
    window.addEventListener("dalistener:capture-ended", removeTab);
    return () => window.removeEventListener("dalistener:capture-ended", removeTab);
  }, []);

  return <section className="panel sound-sources" id="sources" aria-labelledby="sound-sources-heading">
    <div className="section-heading">
      <div>
        <span className="eyebrow">BACKGROUND LISTENING</span>
        <h2 id="sound-sources-heading"><Icon name="sliders" /> Sound Sources</h2>
      </div>
      <ActivityChip status={status} />
    </div>
    <p role="status">{status.supported ? status.message : "Background listening requires Windows. You can still use Browser tools."}</p>
    {status.active.length > 0 && <p className="muted">Receiving audio from: {status.active.join(", ")}</p>}
    {error && <p className="error-text" role="alert">{error}</p>}
    {status.supported && <>
      <div className="source-controls">
        <label>Transcribe
          <select value={settings.mode} onChange={event => select({mode: event.target.value as SourceMode})}>
            <option value="all">All apps</option>
            <option value="apps" disabled={!status.can_target_apps}>Selected apps</option>
            <option value="output">One output device (mixed audio)</option>
            <option value="browser">Shared browser tabs</option>
          </select>
        </label>
        {settings.mode === "output" && <label>Playback device
          <select value={settings.output_id || ""} onChange={event => select({output_id: event.target.value || null})}>
            <option value="">Follow Windows default output</option>
            {settings.output_id && !status.outputs.some(output => output.id === settings.output_id) &&
              <option value={settings.output_id}>Previously selected output (unavailable)</option>}
            {status.outputs.map(output => <option value={output.id} key={output.id}>{output.name}</option>)}
          </select>
        </label>}
        <label>Unreviewed captures expire after
          <select value={settings.retention_days} onChange={event => select({retention_days: Number(event.target.value)})}>
            {[1, 3, 7, 14, 30, 90].map(days => <option key={days} value={days}>{days} {days === 1 ? "day" : "days"}</option>)}
          </select>
        </label>
      </div>
      {settings.mode === "apps" && <fieldset className="app-picker">
        <legend>Apps to transcribe</legend>
        <p className="muted">Play audio in an app to make it discoverable. Only the selected apps will be captured.</p>
        <div className="app-choices">
          {Array.from(apps.values()).map(app => <label key={app.id}>
            <input type="checkbox" checked={settings.applications.some(item => item.id === app.id)} onChange={event => select({
              applications: event.target.checked
                ? [...settings.applications, {id: app.id, name: app.name}]
                : settings.applications.filter(item => item.id !== app.id),
            })} /> {app.name}{app.active ? " · Active audio session" : ""}
          </label>)}
        </div>
        <button className="secondary-action" disabled={busy} onClick={() => change(async () => update(await inboxApi.status(true)))}>Refresh apps</button>
      </fieldset>}
      <div className="source-options">
        <label><input type="checkbox" checked={settings.microphone}
          onChange={event => select({microphone: event.target.checked})} /> Include default microphone (separate source)</label>
        <label><input type="checkbox" checked={status.start_at_sign_in} disabled={busy}
          onChange={event => {
            const enabled = event.target.checked;
            void change(async () => {
              const result = await inboxApi.startup(enabled);
              update({...status, start_at_sign_in: result.enabled});
            });
          }} /> Run in tray at Windows sign-in</label>
      </div>
      <div className="capture-actions">
        {status.settings.enabled && <button className="secondary-action" disabled={busy}
          onClick={() => change(() => apply({...status.settings, enabled: false}))}><Icon name="pause" size={16} /> Pause</button>}
        <button className="primary-action" disabled={busy || (settings.mode === "apps" && !settings.applications.length) || (status.settings.enabled && !draft)}
          onClick={() => change(() => apply({...settings, enabled: true}))}>
          <Icon name={status.settings.enabled ? "sliders" : "play"} size={16} /> {status.settings.enabled ? "Apply source settings" : "Start listening"}
        </button>
        {!status.settings.enabled && draft && <button className="secondary-action" disabled={busy || (settings.mode === "apps" && !settings.applications.length)}
          onClick={() => change(() => apply(settings))}>Save without listening</button>}
        {status.settings.enabled && status.settings.mode === "browser" && <button className="secondary-action" disabled={sharing || !token}
          onClick={shareTab}>{sharing ? "Waiting for picker…" : "Share a tab"}</button>}
        {settings.mode === "browser" && <button className="secondary-action" disabled={busy}
          onClick={() => change(async () => { await api.openBrowser(); })}>Open in default browser</button>}
      </div>
      {Object.entries(sharedTabs).map(([id, title]) => <p key={id}>
        <button className="secondary-action" onClick={() => stopBrowserCapture(id)}>Stop sharing {title}</button>
      </p>)}
      <p className="muted">English speech is transcribed on this PC. This inbox stores text only. Tab sharing ends when you close its window.</p>
    </>}
  </section>;
}

function CaptureEditor({capture, changed, discarded}: {
  capture: CaptureDetail;
  changed: (capture: CaptureDetail) => void;
  discarded: () => void;
}) {
  const [edits, setEdits] = useState({
    title: capture.title, collection: capture.collection, tags: capture.tags.join(", "),
    note: capture.note, summary: capture.summary,
  });
  const [trimStart, setTrimStart] = useState(String((capture.trim_start || 0) / 1_000));
  const [trimEnd, setTrimEnd] = useState(String((capture.trim_end ?? capture.lines.at(-1)?.end_ms ?? 0) / 1_000));
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<NotesJob | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const updateField = (key: keyof typeof edits, value: string) => setEdits(previous => ({...previous, [key]: value}));
  const update = (changes: CaptureUpdate) => inboxApi.update(capture.id, changes);
  const metadata = () => ({...edits, tags: edits.tags.split(",").map(tag => tag.trim()).filter(Boolean).slice(0, 20)});
  const review = !capture.kept ? "Keep capture" : "Save edits";
  const generating = job?.state === "preparing" || job?.state === "downloading" || job?.state === "generating";

  useEffect(() => {
    let stopped = false;
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const status = await inboxApi.notesStatus(capture.id);
        if (!stopped) {
          setJob(status);
          if (status.state === "ready") {
            const updated = await inboxApi.detail(capture.id);
            if (!stopped) changed(updated);
          }
        }
      } catch {
        // A temporary status failure does not cancel the local job.
      } finally {
        pending = false;
      }
    };
    if (!job) void refresh();
    const timer = generating ? window.setInterval(refresh, 750) : undefined;
    return () => { stopped = true; window.clearInterval(timer); };
  }, [capture.id, generating, job === null]);

  async function generate() {
    setBusy(true);
    setError("");
    try {
      setJob(await inboxApi.notes(capture.id));
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function perform(task: () => Promise<CaptureDetail>, success: string) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      changed(await task());
      setMessage(success);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function discard() {
    if (!window.confirm("Permanently delete this capture and its notes?")) return;
    setBusy(true);
    try {
      await inboxApi.discard(capture.id);
      discarded();
    } catch (reason) {
      setError(String(reason));
      setBusy(false);
    }
  }

  async function finish() {
    try {
      await inboxApi.finish(capture.id);
      setMessage("Finishing this capture. Listening stays on.");
    } catch (reason) {
      setError(String(reason));
    }
  }

  function jumpToLine(id: string) {
    const line = document.getElementById(`line-${id}`);
    line?.focus({preventScroll: true});
    line?.scrollIntoView({block: "nearest"});
  }

  return <article className="panel capture-editor">
    <div className="section-heading">
      <div>
        <span className="eyebrow">{capture.source_name} · {clock.format(new Date(capture.started))}</span>
        <h2>{capture.title || capture.source_name}</h2>
      </div>
      <span className={`badge ${capture.ended ? "ended" : "live"}`}>{capture.ended ? capture.kept ? "Kept" : "To review" : "Capturing"}</span>
    </div>
    {error && <p className="error-text" role="alert">{error}</p>}
    {message && <p className="muted" role="status">{message}</p>}
    <div className="source-controls">
      <label>Title<input maxLength={200} value={edits.title} placeholder={capture.source_name} onChange={event => updateField("title", event.target.value)} /></label>
      <label>Collection<input maxLength={120} value={edits.collection} placeholder="e.g. Project launch" onChange={event => updateField("collection", event.target.value)} /></label>
      <label>Tags<input value={edits.tags} placeholder="e.g. planning, follow-up" onChange={event => updateField("tags", event.target.value)} /></label>
    </div>
    <label className="capture-textarea">Quick note<textarea rows={3} maxLength={20_000} value={edits.note} placeholder="Jot down what matters…" onChange={event => updateField("note", event.target.value)} /></label>
    <label className="capture-textarea">Your summary<textarea rows={3} maxLength={20_000} value={edits.summary} placeholder="Write or edit your own meeting summary…" onChange={event => updateField("summary", event.target.value)} /></label>
    <div className="capture-actions">
      <button className="primary-action" disabled={busy} onClick={() => perform(() => update({...metadata(), kept: true}), "Saved to Library.")}>{review}</button>
      {!capture.kept && <button className="secondary-action" disabled={busy} onClick={() => perform(() => update(metadata()), "Draft notes saved.")}>Save draft</button>}
      {!capture.ended && <button className="secondary-action" disabled={busy} onClick={finish}>Finish capture</button>}
      {capture.kept && <button className="secondary-action" disabled={busy} onClick={() => perform(() => update({pinned: !capture.pinned}), capture.pinned ? "Unpinned." : "Pinned.")}>{capture.pinned ? "Unpin" : "Pin"}</button>}
      <button className="secondary-action" disabled={busy || !capture.ended} onClick={discard}>{capture.kept ? "Delete" : "Discard"}</button>
    </div>
    {capture.ended && capture.lines.length > 0 && <details className="trim-capture">
      <summary>Trim transcript</summary>
      <div className="source-controls">
        <label>Start (seconds)<input type="number" min={0} step="0.1" value={trimStart} onChange={event => setTrimStart(event.target.value)} /></label>
        <label>End (seconds)<input type="number" min={0} step="0.1" value={trimEnd} onChange={event => setTrimEnd(event.target.value)} /></label>
      </div>
      <div className="capture-actions">
        <button className="secondary-action" disabled={busy || !trimEnd || Number(trimEnd) <= Number(trimStart)}
          onClick={() => perform(() => update({...metadata(), kept: true, trim_start: Math.round(Number(trimStart) * 1_000), trim_end: Math.round(Number(trimEnd) * 1_000)}), "Trim saved to Library.")}>Trim and keep</button>
        {capture.trim_start !== null && <button className="secondary-action" disabled={busy}
          onClick={() => perform(() => update({trim_start: null, trim_end: null}), "Original transcript view restored.")}>Reset trim</button>}
      </div>
      <p className="muted">Trim hides lines outside the selected range and excludes them from notes and export. Reset restores the full transcript.</p>
    </details>}
    {capture.kept && <section className="capture-notes">
      <h3><Icon name="sparkle" size={19} /> Meeting notes</h3>
      <p className="muted">Qwen 1.5B runs on this PC. The first generation downloads about 1.1 GB. Each citation jumps to its source line.</p>
      <div className="capture-actions">
        <button className="primary-action" disabled={busy || generating || !capture.ended || !capture.lines.length}
          onClick={generate}><Icon name="sparkle" size={16} /> {generating ? "Generating…" : "Generate notes"}</button>
        <a href={`/api/v1/captures/${capture.id}/export`}>Export Markdown</a>
        <a href={`/api/v1/captures/${capture.id}/export?markdown=false`}>Export text</a>
      </div>
      {job?.message && <div className={`notes-job ${job.state}`} role={job.state === "error" ? "alert" : "status"}>
        <span>{job.message}</span>
        {generating && (job.progress == null ? <progress aria-label="Notes progress" /> : <progress max={1} value={job.progress} aria-label="Notes progress" />)}
      </div>}
      {capture.generated?.summary && <div>
        <div className="notes-heading"><h4>Suggested summary</h4><small>{capture.generated.model ? `${capture.generated.model} · ${capture.generated.device}` : "Earlier extractive notes"}</small></div>
        <p className="generated-summary">{capture.generated.summary}</p>
        {capture.generated.summary_sources?.map(line => <button key={line.utterance_id} className="time-link"
          title={line.text} onClick={() => jumpToLine(line.utterance_id)}>{offset(line.start_ms)}</button>)}
        {!edits.summary && <button className="secondary-action" onClick={() => updateField("summary", capture.generated?.summary || "")}>Use as draft summary</button>}
      </div>}
      {capture.generated && (["highlights", "decisions", "action_items"] as const).map(key => <div key={key}>
        <h4>{key === "action_items" ? "Action items" : key === "decisions" ? "Decisions" : "Highlights"}</h4>
        {capture.generated?.[key].length ? <ul>{capture.generated[key].map(line => <li key={line.utterance_id}>
          <button className="time-link" onClick={() => jumpToLine(line.utterance_id)}>{offset(line.start_ms)}</button> {line.text}
        </li>)}</ul> : <p className="muted">None detected.</p>}
      </div>)}
    </section>}
    <h3 className="capture-transcript-title">Transcript</h3>
    <div className="review-transcript">
      {capture.lines.map(line => <p className={line.final ? "" : "muted"} id={`line-${line.utterance_id}`} tabIndex={-1} key={line.utterance_id}>
        <b>{offset(line.start_ms)}</b> {line.text}
      </p>)}
      {!capture.lines.length && <p className="muted">No transcript lines in this view.</p>}
    </div>
  </article>;
}

export default function CaptureWorkspace({token, revision, status, updateStatus}: {
  token: string; revision: number; status: ListeningStatus | null; updateStatus: (status: ListeningStatus) => void;
}) {
  const [kept, setKept] = useState(false);
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("");
  const [collection, setCollection] = useState("");
  const [date, setDate] = useState("");
  const [page, setPage] = useState(0);
  const [list, setList] = useState(initialList);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<CaptureDetail | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    const request = window.setTimeout(() => {
      const params = new URLSearchParams({kept: String(kept), q: search, source, collection, offset: String(page * 60)});
      if (date) {
        params.set("since", dayBoundary(date));
        params.set("before", dayBoundary(date, true));
      }
      inboxApi.list(params).then(result => {
        if (!stopped) setList(result);
      }).catch(reason => {
        if (!stopped) setError(String(reason));
      });
    }, 180);
    return () => { stopped = true; window.clearTimeout(request); };
  }, [kept, search, source, collection, date, page, revision, refresh, token]);

  useEffect(() => {
    if (!selected || !token) return;
    let stopped = false;
    const request = window.setTimeout(() => {
      inboxApi.detail(selected).then(capture => {
        if (!stopped) setDetail(capture);
      }).catch(reason => {
        if (!stopped) setError(String(reason));
      });
    }, 180);
    return () => { stopped = true; window.clearTimeout(request); };
  }, [selected, revision, token, refresh]);

  function showLibrary(next: boolean) {
    setKept(next);
    setSource("");
    setCollection("");
    setSelected(null);
    setDetail(null);
    setPage(0);
  }

  function changed(capture: CaptureDetail) {
    setDetail(previous => previous?.id === capture.id ? capture : previous);
    setRefresh(value => value + 1);
  }

  return <div className="capture-workspace">
    <section className="workspace-intro" aria-labelledby="workspace-title">
      <div>
        <span className="eyebrow"><Icon name="waveform" size={16} /> YOUR AUDIO WORKSPACE</span>
        <h2 id="workspace-title">Capture Inbox</h2>
        <p>Turn the speech you hear into searchable notes you can keep.</p>
      </div>
      <span className="local-chip"><Icon name="shield" size={19} /> On-device processing</span>
    </section>
    {status && <SoundSources token={token} status={status} update={updateStatus} />}
    <div className="inbox-layout">
      <section className="panel capture-library" aria-label="Capture list">
        <div className="mode-toggle" role="group" aria-label="Capture status">
          <button className={!kept ? "active" : ""} aria-pressed={!kept} onClick={() => showLibrary(false)}>Inbox</button>
          <button className={kept ? "active" : ""} aria-pressed={kept} onClick={() => showLibrary(true)}>Library</button>
        </div>
        <div className="source-controls inbox-filters">
          <label>Search<input type="search" value={search} placeholder="Titles, tags, transcript…" onChange={event => { setSearch(event.target.value); setPage(0); }} /></label>
          <label>Capture date<input type="date" value={date} onChange={event => { setDate(event.target.value); setPage(0); }} /></label>
          <label>Origin
            <select value={source} onChange={event => { setSource(event.target.value); setPage(0); }}>
              <option value="">All origins</option>
              {list.sources.map(app => <option key={app.id} value={app.id}>{app.name}</option>)}
            </select>
          </label>
          {kept && <label>Collection
            <select value={collection} onChange={event => { setCollection(event.target.value); setPage(0); }}>
              <option value="">All collections</option>
              {list.collections.map(value => <option key={value}>{value}</option>)}
            </select>
          </label>}
        </div>
        {error && <p role="alert" className="error-text">{error}</p>}
        {list.items.map((capture, index) => {
          const day = calendar.format(new Date(capture.started));
          const label = capture.pinned ? "Pinned" : day;
          const previous = list.items[index - 1];
          const showDay = !previous || label !== (previous.pinned ? "Pinned" : calendar.format(new Date(previous.started)));
          return <div key={capture.id}>
            {showDay && <h3 className="capture-day">{label}</h3>}
            <button className={`inbox-item ${selected === capture.id ? "active" : ""}`} aria-pressed={selected === capture.id}
              onClick={() => { setSelected(capture.id); setError(""); }}>
              <strong>{capture.title || capture.source_name}</strong>
              <span>{clock.format(new Date(capture.started))} · {capture.source_name}{!capture.ended ? " · Listening" : ""}</span>
              {capture.preview && <span className="inbox-preview">{capture.preview}</span>}
              {capture.tags.length > 0 && <span>{capture.tags.map(tag => `#${tag}`).join(" ")}</span>}
            </button>
          </div>;
        })}
        {!list.items.length && <p className="muted">{search || source || date || collection ? "No captures match these filters." : kept ? "Kept captures appear here." : "New speech captures appear here for review."}</p>}
        <div className="capture-actions">
          {page > 0 && <button className="secondary-action" onClick={() => setPage(page - 1)}>Previous</button>}
          {list.more && <button className="secondary-action" onClick={() => setPage(page + 1)}>Next</button>}
        </div>
      </section>
      {selected && detail?.id === selected
        ? <CaptureEditor key={detail.id} capture={detail} changed={changed}
          discarded={() => { setSelected(null); setDetail(null); setRefresh(value => value + 1); }} />
        : <section className="panel capture-placeholder">
          <span className="placeholder-icon"><Icon name="inbox" size={29} /></span>
          <h3>{selected ? "Loading capture…" : "Your transcript and notes"}</h3>
          {!selected && <p className="muted">Select a capture to review what was said, add notes, and decide what to keep.</p>}
        </section>}
    </div>
  </div>;
}
