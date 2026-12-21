// "Run it": start what a unit built, on this computer, from a copy of its code (a run's, before it is
// merged, or the merged work), and say what is happening, how long it takes and what to do next
// (console/backend/previews.py). On the project page it lists every copy that can run; on a batch
// page, only that run's.
import { useEffect, useState } from "react";
import { api, projectPath } from "../api";
import { useApi, useElapsed } from "../hooks";
import { Chip, ErrorNote, Explain, Note, when } from "./ui";

type Step = { name: string; command: string };
type Source = {
  source: string; run: string | null; status: string | null; label: string; dir: string;
  can_run: boolean; why_not: string; reason: string; how: string; steps: Step[]; command: string; expect: string;
};
export type Preview = {
  id: string; unit: string; unit_label: string; source: string; source_label: string; status: string;
  phase: string; url: string; port: number; started: number; ready: number | null; finished: number | null;
  problem: string; advice: string; stop_reason: string; expect: string; expect_max: number; wait_seconds: number; then: string;
  lines: string[]; auto: boolean; command: string; steps: Step[]; full_screen?: boolean; note?: string;
};
type UnitView = { unit: string; label: string; has_serve: boolean; sources: Source[]; preview: Preview | null };

const LABEL: Record<string, string> = {
  preparing: "Getting ready", starting: "Starting", running: "Running", stopped: "Stopped", failed: "Stopped with a problem",
};
const TONE: Record<string, string> = { preparing: "info", starting: "info", running: "good", stopped: "muted", failed: "bad" };
const LIVE = ["preparing", "starting", "running"];

const cap = (t: string) => (t ? t[0].toUpperCase() + t.slice(1) : "");

function what(s: Source) {
  const steps = s.steps.map((x) => x.command);
  return [...steps, s.command.replace("{port}", "<port>")].join(", then ");
}

export function RunApp({ project, unit, run, title, intro }: {
  project: string;
  /** Only this unit (by name). */
  unit?: string;
  /** Only this run's copy of the code (a batch page). */
  run?: string;
  title?: string;
  intro?: string;
}) {
  const path = `${projectPath(project)}/previews`;
  const [fast, setFast] = useState(false);
  const { data, error, reload } = useApi<any>(path, fast ? 1200 : 5000);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const units: UnitView[] = (data?.units || []).filter((u: UnitView) => !unit || u.unit === unit);
  const preparing = units.some((u) => u.preview && ["preparing", "starting"].includes(u.preview.status));
  useEffect(() => setFast(preparing), [preparing]);

  const act = (key: string, call: Promise<any>) => {
    setBusy(key);
    setErr(null);
    setFast(true);
    call.then(reload).catch((e) => setErr(e.message)).finally(() => setBusy(null));
  };
  const start = (u: string, source: string) => act(`start-${u}-${source}`, api.post(path, { unit: u, source }));
  const stop = (id: string) => act(`stop-${id}`, api.post(`/api/previews/${id}/stop`));
  const restart = (id: string) => act(`restart-${id}`, api.post(`/api/previews/${id}/restart`));

  if (error) return <ErrorNote error={`What can run could not be worked out: ${error}`} />;
  if (!data) return null;

  const shown = units
    .map((u) => ({ ...u, sources: run ? u.sources.filter((s) => s.source === run) : u.sources }))
    // On a batch page, say nothing about a unit the console cannot start (the page explains how to try it).
    .filter((u) => !run || u.sources.some((s) => s.can_run) || (u.preview && u.preview.source === run));
  if (run && shown.length === 0) return null;

  return (
    <div className={run ? "run-app" : "card run-app"}>
      <h2 style={run ? { fontSize: "1.05rem" } : undefined}>{title || "Run it on this computer"}</h2>
      <p className="card-sub">
        {intro ||
          "Start what this project built and open it in your browser. It runs from the copy of the code you choose " +
            "(a run's, before it is merged, or the merged work); nothing in the code changes."}
      </p>
      {shown.map((u) => (
        <UnitBlock key={u.unit} u={u} many={shown.length > 1} run={run} busy={busy} example={data.example}
          onStart={(s) => start(u.unit, s)} onStop={stop} onRestart={restart} />
      ))}
      {shown.length === 0 && <div className="small muted">This project has no units yet.</div>}
      <ErrorNote error={err} />
      {!run && data.settings?.auto_start && (
        <p className="small muted" style={{ marginTop: 8 }}>
          When a build started here pauses for your review or finishes, the app it built starts by itself, so you can try
          it before you approve or merge (<code>previews.auto_start</code> in <code>config/factory.yaml</code>).
        </p>
      )}
    </div>
  );
}

