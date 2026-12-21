// DEMO READY: on by default. A project made to be shown live on this Mac in Safari: no passwords, PINs or codes,
// one-click sign-in, a short self-explaining flow, demo data, a small project. Off: a full project, as described.
import { useState } from "react";
import { api, projectPath } from "../api";
import { useApi } from "../hooks";

const FALLBACK_RULES = [
  "No passwords, PINs or codes",
  "One-click sign-in: pick a demo person from a list",
  "A short, obvious user flow with one clear next button",
  "Demo data from the start, and a Reset demo button",
  "Every action is recorded: other people's views and the reports show it at once",
  "Every screen says what it is for and what to do",
  "A small project that runs on this Mac with one command and works in Safari",
];

export function useDemoRules(): string[] {
  const { data: config } = useApi<any>("/api/config");
  return config?.demo_ready?.rules || FALLBACK_RULES;
}

/** The big switch. Pressed (green) is on. */
export function DemoReadySwitch({ on, onChange, busy = false }: { on: boolean; onChange: (on: boolean) => void; busy?: boolean }) {
  return (
    <button type="button" className={`demo-switch ${on ? "demo-switch--on" : ""}`} aria-pressed={on} disabled={busy}
      onClick={() => onChange(!on)}
      title={on ? "DEMO READY is on: click to switch it off for a full project" : "DEMO READY is off: click to switch it on"}>
      <span className="demo-switch__knob" aria-hidden />
      <span className="demo-switch__text">DEMO READY</span>
      <span className="demo-switch__state">{busy ? "..." : on ? "ON" : "OFF"}</span>
    </button>
  );
}

export function DemoReadyBadge({ on }: { on: boolean }) {
  return on ? <span className="chip demo-chip">DEMO READY</span> : <span className="chip tone-muted">Full project</span>;
}

/** What the setting means, in a sentence and (when on) the rules. */
export function DemoReadyMeaning({ on, compact = false }: { on: boolean; compact?: boolean }) {
  const rules = useDemoRules();
  if (!on)
    return (
      <p className="small muted" style={{ margin: "6px 0 0" }}>
        Off: a full project. Claude follows your description alone, so sign-in with passwords, more steps and more
        complex flows are allowed. Switch it on to make the project ready to demo on this Mac in Safari.
      </p>
    );
  return (
    <div className="small" style={{ marginTop: 6 }}>
      <span className="muted">On: Claude plans and builds it to be shown live on this Mac in Safari.</span>
      {!compact && (
        <ul className="clean demo-rules">
          {rules.map((r) => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  );
}

/** The switch for an existing project: saves at once, and says what changes. */
export function ProjectDemoReady({ project, on, onChanged }: { project: string; on: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const change = (next: boolean) => {
    setBusy(true);
    setErr(null);
    api.post(`${projectPath(project)}/demo-ready`, { on: next })
      .then(() => onChanged())
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <div className="demo-box">
      <DemoReadySwitch on={on} onChange={change} busy={busy} />
      <div className="small muted" style={{ marginTop: 4, maxWidth: 300 }}>
        {on ? "New batches and builds keep it simple, password-free and ready to show in Safari."
          : "New batches and builds follow the description alone."} What is already built stays as it is.
      </div>
      {err && <div className="small" style={{ color: "var(--bad)" }}>{err}</div>}
    </div>
  );
}
