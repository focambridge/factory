// The demo check of a run (core/demo_check.py): the app opened in Safari's engine and taken through its demo
// steps, with a screenshot of each step. Says what was found, and offers to check again.
import { useState } from "react";
import { api, projectFileUrl, projectPath } from "../api";
import { JobPanel } from "./JobPanel";
import { Chip, ErrorNote, Explain, when } from "./ui";

const STEP: Record<string, [string, string]> = {
  pass: ["Passed", "good"], problem: ["Problem", "warn"], fail: ["Failed", "bad"], "not reached": ["Not reached", "muted"],
};

export function DemoCheck({ project, run, demoReady, onDone }: {
  project: string; run: any; demoReady: boolean; onDone: () => void;
}) {
  const [job, setJob] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!run || run.status !== "completed") return null;
  // A run from before the check existed (or with DEMO READY switched on later) has no result yet.
  const r = run.demo_check || (demoReady ? { status: "not_yet", steps: [] } : null);
  if (!r || r.status === "not_an_app") return null;
  const browser = r.browser || "WebKit (Safari's engine)";
  const steps: any[] = r.steps || [];
  const passed = steps.filter((s) => s.status === "pass").length;
  const again = () =>
    api.post(`${projectPath(project)}/demo-check`, { run_id: run.run_id })
      .then((j) => { setErr(null); setJob(j.id); }).catch((e) => setErr(e.message));
  return (
    <div className={`card ${r.status === "fail" ? "tone-border-bad" : ""}`} style={r.status === "fail" ? { borderLeftWidth: 4 } : undefined}>
      <div className="spread">
        <h2 style={{ margin: 0 }}>Demo check in {browser}</h2>
        {r.status === "pass" ? <Chip tone="good">Passed</Chip> : r.status === "fail" ? <Chip tone="bad">Found problems</Chip>
          : <Chip tone="muted">{r.status === "not_yet" ? "Not checked yet" : "Not checked"}</Chip>}
      </div>
      {r.status !== "not_yet" && <p className="card-sub" style={{ marginTop: 6 }}>
        When the run finished, the factory started the app and went through its demo steps
        ({r.steps_file ? "demo-steps.yaml" : "no demo-steps.yaml yet, so just the first screen"}), as you would in
        Safari{r.at ? `, ${when(r.at)}` : ""}.
      </p>}
      {job ? (
        <JobPanel jobId={job} onDone={() => { setJob(null); onDone(); }} />
      ) : (
        <>
          {r.status === "pass" && <p>All {steps.length} step{steps.length === 1 ? "" : "s"} went through with no errors.</p>}
          {r.status === "fail" && (
            <>
              <p><b>{passed} of {steps.length} steps went through cleanly.</b> Look at these before you demo it:</p>
              <ul className="clean small">
                {[...steps.filter((s) => s.error).map((s) => `Step ${s.n} (${s.say}): ${s.error}`), ...(r.problems || [])]
                  .slice(0, 10).map((line: string) => <li key={line}>{line}</li>)}
              </ul>
            </>
          )}
          {(r.status === "skipped" || r.status === "error") && <p className="small">{r.reason}</p>}
          {r.status === "not_yet" && (
            <p className="small">This run finished before the demo check was there, so it has not been checked yet.
              Press Check it now: the factory starts this run's app and goes through its demo steps.</p>
          )}
          {steps.some((s) => s.screenshot) && (
            <div className="demo-shots">
              {steps.map((s) => {
                const [label, tone] = STEP[s.status] || [s.status, "muted"];
                const src = s.screenshot ? projectFileUrl(project, `${r.folder}/${s.screenshot}`) : null;
                return (
                  <figure key={s.n} className="demo-shot">
                    {src ? <a href={src} target="_blank" rel="noreferrer"><img src={src} alt={`Step ${s.n}: ${s.say}`} loading="lazy" /></a>
                      : <div className="demo-shot__none">no screenshot</div>}
                    <figcaption><Chip tone={tone as any}>{label}</Chip> <b>{s.n}.</b> {s.say}</figcaption>
                  </figure>
                );
              })}
            </div>
          )}
          <div className="row" style={{ marginTop: 10 }}>
            <button className={r.status === "not_yet" ? "btn btn-primary" : "btn"} onClick={again}>
              {r.status === "not_yet" ? "Check it now" : "Check it again"}
            </button>
            <span className="small muted">Usually under a minute. The report card is made again with the result.</span>
          </div>
          <ErrorNote error={err} />
          <Explain title="What does the demo check do?">
            It builds the app from this run's copy of the code, starts it, opens it in {browser} and does each step of
            the unit's <code>demo-steps.yaml</code> (the README's "Demo in 2 minutes", written so the factory can
            follow it), taking a screenshot after each. JavaScript errors, files missing from the build and blank
            screens count as problems. It never stops a run; it is there so you see a problem before your audience
            does. Turn it off, or choose another browser, under <code>demo_check</code> in <code>config/factory.yaml</code>.
          </Explain>
        </>
      )}
    </div>
  );
}
