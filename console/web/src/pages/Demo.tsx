import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, projectPath } from "../api";
import { useApi } from "../hooks";
import { Preview, PreviewStatus } from "../components/RunApp";
import { ErrorNote, Loading, Note, ProjectCrumbs, ProjectDot } from "../components/ui";

/** One-click demo: the merged work, rebuilt, with fresh demo data, full screen in Safari; the steps beside it. */
export function DemoPage() {
  const { project = "" } = useParams();
  const path = `${projectPath(project)}/demo`;
  const [unit, setUnit] = useState("");
  const [polling, setPolling] = useState(false);
  const { data: d, error, reload } = useApi<any>(unit ? `${path}?unit=${encodeURIComponent(unit)}` : path, polling ? 1500 : 0);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<Record<number, boolean>>({});
  const p: Preview | null = d?.preview || null;
  const live = !!p && ["preparing", "starting", "running"].includes(p.status);

  useEffect(() => { setPolling(!!p && ["preparing", "starting"].includes(p.status)); }, [p?.status]);

  const act = (what: string, call: Promise<any>) => {
    setBusy(what); setErr(null);
    call.then(() => { setPolling(true); reload(); }).catch((e) => setErr(e.message)).finally(() => setBusy(null));
  };
  const start = () => { setDone({}); act("start", api.post(path, { unit: d?.unit })); };
  const stop = (id: string) => act(`stop-${id}`, api.post(`/api/previews/${id}/stop`));
  const open = () => act("open", api.post(`${path}/open`));

  const base = `/p/${encodeURIComponent(project)}`;
  const head = (
    <>
      <ProjectCrumbs project={project} items={[["Demo", null]]} />
      <div className="page-head">
        <div>
          <h1 className="row" style={{ gap: 10 }}><ProjectDot name={project} />Demo {project}</h1>
          <p>
            One button: a fresh copy of what is merged, built, started with fresh demo data and opened full screen in{" "}
            {d?.browser || "Safari"}. The demo steps are on this page, so you can follow them as you present.
          </p>
        </div>
      </div>
    </>
  );
  if (error) return <div>{head}<ErrorNote error={error} /></div>;
  if (!d) return <div>{head}<Loading /></div>;

  const steps = d.steps;
  const runnable = (d.units || []).filter((u: any) => u.can_run);
  return (
    <div>
      {head}
      {!d.can_demo ? (
        <div className="card">
          <h2>Nothing to demo yet</h2>
          <Note tone="warn">{d.why_not}</Note>
          <Link className="btn btn-primary" to={base}>Go to the project</Link>
        </div>
      ) : (
        <div className="demo-grid">
          <div className="card">
            <h2>{live ? (p!.status === "running" ? "The demo is running" : "Getting the demo ready") : "Start the demo"}</h2>
            {runnable.length > 1 && (
              <label className="small" style={{ display: "block", marginBottom: 8 }}>
                Part to demo{" "}
                <select value={d.unit} onChange={(e) => setUnit(e.target.value)} disabled={live}>
                  {runnable.map((u: any) => <option key={u.unit} value={u.unit}>{u.label}{u.has_steps ? " (has demo steps)" : ""}</option>)}
                </select>
              </label>
            )}
            {!live && (
              <>
                <ol className="clean small">
                  <li>Makes a fresh copy of what is merged into {d.base_branch}: data saved in earlier demos is gone.</li>
                  <li>Builds the app and starts it on a new web address, so the browser holds no old data either.</li>
                  <li>Opens it in a new {d.browser} window, full screen.</li>
                </ol>
                <p className="small"><b>How long:</b> {d.expect}. <b>Then:</b> {d.browser} opens by itself; this page shows the address and the steps.</p>
                <button className="btn btn-primary" disabled={!!busy} onClick={start}>
                  {busy === "start" ? "Starting..." : "Start the demo"}
                </button>
              </>
            )}
            {p && (
              <div style={{ marginTop: live ? 0 : 12 }}>
                <PreviewStatus p={p} busy={busy} onStop={stop} onRestart={start} restartLabel="Start again with fresh data" />
                {p.note && <Note tone="info">{p.note}</Note>}
                {p.status === "running" && (
                  <div className="row" style={{ marginTop: 8 }}>
                    <button className="btn btn-good" disabled={!!busy} onClick={open}>
                      {busy === "open" ? "Opening..." : `Open in ${d.browser}, full screen`}
                    </button>
                  </div>
                )}
              </div>
            )}
            <ErrorNote error={err} />
          </div>

          <div className="card">
            <div className="spread">
              <h2>Demo steps</h2>
              {steps?.steps?.length > 0 && Object.values(done).some(Boolean) && (
                <button className="btn btn-sm" onClick={() => setDone({})}>Untick all</button>
              )}
            </div>
            {steps?.steps?.length > 0 ? (
              <>
                <p className="card-sub">From {steps.source}, as merged. Tick each step as you go.</p>
                <ol className="demo-steps">
                  {steps.steps.map((s: any) => (
                    <li key={s.n} className={done[s.n] ? "done" : ""} onClick={() => setDone({ ...done, [s.n]: !done[s.n] })}>
                      <input type="checkbox" checked={!!done[s.n]} readOnly />
                      <div>
                        {s.say && <div><b>{s.say}</b></div>}
                        {s.do && <div className="small">{s.do}</div>}
                        {s.expect.length > 0 && <div className="small muted">You should see: {s.expect.join("; ")}</div>}
                      </div>
                    </li>
                  ))}
                </ol>
                {steps.problems?.length > 0 && (
                  <Note tone="warn">The steps file has problems, so some steps may be missing: {steps.problems.join("; ")}.</Note>
                )}
              </>
            ) : steps?.readme ? (
              <>
                <p className="card-sub">From the "Demo in 2 minutes" section of {steps.source}.</p>
                <div className="demo-readme">{steps.readme}</div>
              </>
            ) : (
              <p className="card-sub">
                This project has no demo steps yet. DEMO READY projects get a demo-steps.yaml from the planner; for this one,
                add the steps to a "Demo in 2 minutes" section of its README, or ask for them in the next batch.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
