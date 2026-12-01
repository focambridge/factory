import { useEffect, useRef } from "react";
import { Job, useElapsed, useJob } from "../hooks";
import { Chip } from "./ui";

function lineClass(l: string) {
  if (/attempt \d+: pass|READY|completed|Merged|Repository created|Draft ready|Revision ready|Tickets drafted/.test(l)) return "l-ok";
  if (/fail|ERROR|rejected|NOT_READY|stopping/i.test(l)) return "l-bad";
  if (/^\S+-\d+ \(sequence/.test(l) || l.startsWith("Run ") || l.startsWith("$ ")) return "l-head";
  return "";
}

const JOB_TONE: Record<string, string> = { running: "info", succeeded: "good", failed: "bad", paused: "warn" };
const JOB_LABEL: Record<string, string> = {
  running: "Running",
  succeeded: "Finished",
  failed: "Stopped",
  paused: "Paused for your review",
};
const TICKET_LINE = /^\S+-\d+ \(sequence/;

/** Live output of a background job: what it is doing, how long it usually takes, what happens when it
 * finishes, and its log. `hint` is only used when the job itself does not say how long it takes. */
export function JobPanel({ jobId, onDone, hint }: { jobId: string | null; onDone?: (j: Job) => void; hint?: string }) {
  const { job, lines } = useJob(jobId, onDone);
  const elapsed = useElapsed(job?.started, job?.finished);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines.length]);
  if (!jobId) return null;
  const running = job?.status === "running";
  const tickets = lines.filter((l) => TICKET_LINE.test(l));
  const current = tickets[tickets.length - 1];
  const total = job?.meta?.total;
  const seconds = job ? Math.round(((job.finished || Date.now() / 1000) - job.started)) : 0;
  const slow = running && job?.expect_max && seconds > job.expect_max;
  return (
    <div className="stack">
      <div className="spread">
        <div className="progress-line">
          {(running || !job) && <div className="spinner" />}
          <b>{job?.title || "Starting"}</b>
          {job && <Chip tone={JOB_TONE[job.status]}>{JOB_LABEL[job.status]}</Chip>}
        </div>
        <span className="small muted">{elapsed}{running && " so far"}</span>
      </div>
      {running && (job?.expect || hint) && (
        <div className="small">
          <b>How long:</b> {job?.expect || hint}.
        </div>
      )}
      {running && current && (
        <div className="small">
          <b>Now:</b> Claude is building {total ? <>ticket {tickets.length} of {total}, </> : null}
          <b>{current.split(" (")[0]}</b>: {current.split(": ").slice(1).join(": ")}. The log below updates when each
          attempt finishes, so it can be quiet for a few minutes.
        </div>
      )}
      {slow && (
        <div className="small" style={{ color: "var(--warn)" }}>
          This is taking longer than usual. You do not need to do anything{job?.limit ? `: ${job.limit}` : "."}
        </div>
      )}
      {running && job?.then && (
        <div className="small muted">
          <b>Then:</b> {job.then}
        </div>
      )}
      {job?.status === "failed" && (
        <div className="small" style={{ color: "var(--bad)" }}>
          It stopped before finishing. The last lines of the log below say why.
        </div>
      )}
      <div className="log" ref={box} aria-live="polite">
        {lines.length === 0 ? (
          <span className="muted">Starting...</span>
        ) : (
          lines.map((l, i) => (
            <div key={i} className={lineClass(l)}>
              {l || " "}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
