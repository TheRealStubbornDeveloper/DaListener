import type { ListeningStatus } from "./inboxTypes";

const paths = {
  inbox: "M4 4h16l2 10v5a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-5L4 4Zm-2 10h6l2 3h4l2-3h6",
  media: "M3 5h18v14H3z M10 9l5 3-5 3z",
  power: "M12 2v9m5-6a8 8 0 1 1-10 0",
  pause: "M9 5H7v14h2z M17 5h-2v14h2z",
  play: "M8 5v14l12-7z",
  waveform: "M3 10v4m4-7v10m5-14v18m5-14v10m4-7v4",
  shield: "M12 22s7-3 7-10V5l-7-3-7 3v7c0 7 7 10 7 10Zm-3-10 2 2 4-4",
  sparkle: "M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5L12 2Z",
  sliders: "M4 6h6m4 0h6M4 12h10m4 0h2M4 18h2m4 0h10 M10 4v4m4 2v4m-8 2v4",
} as const;

export function Icon({name, size = 20}: {name: keyof typeof paths; size?: number}) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={paths[name]} />
  </svg>;
}

export function captureActivity(status?: ListeningStatus | null) {
  if (!status?.settings.enabled) return {state: "paused", label: "Listening paused"};
  if (status.transcribing) return {state: "recording", label: "Recording speech"};
  if (status.audible) return {state: "playing", label: "Audio detected"};
  return {state: "waiting", label: "Listening"};
}

export function ActivityChip({status}: {status?: ListeningStatus | null}) {
  const activity = captureActivity(status);
  return <span className={`activity-chip ${activity.state}`} role="status">
    <img src={`/icons/${activity.state}.png`} alt="" width={23} height={23} /> {activity.label}
  </span>;
}
