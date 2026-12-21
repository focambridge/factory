import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { useApi } from "../hooks";
import { JobPanel } from "../components/JobPanel";
import { Crumbs, ErrorNote, Explain, Note } from "../components/ui";
import { DemoReadyMeaning, DemoReadySwitch } from "../components/DemoReady";

const NAME = /^[A-Za-z][A-Za-z0-9_-]*$/;

export function NewProjectPage() {
  const navigate = useNavigate();
  const { data: config } = useApi<any>("/api/config");
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [demo, setDemo] = useState(true);   // DEMO READY: on unless switched off
  const [err, setErr] = useState<string | null>(null);
  const options = (config?.modules || []).filter((m: any) => m.new_project && !m.error);
  const [job, setJob] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  const nameOk = NAME.test(name);
  const descLength = desc.trim().length;
  const descOk = descLength >= 30;
  // Say why the Draft button is grey, so no one is left guessing.
  const todo = [
    !name ? "give the project a name" : !nameOk ? "fix the project name (letters, digits, _ and - only; no spaces)" : null,
    !descOk ? `describe what it should do in at least 30 characters (${descLength} so far)` : null,
  ].filter(Boolean);
  return (
    <div>
      <Crumbs items={[["Projects", "/"], ["New project", null]]} />
      <div className="page-head">
        <div>
          <h1>New project</h1>
          <p>
            Name it and describe what you want. Claude drafts the whole project: its parts and a batch of small,
            testable tickets. Nothing is saved until you have reviewed it.
          </p>
        </div>
      </div>
      {job ? (
        <div className="card">
          <h2>Drafting {name}</h2>
          <p className="card-sub">
            You can leave this page: the draft carries on, and appears under Drafts to review in the menu.
          </p>
          <JobPanel
            jobId={job}
            onDone={(j) => (j.status === "succeeded" && j.result?.draft_id
              ? navigate(`/drafts/${encodeURIComponent(j.result.draft_id)}`) : setStopped(true))}
          />
          {stopped && (
            <Note tone="bad">
              <b>Drafting stopped before Claude finished.</b> The last lines of the log above say why. Your name and
              description are kept: press the button to try again. If it keeps happening, check that the{" "}
              <code>claude</code> command works in Terminal (run it and sign in).
              <div style={{ marginTop: 8 }}>
                <button className="btn btn-primary" onClick={() => { setJob(null); setStopped(false); }}>
                  Back to the form to try again
                </button>
              </div>
            </Note>
          )}
        </div>
      ) : (
        <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) 320px" }}>
          <div className="card">
            <div className="field" style={{ marginBottom: 16 }}>
              <DemoReadySwitch on={demo} onChange={setDemo} />
              <DemoReadyMeaning on={demo} />
            </div>
            <label className="field">
              <span>Project name</span>
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. D501_Quiz_Builder" />
              <small>
                Starts with a letter; letters, digits, _ and - only (no spaces). It names the project here and its code folder.
                {name && !nameOk && <span style={{ color: "var(--bad)" }}> This name is not allowed.</span>}
              </small>
            </label>
            <label className="field">
              <span>What should it do?</span>
              <textarea rows={12} value={desc} onChange={(e) => setDesc(e.target.value)}
                placeholder="Describe it as you would to a developer: what it is for, who uses it, what they do with it, what it should produce, and any technology you want (for example React, or a Python command-line tool)." />
              <small>{!descOk ? "A sentence or two at least." : `${desc.trim().split(/\s+/).length} words`}</small>
            </label>
            {options.length > 0 && (
              <div className="field" style={{ marginBottom: 14 }}>
                <span style={{ display: "block", fontWeight: 600, marginBottom: 4 }}>Optional layers</span>
                {options.map((m: any) => (
                  <label key={m.name} className="row" style={{ alignItems: "flex-start", gap: 8, marginBottom: 6, flexWrap: "nowrap", cursor: "pointer" }}>
                    <input type="checkbox" checked={chosen.includes(m.name)} style={{ marginTop: 4, flex: "none" }}
                      onChange={(e) => setChosen(e.target.checked ? [...chosen, m.name] : chosen.filter((x) => x !== m.name))} />
                    <span style={{ flex: 1 }}>
                      <b>{m.new_project.label}</b>
                      <br />
                      <small className="muted">{m.new_project.help}</small>
                    </span>
                  </label>
                ))}
                <small className="muted">Leave these off and the factory works from the description alone, as usual.</small>
              </div>
            )}
            {config && !config.claude_installed && (
              <Note tone="warn">Claude Code is not installed on this computer, so drafting will fail. Install it and run <code>claude</code> once to sign in.</Note>
            )}
            <ErrorNote error={err} />
            <button
              className="btn btn-primary"
              disabled={!nameOk || !descOk}
              onClick={() => api.post("/api/drafts", { name, description: desc, modules: chosen, demo_ready: demo }).then((j) => setJob(j.id)).catch((e) => setErr(e.message))}
            >
              {options.find((m: any) => chosen.includes(m.name) && m.new_project.button)?.new_project.button || "Draft the project with Claude"}
            </button>
            {todo.length > 0 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                To draft, {todo.join(" and ")}.
              </small>
            )}
          </div>
          <div className="card">
            <h3>Tips for a good description</h3>
            <ul className="clean small">
              <li>Say who it is for and what they do with it.</li>
              <li>Say what it should produce: a website, a command-line tool, files (PDF, JSON...).</li>
              <li>Name any technology you want; otherwise Claude chooses a simple one.</li>
              <li>Paste source material it must follow (rules, examples). Claude cannot browse the web while building.</li>
              <li>Say what you do not want (sign-in, a database, ...).</li>
            </ul>
            <Explain title="What happens next?">
              Claude replies with a draft: the project settings, its units, and tickets. The gate checks them straight
              away. You can read every ticket in plain English, edit any file, or tell Claude what to change. When you
              save, the project appears in the menu and you can create its repository and build it.
            </Explain>
          </div>
        </div>
      )}
    </div>
  );
}
