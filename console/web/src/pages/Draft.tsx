import { useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../hooks";
import { TicketView } from "../components/TicketView";
import { TicketFindings } from "../components/GateReport";
import { ModuleSections } from "../components/ModuleBlocks";
import { NextStep } from "../components/NextStep";
import { DemoReadyBadge } from "../components/DemoReady";
import {
  Chip, Crumbs, ErrorNote, Explain, Loading, Markdown, Note, ProjectCrumbs, ProjectDot, useToast, VerdictChip,
} from "../components/ui";

export function DraftPage() {
  const { draftId = "" } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const path = `/api/drafts/${encodeURIComponent(draftId)}`;
  const [job, setJob] = useState<string | null>(null);
  const { data: d, error, reload, setData } = useApi<any>(path);
  const [feedback, setFeedback] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  // ?edit=<file> (from the banner's Edit buttons) opens that file's editor and shows it.
  const [params, setParams] = useSearchParams();
  const wanted = params.get("edit");
  useEffect(() => {
    if (!wanted || !d) return;
    setEditing(wanted);
    setParams({}, { replace: true });
    setTimeout(() => document.getElementById(`file-${wanted}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
  }, [wanted, !!d]); // eslint-disable-line react-hooks/exhaustive-deps

  // If a draft or revision is still being written, follow its job.
  useEffect(() => {
    api.get<any[]>("/api/jobs").then((jobs) => {
      const live = jobs.find((j) => j.status === "running" && j.meta?.draft_id === draftId);
      if (live) setJob(live.id);
    });
  }, [draftId]);

  if (error) return <ErrorNote error={error} />;
  if (!d) return <Loading />;
  const tickets = Object.values(d.files).filter((f: any) => f.ticket || f.path.includes("/tickets/"))
    .sort((a: any, b: any) => a.path.localeCompare(b.path)) as any[];
  const others = Object.values(d.files).filter((f: any) => !f.path.includes("/tickets/")) as any[];
  const verdictOf = (rel: string) => {
    for (const b of d.check?.batches || []) {
      for (const t of b.tickets) if (`${b.path}/${t.file}` === rel) return t;
    }
    return null;
  };
  const ready = d.check?.ready;
  const kind = d.mode === "batch" ? " (new batch)" : d.mode === "layer" ? ` (adding ${d.layer})` : "";
  const moduleErrors = Object.values(d.check?.modules || {}).flatMap((m: any) => m.errors || []);

  return (
    <div>
      {d.mode === "project"
        ? <Crumbs items={[["Projects", "/"], [`New project${d.saved ? " (saved)" : " (draft, not saved yet)"}: ${d.name}`, null]]} />
        : <ProjectCrumbs project={d.name}
            items={[[d.mode === "batch" ? `New batch${d.saved ? " (added)" : " (draft, not added yet)"}`
              : `Adding ${d.layer}${d.saved ? " (added)" : " (draft)"}`, null]]} />}
      <div className="page-head">
        <div>
          <h1 className="row" style={{ gap: 10 }}>{d.mode !== "project" && <ProjectDot name={d.name} />}{d.mode === "batch" ? `New batch for ${d.name}` : d.mode === "layer" ? `${d.name}: ${d.module_blocks?.[0]?.title || d.layer}` : `Draft: ${d.name}`}</h1>
          <p>
            Review what Claude planned. Read each ticket, edit anything, or tell Claude what to change. Nothing is added
            to the factory until you save.
          </p>
        </div>
        <div className="row" style={{ gap: 6 }}>
          {d.mode !== "layer" && d.demo_ready !== undefined && <DemoReadyBadge on={d.demo_ready !== false} />}
          {job ? <Chip tone="info">Claude is writing</Chip> : d.saved ? <Chip tone="good">Saved</Chip>
            : <Chip tone={chipTone(d.next_step)}>{d.next_step?.chip || (ready ? "Ready to save" : "Needs attention")}</Chip>}
        </div>
      </div>

      <NextStep step={job ? null : d.next_step} job={job} onJob={setJob} onChanged={reload}
        onJobDone={() => { setJob(null); reload(); }} />
      {(job || d.next_step?.job) && !d.saved && (
        <div className="row small" style={{ marginTop: -6, marginBottom: 14 }}>
          <span className="muted">Changed your mind?</span>
          <button className="btn btn-sm btn-danger"
            onClick={() => { if (window.confirm("Stop Claude and discard this draft?")) api.del(path).then(() => navigate("/")).catch((e) => setErr(e.message)); }}>
            Stop Claude and discard this draft
          </button>
          <span className="muted">Takes a few seconds.</span>
        </div>
      )}
      {(job || d.next_step?.job) && <ErrorNote error={err} />}

      {d.description && (
        <div className="card">
          <h2>What you asked for{d.mode === "project" ? "" : ` in ${d.name}`}</h2>
          <p className="asked">{d.description}</p>
        </div>
      )}

      {d.summary && (
        <div className="card">
          <h2>Claude's plan</h2>
          <p>{d.summary}</p>
          {d.check?.project_error && <Note tone="bad">The project settings do not load: {d.check.project_error}</Note>}
          {(d.check?.batches || []).map((b: any) => (
            <div key={b.path} className="row small" style={{ marginBottom: 4 }}>
              <VerdictChip verdict={b.verdict} /> <code>{b.path}</code> {b.tickets.length} tickets
              {b.errors.length > 0 && <span style={{ color: "var(--bad)" }}>{b.errors.join("; ")}</span>}
            </div>
          ))}
          {d.no_tickets && !job && <div className="small muted">No tickets yet: they are drafted once you approve the first step (see the top of the page).</div>}
          {moduleErrors.length > 0 && !d.module_blocks?.length && <Note tone="bad">{moduleErrors.join("; ")}</Note>}
          {d.rejected?.length > 0 && (
            <Note tone="muted">Claude also wrote files that do not belong in this step, so they were left out: {d.rejected.join(", ")}</Note>
          )}
        </div>
      )}

      {!job && <ModuleSections sections={d.module_blocks} readOnly={!!d.saved} onData={(nd) => nd.files && setData(nd)}
        onChanged={reload} onJob={setJob} />}

      {tickets.length > 0 && <h2>Tickets ({tickets.length})</h2>}
      {tickets.map((f: any) => {
        const v = verdictOf(f.path);
        return (
          <div className="card" key={f.path} id={`file-${f.path}`}>
            <div className="spread">
              <code className="small">{f.path}</code>
              <div className="row">
                {v && <VerdictChip verdict={v.verdict} />}
                {!d.saved && <button className="btn btn-sm" onClick={() => setEditing(editing === f.path ? null : f.path)}>{editing === f.path ? "Close editor" : "Edit"}</button>}
              </div>
            </div>
            {v && v.verdict !== "READY" && <Note tone="warn">Gate findings:<TicketFindings gate={v} /></Note>}
            {editing === f.path ? (
              <>
              <FileProblems step={d.next_step} file={f.path} />
              <FileEditor raw={f.raw} onSave={(raw) => api.put(`${path}/file`, { path: f.path, raw }).then((nd) => { setData(nd); setEditing(null); toast("Saved and checked"); })} />
              </>
            ) : f.ticket ? (
              <details>
                <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                  {f.ticket.id}: {f.ticket.title}
                </summary>
                <div style={{ marginTop: 10 }}><TicketView ticket={f.ticket} /></div>
              </details>
            ) : (
              <Note tone="bad">{f.error || "Cannot read this ticket"}</Note>
            )}
          </div>
        );
      })}

      {others.length > 0 && (
        <div className="card">
          <h2>Other files</h2>
          <p className="card-sub">Project settings, unit defaults, the README, and the files the repository starts with.</p>
          {others.map((f: any) => (
            <details key={f.path} id={`file-${f.path}`} open={editing === f.path ? true : undefined} style={{ marginBottom: 8 }}>
              <summary style={{ cursor: "pointer" }}><code>{f.path}</code></summary>
              <div style={{ marginTop: 8 }}>
                {f.path.endsWith(".md") && editing !== f.path ? (
                  <div className="card" style={{ boxShadow: "none" }}><Markdown text={f.raw} /></div>
                ) : editing !== f.path ? (
                  <pre>{f.raw}</pre>
                ) : null}
                {!d.saved && (editing === f.path ? (
                  <>
                    <FileProblems step={d.next_step} file={f.path} />
                    <FileEditor raw={f.raw} onSave={(raw) => api.put(`${path}/file`, { path: f.path, raw }).then((nd) => { setData(nd); setEditing(null); toast("Saved and checked"); })} />
                  </>
                ) : (
                  <button className="btn btn-sm" style={{ marginTop: 6 }} onClick={() => setEditing(f.path)}>Edit</button>
                ))}
              </div>
            </details>
          ))}
        </div>
      )}

      {!d.saved && d.status === "ready" && !job && (
        <>
          <div className="card">
            <h2>Ask Claude to change it</h2>
            <p className="card-sub">Say what you want different. Claude revises the whole draft and the gate checks it again.</p>
            <textarea rows={4} value={feedback} onChange={(e) => setFeedback(e.target.value)}
              placeholder="e.g. Use Python instead of React; split ticket 3 into two; add a ticket for exporting to PDF." />
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn" disabled={feedback.trim().length < 5}
                onClick={() => api.post(`${path}/revise`, { feedback }).then((j) => { setJob(j.id); setFeedback(""); }).catch((e) => setErr(e.message))}>
                Revise with Claude
              </button>
            </div>
          </div>
          <div className="card">
            <h2>Save</h2>
            <p className="card-sub">
              {d.mode === "batch"
                ? `Adds the new tickets to ${d.name}, and to no other project.`
                : d.mode === "layer"
                ? `Adds these files to ${d.name} and lists ${d.layer} in its project.yaml.`
                : `Adds ${d.name} to the factory and the menu. Next you create its repository and build it.`}
            </p>
            {!ready && d.has_tickets && <Note tone="warn">The gate is not happy yet. You can save and fix the tickets later, but the batch will not build until they pass.</Note>}
            <ErrorNote error={err} />
            <div className="row">
              <button className="btn btn-primary" disabled={!d.has_tickets && d.mode !== "layer"}
                onClick={() => api.post(`${path}/save`).then((r) => { toast("Saved"); navigate(r.navigate || `/p/${encodeURIComponent(r.project)}`); }).catch((e) => setErr(e.message))}>
                {d.mode === "batch" ? `Add these tickets to ${d.name}` : d.mode === "layer" ? `Add to ${d.name}` : "Save the project"}
              </button>
              <button className="btn btn-danger"
                onClick={() => { if (window.confirm("Discard this draft?")) api.del(path).then(() => navigate("/")); }}>
                Discard draft
              </button>
            </div>
            {!d.has_tickets && d.mode !== "layer" && (
              <div className="small muted" style={{ marginTop: 8 }}>
                You can save once the draft has tickets. The step at the top of the page says how to get them.
              </div>
            )}
            <Explain title="Where does it go?">
              The files are copied into the factory's <code>projects/{d.name}</code> folder. The draft itself is kept in
              <code> work/drafts</code> until you discard it.
            </Explain>
          </div>
        </>
      )}
      {d.saved && <Note tone="good">This draft has been saved. <a href={`#/p/${encodeURIComponent(d.name)}`}>Go to the project</a>.</Note>}
    </div>
  );
}

/** The problems in one file, above its editor, so what to change is in view while changing it. */
function FileProblems({ step, file }: { step: any; file: string }) {
  const mine = (step?.items || []).filter((x: string) => x.startsWith(`${file}:`) || x.startsWith(`${file} (`));
  if (!mine.length) return null;
  return (
    <Note tone="warn">
      <b>What to change in this file:</b>
      <ul className="clean small" style={{ margin: "6px 0 0" }}>
        {mine.map((x: string) => <li key={x}>{x.slice(file.length).replace(/^[:\s]+/, "")}</li>)}
      </ul>
      <div className="small" style={{ marginTop: 6 }}>Then press Save and check: the draft is checked again straight away.</div>
    </Note>
  );
}

function chipTone(step: any): string {
  if (!step) return "muted";
  if (step.tone === "warn" || step.tone === "bad") return "warn";
  return step.chip === "Ready to save" || step.tone === "good" ? "good" : "info";
}

function FileEditor({ raw, onSave }: { raw: string; onSave: (raw: string) => Promise<any> }) {
  const [text, setText] = useState(raw);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div style={{ marginTop: 8 }}>
      <textarea className="code" style={{ minHeight: 320 }} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
      <ErrorNote error={err} />
      <button className="btn btn-primary btn-sm" style={{ marginTop: 6 }} disabled={text === raw}
        onClick={() => onSave(text).catch((e) => setErr(e.message))}>
        Save and check
      </button>
    </div>
  );
}
