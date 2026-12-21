// The "next step" banner at the top of the project and draft pages. The backend works out the
// step (console/backend/nextstep.py): what is happening now, how long it takes, and what to do
// next and how. Every page follows that rule (console/README.md).
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { Job } from "../hooks";
import { JobPanel } from "./JobPanel";
import { ErrorNote, Markdown } from "./ui";

export type StepAction = {
  label: string;
  link?: string;
  /** An address to open in a new tab, such as an app running on this computer. */
  href?: string;
  method?: string;
  path?: string;
  body?: any;
  confirm?: string;
  disabled?: boolean;
  help?: string;
  primary?: boolean;
};

export type Step = {
  title: string;
  text: string;
  tone: string;
  expect?: string;
  actions: StepAction[];
  job?: string | null;
  chip?: string;
  /** Problems to show in the banner, in plain words. */
  items?: string[];
};

const HEADING: Record<string, string> = { info: "Next step", warn: "Next step", bad: "Needs your attention", good: "Done" };

/** Where a finished job should take the person, if anywhere. */
export function jobTarget(j: Job): string | null {
  return j.result?.navigate || (j.result?.draft_id ? `/drafts/${encodeURIComponent(j.result.draft_id)}` : null);
}

export function NextStep({ step, onChanged, onJob, job: pageJob, onJobDone }: {
  step?: Step | null;
  /** Something changed (an action finished): reload the page's data. */
  onChanged: () => void;
  /** An action started a background job: the page follows it (else the banner does). */
  onJob?: (id: string) => void;
  /** A job the page is following (e.g. a revision): the banner shows its progress. */
  job?: string | null;
  /** The page's job finished. */
  onJobDone?: (j: Job) => void;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [busy, setBusy] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!step && !pageJob) return null;
  const following = pageJob || job || step?.job;

  const run = (a: StepAction) => {
    if (a.link) {
      navigate(a.link);
      return;
    }
    if (!a.path || (a.confirm && !window.confirm(a.confirm))) return;
    setBusy(a.label);
    setErr(null);
    const method = (a.method || "POST").toUpperCase();
    const call = method === "DELETE" ? api.del(a.path) : method === "PUT" ? api.put(a.path, a.body || {}) : api.post(a.path, a.body || {});
    call
      .then((res: any) => {
        if (res && res.id && res.kind && res.status) {
          if (onJob) onJob(res.id);
          else setJob(res.id);
        } else if (res?.navigate) {
          navigate(res.navigate);
        } else if (method === "DELETE") {
          navigate("/");
        } else {
          onChanged();
        }
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };

  const done = (j: Job) => {
    setJob(null);
    if (onJobDone) return onJobDone(j);
    const target = jobTarget(j);
    if (j.status === "succeeded" && target && target !== location.pathname) navigate(target);
    else onChanged();
  };
  const s: Step = step || { title: "", text: "", tone: "info", actions: [] };

  return (
    <div className={`card next-step tone-border-${following ? "info" : s.tone}`} role="status">
      <div className="small next-step-label">{following ? "Happening now" : HEADING[s.tone] || "Next step"}</div>
      {!following && s.title && <h2 style={{ margin: "2px 0 6px" }}>{s.title}</h2>}
      {following ? (
        <JobPanel jobId={following} onDone={done} />
      ) : (
        <>
          {s.text && <Markdown text={s.text} />}
          {s.items && s.items.length > 0 && (
            <ul className="small next-step-items">
              {s.items.map((x) => <li key={x}>{x}</li>)}
            </ul>
          )}
          {s.expect && (
            <div className="small" style={{ marginTop: 4 }}>
              <b>How long:</b> {s.expect}.
            </div>
          )}
          {s.actions.length > 0 && (
            <div className="row" style={{ marginTop: 12 }}>
              {s.actions.map((a) =>
                a.href ? (
                  <a key={a.label} className={`btn ${a.primary ? "btn-primary" : ""}`} href={a.href}
                    target="_blank" rel="noreferrer">
                    {a.label}
                  </a>
                ) : a.link && !a.disabled ? (
                  <Link key={a.label} className={`btn ${a.primary !== false ? "btn-primary" : ""}`} to={a.link}>
                    {a.label}
                  </Link>
                ) : (
                  <button key={a.label} className={`btn ${a.primary !== false ? "btn-primary" : ""}`}
                    disabled={!!busy || a.disabled} onClick={() => run(a)}>
                    {busy === a.label ? "Working..." : a.label}
                  </button>
                ),
              )}
              {s.actions.filter((a) => a.help && (a.disabled || !s.expect)).map((a) => (
                <span key={a.label + "-help"} className="small muted">{a.help}</span>
              ))}
            </div>
          )}
          <ErrorNote error={err} />
        </>
      )}
    </div>
  );
}
