import { useEffect, useState } from "react";
import { api } from "../api";
import { Job, useApi } from "../hooks";
import { JobPanel } from "../components/JobPanel";
import { ErrorNote, Loading, Note } from "../components/ui";

export function size(n: number | null | undefined): string {
  if (n == null) return "size unknown";
  const units = ["bytes", "KB", "MB", "GB"];
  let v = n, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return i === 0 ? `${v} bytes` : `${v.toFixed(1)} ${units[i]}`;
}

/** Tidy up: old working copies, unfinished drafts, demo copies and leftover files, to the Trash. */
export function TidyPage() {
  const { data, error, reload } = useApi<any>("/api/tidy");
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const [jobId, setJobId] = useState<string | null>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (data) setTicked(Object.fromEntries(data.items.map((i: any) => [i.id, !!i.ticked])));
  }, [data]);

  const head = (
    <div className="page-head">
      <div>
        <h1>Tidy up</h1>
        <p>
          Moves what the factory no longer needs to {data?.trash || "the Trash"}: working copies of finished runs, drafts
          that did not finish, demo copies and leftover files. Nothing here holds work that is not merged or saved, and
          you can put anything back from {data?.trash || "the Trash"}.
        </p>
      </div>
    </div>
  );
  if (error) return <div>{head}<ErrorNote error={error} /></div>;
  if (!data) return <div>{head}<div className="card"><Loading label="Looking for what can go (and measuring it): a few seconds" /></div></div>;

  const chosen = data.items.filter((i: any) => ticked[i.id]);
  const bytes = chosen.reduce((s: number, i: any) => s + (i.bytes || 0), 0);
  const start = () =>
    api.post("/api/tidy", { ids: chosen.map((i: any) => i.id) })
      .then((j) => { setErr(null); setResult(null); setJobId(j.id); }).catch((e) => setErr(e.message));
  const done = (j: Job) => { setJobId(null); setResult(j.result || {}); reload(); };

  return (
    <div>
      {head}
      {jobId && (
        <div className="card">
          <h2>Moving them to {data.trash}</h2>
          <JobPanel jobId={jobId} onDone={done} />
        </div>
      )}
      {result && !jobId && (
        <Note tone={result.moved?.length ? "good" : "info"}>
          {result.moved?.length ? (
            <>
              <b>Moved {result.moved.length} item{result.moved.length === 1 ? "" : "s"} to {result.where}</b>, about{" "}
              {size(result.freed_bytes)}. To put one back, open {result.where} in Finder and drag it back.
              {result.skipped?.length > 0 && ` ${result.skipped.length} left alone because they are in use now.`}
            </>
          ) : "Nothing was moved."}
        </Note>
      )}

      {data.items.length === 0 ? (
        <div className="card">
          <h2>Nothing to tidy</h2>
          <p className="card-sub">There are no old working copies, unfinished drafts or leftover files. Come back after a few more builds.</p>
        </div>
      ) : (
        <div className="card">
          <h2>What can go</h2>
          <p className="card-sub">
            Ticked items are not needed any more. Unticked ones are kept unless you tick them. Then press the button at
            the bottom.
          </p>
          {data.groups.map((g: any) => {
            const items = data.items.filter((i: any) => i.group === g.id);
            return (
              <div key={g.id} style={{ marginBottom: 16 }}>
                <h3 style={{ marginBottom: 2 }}>{g.title}</h3>
                <div className="small muted" style={{ marginBottom: 6 }}>{g.text}</div>
                {items.map((i: any) => (
                  <label key={i.id} className="tidy-row">
                    <input type="checkbox" checked={!!ticked[i.id]} disabled={!!jobId}
                      onChange={(e) => setTicked({ ...ticked, [i.id]: e.target.checked })} />
                    <span>
                      <b>{i.label}</b> <span className="muted small">({size(i.bytes)})</span>
                      <div className="small">Why it can go: {i.why}{i.detail && !i.detail.startsWith("What you") ? ` (${i.detail})` : ""}.</div>
                      {i.detail && i.detail.startsWith("What you") && <div className="small muted">{i.detail}</div>}
                    </span>
                  </label>
                ))}
              </div>
            );
          })}
          <p className="small"><b>How long:</b> {data.expect}. <b>Then:</b> this page says what went to {data.trash}.</p>
          <button className="btn btn-primary" disabled={!chosen.length || !!jobId} onClick={start}
            title={chosen.length ? "" : "Tick at least one item"}>
            {chosen.length ? `Move ${chosen.length} item${chosen.length === 1 ? "" : "s"} (${size(bytes)}) to ${data.trash}` : "Tick something to move it"}
          </button>
          <ErrorNote error={err} />
        </div>
      )}

      {data.kept.length > 0 && (
        <div className="card">
          <h2>Kept</h2>
          <p className="card-sub">These look old but are still needed, so Tidy up leaves them alone.</p>
          <ul className="clean small">
            {data.kept.map((k: string) => <li key={k}>{k}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}
