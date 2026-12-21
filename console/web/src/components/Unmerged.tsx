import { useState } from "react";
import { Link } from "react-router-dom";
import { api, projectPath } from "../api";
import { Job } from "../hooks";
import { JobPanel } from "./JobPanel";
import { ErrorNote, Note } from "./ui";

/** Work built earlier in the project that is not merged yet. A new build starts from main, so it would be
 *  built without that work, and the two branches clash when the second one is merged. Shown in place of the
 *  build button, with what to do: merge it first, set it aside (you will not merge it), or build anyway. */
export function UnmergedWarning({ project, items, base, action, onAnyway, onChanged }: {
  project: string; items: any[]; base: string; action: string; onAnyway: () => void; onChanged: () => void;
}) {
  return (
    <Note tone="warn">
      <b>Merge the earlier work first.</b>{" "}
      Work built earlier in this project is not in main yet, and a
      new build starts from main, so this batch would be built without it. Its tickets could then fail for want of
      that code, and the two branches would change the same files apart, so whichever you merge second can clash.
      <ul className="clean" style={{ margin: "10px 0" }}>
        {items.map((x) => <Item key={x.run_id} project={project} x={x} base={base} onChanged={onChanged} />)}
      </ul>
      <div className="small" style={{ marginBottom: 8 }}>
        Merge it, then come back here and build. If you will not merge it, press <i>Won't merge it</i>: it stops
        counting, its branch stays in the repository, and you can undo it on its batch page.
      </div>
      <button className="btn" onClick={onAnyway}>{action} anyway, without it</button>
    </Note>
  );
}

function Item({ project, x, base, onChanged }: { project: string; x: any; base: string; onChanged: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const page = `${base}/u/${encodeURIComponent(x.unit_name || x.unit)}/b/${encodeURIComponent(x.batch)}`;
  const name = x.same_batch ? "This batch's last run" : `${x.unit_name || x.unit} / ${x.batch}`;
  const shown = x.tickets.slice(0, 8).join(", ") + (x.tickets.length > 8 ? ` and ${x.tickets.length - 8} more` : "");
  const setAside = () =>
    api.post(`${projectPath(project)}/runs/${encodeURIComponent(x.run_id)}/set-aside`, { on: true })
      .then(onChanged).catch((e) => setErr(e.message));
  return (
    <li style={{ marginBottom: 10 }}>
      <b>{name}</b>: {x.what}. {x.tickets.length} ticket{x.tickets.length === 1 ? "" : "s"} ({shown}), on{" "}
      <code>{x.branch}</code>.
      <div className="row" style={{ marginTop: 6 }}>
        {x.status === "paused" ? (
          <Link className="btn btn-primary btn-sm" to={page}>Open it to review it</Link>
        ) : (
          <Link className="btn btn-primary btn-sm" to={page}>Open it to look at it</Link>
        )}
        {(x.status === "completed" || x.status === "failed") && (
          <MergeNow project={project} branch={x.branch} label={x.status === "failed" ? "Merge the built part now" : "Merge it now"} onDone={onChanged} />
        )}
        {x.status !== "running" && <button className="btn btn-sm" onClick={setAside}>Won't merge it</button>}
      </div>
      <ErrorNote error={err} />
    </li>
  );
}

function MergeNow({ project, branch, label, onDone }: { project: string; branch: string; label: string; onDone: () => void }) {
  const [job, setJob] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (job) return <JobPanel jobId={job} onDone={(_j: Job) => onDone()} />;
  return (
    <>
      <button className="btn btn-good btn-sm"
        onClick={() => api.post(`${projectPath(project)}/merge`, { branch }).then((j) => setJob(j.id)).catch((e) => setErr(e.message))}>
        {label}
      </button>
      <ErrorNote error={err} />
    </>
  );
}

/** On the batch page of a run you set aside: say so, and let it count again. */
export function SetAsideNote({ project, run, onChanged }: { project: string; run: any; onChanged: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const undo = () =>
    api.post(`${projectPath(project)}/runs/${encodeURIComponent(run.run_id)}/set-aside`, { on: false })
      .then(onChanged).catch((e) => setErr(e.message));
  return (
    <Note tone="info">
      You set this batch's last run ({run.run_id}) aside, as work you will not merge, so it no longer counts. Its
      branch <code>{run.branch}</code> is still in the repository. Building the batch again starts from main.{" "}
      <button className="btn btn-sm" onClick={undo}>Count it again</button>
      <ErrorNote error={err} />
    </Note>
  );
}
