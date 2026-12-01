// Draws the content an optional factory module describes as blocks (plain JSON from the
// backend), so a module can add screens without any change to this web app.
//
// Block types: heading, text, markdown, note, chips, stats, table, code, details, file, actions.
// Table cells are text, or {text, tone} (a chip), {code}, {text, bold}, {text, link}, or a list of those.
import { Fragment, ReactNode, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../hooks";
import { JobPanel } from "./JobPanel";
import { Chip, ErrorNote, Loading, Markdown, Note, useToast } from "./ui";

export type Block = { type: string; [key: string]: any };

type Props = {
  blocks: Block[];
  /** The backend replied with a new view ({blocks}) or a new draft: show it. */
  onData?: (data: any) => void;
  /** Something changed: reload the page's data. */
  onChanged?: () => void;
  /** An action started a background job: the page follows it (its panel says what is happening,
   * how long it takes and what comes next). Without it, the job is followed in place. */
  onJob?: (id: string) => void;
  readOnly?: boolean;
};

export function ModuleBlocks({ blocks, onData, onChanged, onJob, readOnly }: Props) {
  return (
    <div className="stack">
      {blocks.map((b, i) => (
        <BlockView key={i} b={b} onData={onData} onChanged={onChanged} onJob={onJob} readOnly={readOnly} />
      ))}
    </div>
  );
}

function BlockView({ b, onData, onChanged, onJob, readOnly }: { b: Block } & Omit<Props, "blocks">) {
  switch (b.type) {
    case "heading":
      return b.level === 3 ? <h3 style={{ margin: "8px 0 0" }}>{b.text}</h3> : <h2 style={{ margin: "10px 0 0" }}>{b.text}</h2>;
    case "text":
      return <p className={b.muted ? "small muted" : undefined} style={{ margin: 0 }}>{b.text}</p>;
    case "markdown":
      return <Markdown text={b.text || ""} />;
    case "note":
      return (
        <Note tone={b.tone || "info"}>
          {b.text}
          {b.items?.length > 0 && (
            <ul className="clean small" style={{ margin: "6px 0 0" }}>
              {b.items.map((x: string, i: number) => <li key={i}>{x}</li>)}
            </ul>
          )}
        </Note>
      );
    case "chips":
      return <div className="row">{(b.items || []).map((c: any, i: number) => <Cell key={i} c={c} />)}</div>;
    case "stats":
      return (
        <div className="grid" style={{ gridTemplateColumns: `repeat(${Math.min((b.items || []).length, 6)}, minmax(0,1fr))` }}>
          {(b.items || []).map((s: any, i: number) => (
            <div key={i}>
              <div className="stat" style={s.tone ? { color: `var(--${s.tone})` } : undefined}>{String(s.value)}</div>
              <div className="stat-label">{s.label}</div>
            </div>
          ))}
        </div>
      );
    case "table":
      return (
        <div style={{ overflowX: "auto" }}>
          <table>
            {b.columns?.some((c: string) => c) && (
              <thead><tr>{b.columns.map((c: string, i: number) => <th key={i}>{c}</th>)}</tr></thead>
            )}
            <tbody>
              {(b.rows || []).map((row: any[], i: number) => (
                <tr key={i}>{row.map((c, j) => <td key={j}><Cell c={c} /></td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "code":
      return (
        <div>
          {b.title && <div className="section-label">{b.title}</div>}
          <pre style={{ margin: 0 }}>{b.text}</pre>
        </div>
      );
    case "details":
      return (
        <details open={b.open} className="card" style={{ boxShadow: "none", margin: 0 }}>
          <summary style={{ cursor: "pointer", fontWeight: 600 }}>{b.title}</summary>
          <div style={{ marginTop: 10 }}>
            <ModuleBlocks blocks={b.blocks || []} onData={onData} onChanged={onChanged} onJob={onJob} readOnly={readOnly} />
          </div>
        </details>
      );
    case "file":
      return <FileBlock b={b} onData={onData} onChanged={onChanged} readOnly={readOnly} />;
    case "actions":
      return readOnly ? null : <Actions items={b.items || []} onData={onData} onChanged={onChanged} onJob={onJob} />;
    default:
      return null;
  }
}

function Cell({ c }: { c: any }): JSX.Element {
  if (c === null || c === undefined || c === "") return <span className="muted">-</span>;
  if (Array.isArray(c)) {
    return <span className="row" style={{ gap: 4, flexWrap: "wrap" }}>{c.map((x, i) => <Fragment key={i}><Cell c={x} /></Fragment>)}</span>;
  }
  if (typeof c !== "object") return <>{String(c)}</>;
  let inner: ReactNode = c.text ?? "";
  if (c.code !== undefined) inner = <code>{c.code}</code>;
  else if (c.tone) inner = <Chip tone={c.tone} title={c.title}>{c.text}</Chip>;
  else if (c.bold) inner = <b>{c.text}</b>;
  if (c.link) return <Link to={c.link} title={c.title}>{inner}</Link>;
  return <>{inner}</>;
}

function useResponse(onData?: (d: any) => void, onChanged?: () => void, onJob?: (id: string) => void) {
  const navigate = useNavigate();
  const location = useLocation();
  const [job, setJob] = useState<string | null>(null);
  const handle = (res: any) => {
    if (res && res.id && res.kind && res.status) {
      if (onJob) onJob(res.id);
      else setJob(res.id);
    } else if (res?.navigate) {
      navigate(res.navigate);
    } else if (res && (res.blocks || res.files) && onData) {
      onData(res);
    } else {
      onChanged?.();
    }
  };
  const jobDone = (j: any) => {
    setJob(null);
    const target = j.result?.navigate || (j.result?.draft_id ? `/drafts/${encodeURIComponent(j.result.draft_id)}` : null);
    if (j.status === "succeeded" && target && target !== location.pathname) navigate(target);
    else onChanged?.();
  };
  return { job, handle, jobDone };
}

function Actions({ items, onData, onChanged, onJob }: { items: any[] } & Omit<Props, "blocks">) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const toast = useToast();
  const { job, handle, jobDone } = useResponse(onData, onChanged, onJob);
  const run = (a: any) => {
    if (a.confirm && !window.confirm(a.confirm)) return;
    const body = { ...(a.body || {}) };
    if (a.input) body[a.input.key] = values[a.label] || "";
    setBusy(a.label);
    setErr(null);
    const method = (a.method || "POST").toUpperCase();
    const call = method === "PUT" ? api.put(a.path, body) : method === "DELETE" ? api.del(a.path) : method === "GET" ? api.get(a.path) : api.post(a.path, body);
    call
      .then((res) => { if (a.done) toast(a.done); handle(res); })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(null));
  };
  if (job) {
    return <div className="card" style={{ boxShadow: "none", margin: 0 }}><JobPanel jobId={job} onDone={jobDone} /></div>;
  }
  return (
    <div className="stack">
      {items.map((a) => (
        <div key={a.label} className="stack" style={{ gap: 4 }}>
          {a.input && (
            <label className="field" style={{ margin: 0 }}>
              <span>{a.input.label}</span>
              {a.input.multiline ? (
                <textarea rows={3} value={values[a.label] || ""} placeholder={a.input.placeholder}
                  onChange={(e) => setValues({ ...values, [a.label]: e.target.value })} />
              ) : (
                <input type="text" value={values[a.label] || ""} placeholder={a.input.placeholder}
                  onChange={(e) => setValues({ ...values, [a.label]: e.target.value })} />
              )}
            </label>
          )}
          <div className="row">
            <button
              className={`btn ${a.primary ? "btn-primary" : a.danger ? "btn-danger" : ""}`}
              disabled={!!busy || a.disabled || (a.input?.required && !(values[a.label] || "").trim())}
              onClick={() => run(a)}
            >
              {busy === a.label ? "Working..." : a.label}
            </button>
            {a.help && <span className="small muted">{a.help}</span>}
          </div>
        </div>
      ))}
      <ErrorNote error={err} />
    </div>
  );
}

function FileBlock({ b, onData, onChanged, readOnly }: { b: Block } & Omit<Props, "blocks">) {
  const [text, setText] = useState<string>(b.raw || "");
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const toast = useToast();
  const { handle } = useResponse(onData, onChanged);
  if (readOnly || !b.save) return <pre style={{ margin: 0 }}>{b.raw}</pre>;
  const save = () => {
    setSaving(true);
    setErr(null);
    const body = { ...(b.save.extra || {}), [b.save.field || "raw"]: text };
    const call = (b.save.method || "PUT").toUpperCase() === "POST" ? api.post(b.save.path, body) : api.put(b.save.path, body);
    call.then((res) => { toast("Saved and checked"); handle(res); }).catch((e) => setErr(e.message)).finally(() => setSaving(false));
  };
  return (
    <div>
      <textarea className="code" style={{ minHeight: 260 }} value={text} onChange={(e) => setText(e.target.value)}
        spellCheck={false} aria-label={b.title || b.path} />
      <ErrorNote error={err} />
      <div className="row" style={{ marginTop: 6 }}>
        <button className="btn btn-primary btn-sm" disabled={saving || text === b.raw} onClick={save}>
          {saving ? "Saving..." : "Save and check"}
        </button>
        {text !== b.raw && <button className="btn btn-ghost btn-sm" onClick={() => setText(b.raw || "")}>Undo changes</button>}
      </div>
    </div>
  );
}

/** A project tab provided by a module. */
export function ModuleTab({ project, module, onChanged }: { project: string; module: string; onChanged?: () => void }) {
  const path = `/api/projects/${encodeURIComponent(project)}/modules/${encodeURIComponent(module)}`;
  const { data, error, reload, setData } = useApi<any>(path);
  if (error) return <ErrorNote error={error} />;
  if (!data) return <Loading />;
  return (
    <div className="card">
      <h2 style={{ marginTop: 0 }}>{data.title}</h2>
      <ModuleBlocks blocks={data.blocks || []} onData={(d) => { if (d.blocks) setData(d); onChanged?.(); }}
        onChanged={() => { reload(); onChanged?.(); }} />
    </div>
  );
}

/** Sections that modules add to a page (ticket, draft): [{module, title, blocks}]. */
export function ModuleSections({ sections, onData, onChanged, onJob, readOnly }: {
  sections?: { module: string; title: string; blocks: Block[] }[];
  onData?: (d: any) => void;
  onChanged?: () => void;
  onJob?: (id: string) => void;
  readOnly?: boolean;
}) {
  if (!sections?.length) return null;
  return (
    <>
      {sections.map((s) => (
        <div className="card" key={s.module}>
          <h2 style={{ marginTop: 0 }}>{s.title}</h2>
          <ModuleBlocks blocks={s.blocks} onData={onData} onChanged={onChanged} onJob={onJob} readOnly={readOnly} />
        </div>
      ))}
    </>
  );
}