function UnitBlock({ u, many, run, busy, example, onStart, onStop, onRestart }: {
  u: UnitView; many: boolean; run?: string; busy: string | null; example: string;
  onStart: (source: string) => void; onStop: (id: string) => void; onRestart: (id: string) => void;
}) {
  const p = u.preview && (!run || u.preview.source === run || LIVE.includes(u.preview.status)) ? u.preview : null;
  const live = p && LIVE.includes(p.status);
  const runnable = u.sources.filter((s) => s.can_run);
  const blocked = u.sources.filter((s) => !s.can_run);
  const notAnApp = blocked.some((s) => s.reason === "not_an_app") && runnable.length === 0;
  const noCode = u.sources.length > 0 && blocked.length === u.sources.length && !notAnApp;
  return (
    <div className="run-unit">
      {many && <div className="run-unit-name"><b>{u.label}</b></div>}
      {p && <PreviewStatus p={p} busy={busy} onStop={onStop} onRestart={onRestart} />}

      {u.sources.length === 0 && (
        <div className="small muted">
          Nothing to run yet: the project's repository does not exist, and no run has left a copy of the code to try.
        </div>
      )}
      {notAnApp && (
        <Note tone="muted">
          {blocked.find((s) => s.reason === "not_an_app")!.why_not}
          <pre style={{ marginTop: 8 }}>{example}</pre>
        </Note>
      )}
      {noCode && <div className="small muted">{blocked[0].why_not}</div>}
      {!notAnApp && runnable.length > 0 && (
        <div className="stack" style={{ marginTop: p ? 10 : 0 }}>
          {runnable.map((s, i) => {
            // Its own buttons (Restart, Try again) cover the copy that is running or has just failed.
            if (p && p.source === s.source && (live || p.status === "failed")) return null;
            const label = live ? (run ? "Run this run's copy instead" : "Run this one instead") : "Run it";
            return (
              <div className="spread run-source" key={s.source}>
                <div style={{ minWidth: 0 }}>
                  {!run && <div><b>From {s.label}</b></div>}
                  <div className="small muted">
                    It runs <code>{what(s)}</code> in <code style={{ wordBreak: "break-all" }}>{s.dir}</code>.
                  </div>
                  <div className="small muted">
                    {cap(s.how)}. <b>How long:</b> {s.expect}.
                    {live && " It stops the one running now."}
                  </div>
                </div>
                <button className={`btn ${i === 0 && !live ? "btn-primary" : ""}`} disabled={!!busy}
                  onClick={() => onStart(s.source)}>
                  {busy === `start-${u.unit}-${s.source}` ? "Starting..." : label}
                </button>
              </div>
            );
          })}
        </div>
      )}
      {!notAnApp && !noCode && blocked.map((s) => (
        <div className="small muted" key={s.source} style={{ marginTop: 6 }}>
          From {s.label}: {s.why_not}
        </div>
      ))}
    </div>
  );
}

export function PreviewStatus({ p, busy, onStop, onRestart, restartLabel }: {
  p: Preview; busy: string | null; onStop: (id: string) => void; onRestart: (id: string) => void;
  restartLabel?: string;
}) {
  const elapsed = useElapsed(p.started, p.ready || p.finished);
  const getting = p.status === "preparing" || p.status === "starting";
  const seconds = Math.round((p.ready || p.finished || Date.now() / 1000) - p.started);
  const slow = getting && p.expect_max && seconds > p.expect_max;
  return (
    <div className={`run-status tone-border-${TONE[p.status] || "muted"}`}>
      <div className="spread">
        <div className="progress-line">
          {getting && <div className="spinner" />}
          <Chip tone={TONE[p.status]}>{LABEL[p.status] || p.status}</Chip>
          {p.status === "running" ? (
            <span>
              at <a href={p.url} target="_blank" rel="noreferrer"><b>{p.url}</b></a>
            </span>
          ) : getting ? (
            <span>{p.phase}</span>
          ) : null}
        </div>
        <span className="small muted">{getting ? `${elapsed} so far` : ""}</span>
      </div>
      <div className="small muted" style={{ marginTop: 4 }}>
        From {p.source_label}{p.auto ? ", started by itself when the run stopped" : ""}.
        {p.status === "stopped" && p.finished && ` Stopped ${when(new Date(p.finished * 1000).toISOString())}: ${p.stop_reason}.`}
      </div>
      {getting && (
        <div className="small" style={{ marginTop: 4 }}>
          <b>How long:</b> {p.expect}.
        </div>
      )}
      {slow && (
        <div className="small" style={{ color: "var(--warn)" }}>
          This is taking longer than usual. You do not need to do anything: it gives up by itself if the app has not
          answered {p.wait_seconds} seconds after it starts, and then says why.
        </div>
      )}
      {p.status === "failed" && (
        <Note tone="bad">
          <b>{p.problem}</b> {p.advice}
        </Note>
      )}
      {p.status !== "failed" && p.then && (
        <div className="small muted" style={{ marginTop: 4 }}>
          <b>{getting ? "Then:" : "Note:"}</b> {p.then}
        </div>
      )}
      <div className="row" style={{ marginTop: 8 }}>
        {p.status === "running" && (
          <a className="btn btn-primary" href={p.url} target="_blank" rel="noreferrer">Open it</a>
        )}
        {(p.status === "running" || p.status === "failed") && (
          <button className="btn" disabled={!!busy} onClick={() => onRestart(p.id)}>
            {busy === `restart-${p.id}` ? "Starting..." : p.status === "failed" ? "Try again" : restartLabel || "Restart"}
          </button>
        )}
        {LIVE.includes(p.status) && (
          <button className="btn" disabled={!!busy} onClick={() => onStop(p.id)}>
            {busy === `stop-${p.id}` ? "Stopping..." : "Stop"}
          </button>
        )}
      </div>
      {p.status === "failed" ? (
        <div className="log" style={{ marginTop: 8, maxHeight: 240 }}>
          {p.lines.slice(-20).map((l, i) => <div key={i}>{l || " "}</div>)}
        </div>
      ) : (
        p.lines.length > 0 && (
          <Explain title="Its output">
            <div className="log" style={{ maxHeight: 240 }}>
              {p.lines.slice(-40).map((l, i) => <div key={i}>{l || " "}</div>)}
            </div>
          </Explain>
        )
      )}
    </div>
  );
}
