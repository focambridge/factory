import { useState } from "react";
import { Link, NavLink, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, projectPath, workspaceFileUrl } from "../api";
import { useApi, useJob } from "../hooks";
import { KIND } from "../explain";
import { JobPanel } from "../components/JobPanel";
import { FileViewer } from "../components/FileViewer";
import { ModuleTab } from "../components/ModuleBlocks";
import { NextStep } from "../components/NextStep";
import { DeleteProject } from "../components/DeleteProject";
import { DemoReadyBadge, ProjectDemoReady } from "../components/DemoReady";
import { ReportLink } from "../components/ReportCard";
import { RunApp } from "../components/RunApp";
import {
  Chip, ErrorNote, Explain, Loading, Markdown, money, Note, PathRow, ProjectCrumbs, ProjectDot, RunChip, StatusChip,
  useToast, when,
} from "../components/ui";

const TABS: [string, string][] = [
  ["", "Overview"],
  ["tickets", "Tickets"],
  ["runs", "Runs"],
  ["outputs", "Outputs"],
  ["settings", "Settings"],
];

export function ProjectPage() {
  const { project = "", tab = "" } = useParams();
  const { data: p, error, reload } = useApi<any>(projectPath(project));
  // The next step is refreshed every few seconds, so work finishing elsewhere shows up here.
  const { data: next, reload: reloadNext } = useApi<any>(`${projectPath(project)}/next`, 5000);
  const base = `/p/${encodeURIComponent(project)}`;
  const refresh = () => { reload(); reloadNext(); };
  if (error)
    return (
      <div>
        <ProjectCrumbs project={project} />
        <div className="page-head"><div><h1>{project}</h1></div></div>
        <div className="card next-step tone-border-bad">
          <div className="small next-step-label">Needs your attention</div>
          <h2 style={{ margin: "2px 0 6px" }}>This project cannot be opened</h2>
          <p>{error}</p>
          <p className="small">
            Fix its <code>project.yaml</code> (in the factory's <code>projects/{project}</code> folder) and reload this
            page, or delete the project below.
          </p>
        </div>
        <DeleteProject project={project} />
      </div>
    );
  if (!p || p.name !== project) return <Loading />;
  const tabLabel = (TABS.find(([t]) => t === tab) || [])[1];
  return (
    <div>
      <ProjectCrumbs project={p.name} items={tab && tabLabel ? [[tabLabel, null]] : []} />
      <div className="page-head">
        <div>
          <h1 className="row" style={{ gap: 10 }}><ProjectDot name={p.name} />{p.name}</h1>
          <p>{p.description}</p>
        </div>
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 8 }}>
          <ProjectDemoReady project={p.name} on={p.demo_ready !== false} onChanged={refresh} />
          <div className="row">
            <Link className="btn btn-good btn-sm" to={`${base}/demo`}
              title="Rebuild what is merged, with fresh demo data, and open it full screen in Safari, with the demo steps beside it">
              Demo it
            </Link>
            <Chip tone="muted">{p.merged_count} of {p.ticket_count} tickets merged</Chip>
            {p.last_run && <RunChip status={p.last_run.status} />}
          </div>
        </div>
      </div>
      <NextStep step={next || p.next_step} onChanged={refresh} />
      <nav className="tabs">
        {[...TABS.slice(0, 2), ...(p.module_tabs || []).map((m: any) => [`m-${m.module}`, m.label]), ...TABS.slice(2)].map(([t, label]) => (
          <NavLink key={t} to={t ? `${base}/${t}` : base} end className={() => (tab === t ? "active" : "")}>
            {label}
          </NavLink>
        ))}
      </nav>
      {tab.startsWith("m-") && <ModuleTab project={p.name} module={tab.slice(2)} onChanged={refresh} />}
      {tab === "" && <Overview p={p} />}
      {tab === "tickets" && <Tickets p={p} reload={refresh} />}
      {tab === "runs" && <Runs p={p} />}
      {tab === "outputs" && <Outputs p={p} onChanged={refresh} />}
      {tab === "settings" && <Settings p={p} reload={reload} />}
    </div>
  );
}

