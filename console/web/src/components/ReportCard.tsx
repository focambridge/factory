// The PDF report card of a run: open it, or make it again.
import { useState } from "react";
import { api, enc, projectPath } from "../api";
import { JobPanel } from "./JobPanel";
import { ErrorNote, when } from "./ui";

export function reportUrl(project: string, run: any): string | null {
  const file = run?.report?.pdf?.split("/").pop();
  return file ? `${projectPath(project)}/reports/${enc(file)}` : null;
}

/** A link for tables: "PDF" when the run has a report card. */
export function ReportLink({ project, run }: { project: string; run: any }) {
  const url = reportUrl(project, run);
  return url ? <a href={url} target="_blank" rel="noreferrer">Report card</a> : <span className="muted">-</span>;
}

/** The report card of the latest run, with a button to make it again. */
export function ReportCard({ project, run, onMade }: { project: string; run: any; onMade: () => void }) {
  const [job, setJob] = useState<string | null>(null);
  const [claude, setClaude] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  if (!run) return null;
  const url = reportUrl(project, run);
  const make = () =>
    api.post(`${projectPath(project)}/reports`, { run_id: run.run_id, claude })
      .then((j) => { setErr(null); setJob(j.id); }).catch((e) => setErr(e.message));
  return (
    <div className="card">
      <h2>Report card</h2>
      <p className="card-sub">
        A PDF for this run: what the project is and how to use it, every ticket in plain English (why it was written,
        what it adds, how it is proven, its tests and coding rules), how the code works with a diagram, and the run's
        details. It is made whenever a run stops.
      </p>
      {job ? (
        <JobPanel jobId={job} hint="Claude is reading the code to explain it. This usually takes one to three minutes."
          onDone={() => { setJob(null); onMade(); }} />
      ) : (
        <>
          {url ? (
            <div className="row" style={{ marginBottom: 8 }}>
              <a className="btn btn-primary" href={url} target="_blank" rel="noreferrer">Open the report card (PDF)</a>
              <span className="small muted">
                Made {when(run.report.made)}. {run.report.narrative}
              </span>
            </div>
          ) : (
            <p className="small muted">This run has no report card yet.</p>
          )}
          <div className="row">
            <button className="btn" onClick={make}>{url ? "Make it again" : "Make the report card"}</button>
            <label className="small row" style={{ gap: 6 }}>
              <input type="checkbox" checked={claude} onChange={(e) => setClaude(e.target.checked)} />
              Let Claude read the code for How to use, How it works and the diagram (what it wrote before is
              reused while the code is unchanged)
            </label>
          </div>
          <ErrorNote error={err} />
        </>
      )}
    </div>
  );
}