function Overview({ p }: { p: any }) {
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) 340px" }}>
      <div>
        <RunApp project={p.name} />
        {(p.check.errors.length > 0 || p.check.warnings.length > 0) && (
          <Note tone={p.check.errors.length ? "bad" : "warn"}>
            Project check:
            <ul>
              {[...p.check.errors, ...p.check.warnings].map((m: string) => <li key={m}>{m}</li>)}
            </ul>
          </Note>
        )}
        <div className="card">
          {p.readme ? <Markdown text={p.readme} /> : <div className="empty">This project has no README.</div>}
        </div>
      </div>
      <div>
        <div className="card">
          <h3>Units</h3>
          <p className="small muted">The parts this project is made of.</p>
          {p.units.map((u: any) => (
            <div key={u.name} style={{ marginBottom: 14 }}>
              <div className="row">
                <b>{u.name}</b>
                <Chip tone="info" title={KIND[u.kind]}>{u.kind}</Chip>
              </div>
              <div className="small">{u.description}</div>
              <div className="small muted">Code folder: <code>{u.repo_path}</code></div>
              {u.defaults?.stack && (
                <div className="small muted">
                  Built with {u.defaults.stack.map((s: any) => s.name).join(", ")}
                </div>
              )}
              {u.provides.length > 0 && (
                <div className="small muted">Provides: {u.provides.map((c: any) => c.name).join(", ")}</div>
              )}
              {u.uses.length > 0 && (
                <div className="small muted">Uses: {u.uses.map((c: any) => `${c.unit}/${c.contract}`).join(", ")}</div>
              )}
            </div>
          ))}
        </div>
        <div className="card">
          <h3>Repository</h3>
          <PathRow path={p.workspace} canOpen={p.workspace_ready} />
          <div className="small muted" style={{ marginTop: 6 }}>
            {p.workspace_ready ? `Main branch: ${p.base_branch}` : "Not created yet"}
          </div>
        </div>
      </div>
    </div>
  );
}

function Tickets({ p, reload }: { p: any; reload: () => void }) {
  const navigate = useNavigate();
  const toast = useToast();
  const base = `/p/${encodeURIComponent(p.name)}`;
  const [params] = useSearchParams();
  const noTickets = p.units.every((u: any) => u.batches.every((b: any) => b.tickets.length === 0));
  const [drafting, setDrafting] = useState(params.get("draft") === "1" || noTickets);
  const [desc, setDesc] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  // The banner at the top shows the draft's progress; here we only act when it stops.
  useJob(job, (j) => {
    if (j.status === "succeeded" && j.result?.draft_id) return navigate(`/drafts/${encodeURIComponent(j.result.draft_id)}`);
    setJob(null);
    setErr(`Drafting stopped before Claude finished: ${(j.lines || []).filter((l: string) => l.startsWith("ERROR:")).pop()?.slice(7) || "see Activity for its log"}. Press Draft it to try again.`);
    reload();
  });
  return (
    <div>
      <Explain title="How to read this page">
        Tickets are grouped by unit and batch, in the order the factory builds them. Click a ticket to read it in
        plain English, see its checks and evidence, or edit it. Open a batch to check it with the gate and build it.
      </Explain>
      {noTickets && (
        <Note tone="warn">
          <b>No tickets yet, so there is nothing to build.</b> Describe what to build first in the box below and press
          Draft it: Claude drafts a batch of small, testable tickets (usually 4 to 10 minutes), and you review it before
          anything is added.
        </Note>
      )}
      {p.units.map((u: any) => (
        <div key={u.name}>
          {u.batches.map((b: any) => {
            const merged = b.tickets.filter((t: any) => t.status === "merged").length;
            return (
              <div className="card" key={b.name}>
                <div className="spread">
                  <div>
                    <h2 style={{ marginBottom: 2 }}>
                      {u.name} / {b.name}
                    </h2>
                    <div className="small muted">
                      {b.tickets.length} tickets, {merged} merged
                    </div>
                  </div>
                  <Link className="btn btn-primary" to={`${base}/u/${encodeURIComponent(u.name)}/b/${encodeURIComponent(b.name)}`}>
                    Open batch: check and build
                  </Link>
                </div>
                <table style={{ marginTop: 10 }}>
                  <thead>
                    <tr>
                      <th style={{ width: 40 }}>#</th>
                      <th style={{ width: 80 }}>Id</th>
                      <th>Ticket</th>
                      <th style={{ width: 60 }}>Size</th>
                      <th style={{ width: 170 }}>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {b.tickets.map((t: any) => (
                      <tr
                        key={t.file}
                        className="clickable"
                        onClick={() =>
                          navigate(`${base}/u/${encodeURIComponent(u.name)}/b/${encodeURIComponent(b.name)}/t/${encodeURIComponent(t.file)}`)
                        }
                      >
                        <td className="muted">{t.sequence}</td>
                        <td className="ticket-id">{t.id || "?"}</td>
                        <td>
                          {t.title || <span className="muted">{t.error || t.file}</span>}
                          {t.approval && <span className="chip tone-warn" style={{ marginLeft: 8 }}>pauses for review</span>}
                        </td>
                        <td>{t.size}</td>
                        <td><StatusChip status={t.status} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          })}
        </div>
      ))}
      <div className="card">
        <h2><ProjectDot name={p.name} />{noTickets ? `Draft the first tickets for ${p.name}` : `Add more work to ${p.name}`}</h2>
        <p className="card-sub">
          Describe what you want {noTickets ? "built first" : "next"} in <b>{p.name}</b> and Claude drafts a batch of
          tickets for it (usually 4 to 10 minutes), which you review before it is added. Or start an empty batch and
          write tickets yourself.
        </p>
        {!drafting ? (
          <div className="row">
            <button className="btn btn-primary" onClick={() => setDrafting(true)}>Draft a new batch for {p.name}</button>
            {p.units.map((u: any) => (
              <button
                key={u.name}
                className="btn"
                onClick={() =>
                  api.post(`${projectPath(p.name)}/units/${encodeURIComponent(u.name)}/batches`).then((r) => {
                    toast(`Created ${u.name}/${r.batch}`);
                    reload();
                  })
                }
              >
                Empty batch in {u.name}
              </button>
            ))}
          </div>
        ) : job ? (
          <Note tone="info">
            Claude is drafting the batch for {p.name}. Its progress, and how long it usually takes, are shown at the
            top of this page. When it finishes, the draft opens for you to review.
          </Note>
        ) : (
          <div>
            <Note tone="info">
              These tickets go into <b>{p.name}</b> only: {p.description || "no description"}. If this is not the
              project you mean, choose the right one in the menu first (this form starts empty there).
              <div style={{ marginTop: 6 }}>
                <DemoReadyBadge on={p.demo_ready !== false} />{" "}
                {p.demo_ready !== false
                  ? "Claude keeps them simple and ready to show in Safari: no passwords, PINs or codes, one-click sign-in, every screen explained."
                  : "Claude follows your description alone. Switch DEMO READY on at the top of the page to keep the project demo-simple."}
              </div>
            </Note>
            <label className="field">
              <span>What should the new batch for {p.name} do?</span>
              <textarea rows={5} value={desc} onChange={(e) => setDesc(e.target.value)}
                placeholder="e.g. Add a teacher view that lists each pupil's words and how far they got with each stage." />
            </label>
            <ErrorNote error={err} />
            <div className="row">
              <button
                className="btn btn-primary"
                disabled={desc.trim().length < 30}
                onClick={() =>
                  api.post(`${projectPath(p.name)}/draft-batch`, { description: desc, project: p.name })
                    .then((j) => { setJob(j.id); reload(); window.scrollTo({ top: 0, behavior: "smooth" }); })
                    .catch((e) => setErr(e.message))
                }
              >
                Draft it for {p.name}
              </button>
              <button className="btn btn-ghost" onClick={() => setDrafting(false)}>Cancel</button>
            </div>
            {desc.trim().length < 30 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                To draft, describe the batch in at least 30 characters ({desc.trim().length} so far).
              </small>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Runs({ p }: { p: any }) {
  const base = `/p/${encodeURIComponent(p.name)}`;
  if (!p.runs.length)
    return (
      <div className="card">
        <div className="empty">
          Nothing has been built yet. To build, open a batch on the <Link to={`${base}/tickets`}>Tickets</Link> tab and
          press Build this batch. The step at the top of this page says what to do first.
        </div>
      </div>
    );
  return (
    <div className="card">
      <Explain title="What is a run?">
        A run builds one batch. It has its own branch and copy of the code. Its record shows what happened to each
        ticket, how many attempts it took and what it cost. Every run that stops gets a PDF report card.
      </Explain>
      <table>
        <thead>
          <tr><th>Started</th><th>Batch</th><th>Status</th><th>Tickets</th><th>Cost</th><th>Report</th></tr>
        </thead>
        <tbody>
          {p.runs.map((r: any) => {
            const unit = (r.unit || "").split("/").pop();
            const cost = r.tickets.reduce((s: number, t: any) => s + (t.cost_usd || 0), 0);
            return (
              <tr key={r.run_id}>
                <td className="small">{when(r.started)}</td>
                <td>
                  <Link to={`${base}/u/${encodeURIComponent(unit)}/b/${encodeURIComponent(r.batch)}`}>
                    {unit} / {r.batch}
                  </Link>
                  <div className="small muted">{r.builder}</div>
                </td>
                <td><RunChip status={r.status} /></td>
                <td className="small">
                  {r.tickets.map((t: any) => (
                    <div key={t.id}>
                      <span className="ticket-id">{t.id}</span> {t.status.replace("_", " ")}
                      {t.attempts ? `, ${t.attempts} attempt${t.attempts > 1 ? "s" : ""}` : ""}
                    </div>
                  ))}
                </td>
                <td className="small">{money(cost)}</td>
                <td className="small"><ReportLink project={p.name} run={r} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Outputs({ p, onChanged }: { p: any; onChanged: () => void }) {
  const { data: ws, reload } = useApi<any>(`${projectPath(p.name)}/workspace`);
  const [folder, setFolder] = useState("");
  const { data: listing, error: listErr } = useApi<any>(
    p.workspace_ready ? `${projectPath(p.name)}/workspace/list?path=${encodeURIComponent(folder)}` : null,
  );
  const [file, setFile] = useState<string | null>(null);
  const [mergeJob, setMergeJob] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div>
      <div className="card">
        <h2>Where things are</h2>
        <div className="stack">
          <PathRow label="The project's code (its git repository)" path={p.workspace} canOpen={p.workspace_ready} />
          {(ws?.units || []).map((u: any) => (
            <PathRow key={u.name} label={`Code for unit ${u.name}`} path={u.path} canOpen={p.workspace_ready} />
          ))}
          <PathRow label="Evidence for every ticket (reports, changes, logs)" path={`${p.dir}/artifacts`} />
          <PathRow label="Tickets and settings" path={p.dir} />
        </div>
      </div>

      {ws?.ready && (
        <div className="card">
          <h2>Waiting to be merged</h2>
          <p className="card-sub">
            Finished runs leave their work on a factory branch. Merging it puts the work into {ws.base_branch}, and its
            tickets then count as done.
          </p>
          {ws.unmerged_branches.length === 0 ? (
            <div className="small muted">Nothing waiting. Everything built has been merged.</div>
          ) : (
            ws.unmerged_branches.map((b: string) => (
              <div className="spread" key={b} style={{ marginBottom: 8 }}>
                <code>{b}</code>
                <button
                  className="btn btn-good btn-sm"
                  disabled={!!mergeJob}
                  onClick={() => api.post(`${projectPath(p.name)}/merge`, { branch: b }).then((j) => setMergeJob(j.id)).catch((e) => setErr(e.message))}
                >
                  Merge into {ws.base_branch}
                </button>
              </div>
            ))
          )}
          <ErrorNote error={err} />
          {mergeJob && <JobPanel jobId={mergeJob} onDone={() => { reload(); setMergeJob(null); onChanged(); }} />}
          {ws.dirty && <Note tone="warn">The repository has uncommitted changes. Merging may fail until they are committed or removed.</Note>}
        </div>
      )}

      {p.workspace_ready && (
        <div className="card">
          <h2>Browse the code and outputs</h2>
          <p className="card-sub">
            Files in the project's repository, including anything its tools have written (for example an <code>out</code> folder).
          </p>
          <div className="grid" style={{ gridTemplateColumns: "300px minmax(0,1fr)" }}>
            <div>
              <div className="small muted" style={{ marginBottom: 6 }}>
                <a href="#" onClick={(e) => { e.preventDefault(); setFolder(""); }}>repository</a>
                {folder && folder.split("/").map((part, i, arr) => (
                  <span key={i}>
                    {" / "}
                    <a href="#" onClick={(e) => { e.preventDefault(); setFolder(arr.slice(0, i + 1).join("/")); }}>{part}</a>
                  </span>
                ))}
              </div>
              <ErrorNote error={listErr} />
              {(listing?.entries || []).map((e: any) => (
                <div key={e.path} className="file-row" onClick={() => (e.dir ? setFolder(e.path) : setFile(e.path))}>
                  <span className="icon">{e.dir ? "📁" : "📄"}</span>
                  {e.name}
                </div>
              ))}
              {listing && listing.entries.length === 0 && <div className="small muted">Empty folder</div>}
              {listing && <div style={{ marginTop: 8 }}><PathRow path={listing.abs} /></div>}
            </div>
            <div>
              {file ? (
                <FileViewer url={workspaceFileUrl(p.name, file)} name={file} onClose={() => setFile(null)} />
              ) : (
                <div className="empty">Choose a file to view it here.</div>
              )}
            </div>
          </div>
        </div>
      )}

      {ws?.log && (
        <div className="card">
          <h2>Recent history on {ws.base_branch}</h2>
          <table>
            <tbody>
              {ws.log.map((c: any) => (
                <tr key={c.commit}>
                  <td className="ticket-id" style={{ width: 90 }}>{c.commit}</td>
                  <td>{c.subject}</td>
                  <td className="small muted" style={{ width: 140 }}>{c.when}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function YamlFileEditor({ title, help, initial, onSave }: {
  title: string; help: string; initial: string; onSave: (raw: string) => Promise<any>;
}) {
  const [raw, setRaw] = useState(initial);
  const [err, setErr] = useState<string | null>(null);
  const toast = useToast();
  const changed = raw !== initial;
  return (
    <div className="card">
      <h2>{title}</h2>
      <p className="card-sub">{help}</p>
      <textarea className="code" style={{ minHeight: 300 }} value={raw} onChange={(e) => setRaw(e.target.value)} spellCheck={false} />
      <ErrorNote error={err} />
      <div className="row" style={{ marginTop: 8 }}>
        <button
          className="btn btn-primary"
          disabled={!changed}
          onClick={() => onSave(raw).then(() => { setErr(null); toast("Saved"); }).catch((e) => setErr(e.message))}
        >
          Save
        </button>
        {changed && <button className="btn btn-ghost" onClick={() => setRaw(initial)}>Undo changes</button>}
      </div>
    </div>
  );
}

function Settings({ p, reload }: { p: any; reload: () => void }) {
  return (
    <div>
      <Note tone="info">
        These files control the project. A save is refused if the result would not load, so you cannot break the
        project by accident.
      </Note>
      <YamlFileEditor
        title="project.yaml"
        help="The project's name, where its repository is, its main branch and (optionally) the build order of its units."
        initial={p.project_yaml}
        onSave={(raw) => api.put(`${projectPath(p.name)}/project-yaml`, { raw }).then(reload)}
      />
      {p.units.map((u: any) => (
        <YamlFileEditor
          key={u.name}
          title={`${u.label}/unit.yaml`}
          help="This unit's defaults, which every ticket in it inherits: what it is built with, where it runs, the commands that check every ticket, and rules all tickets follow."
          initial={u.unit_yaml}
          onSave={(raw) => api.put(`${projectPath(p.name)}/units/${encodeURIComponent(u.name)}/unit-yaml`, { raw }).then(reload)}
        />
      ))}
      <DeleteProject project={p.name} />
    </div>
  );
}
