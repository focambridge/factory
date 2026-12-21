// Delete a project at any stage. Says what goes, where it goes (the Trash, so it can be got back),
// what is kept, how long it takes and what happens next; the button says why it is grey.
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, projectPath } from "../api";
import { useApi } from "../hooks";
import { ErrorNote, Loading, Note } from "./ui";

export function DeleteProject({ project, startOpen = false }: { project: string; startOpen?: boolean }) {
  const [open, setOpen] = useState(startOpen);
  return (
    <div className="card" style={{ borderColor: "#f5bcc2" }}>
      <h2>Delete this project</h2>
      {!open ? (
        <>
          <p className="card-sub">
            Removes {project} from the factory at whatever stage it is in. You choose whether its code goes too, and
            everything that holds work goes to the Trash, so you can get it back until you empty the Trash.
          </p>
          <button className="btn btn-danger" onClick={() => setOpen(true)}>Delete {project}...</button>
        </>
      ) : (
        <DeleteForm project={project} onCancel={() => setOpen(false)} />
      )}
    </div>
  );
}

/** The delete form in a dialog over the page (the home page's project cards). Escape or Cancel closes it. */
export function DeleteDialog({ project, onClose, onDeleted }: {
  project: string; onClose: () => void; onDeleted: (result: any) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const busy = useRef(false);
  useEffect(() => {
    box.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy.current) onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !busy.current) onClose(); }}>
      <div className="card modal" role="dialog" aria-modal="true" aria-label={`Delete ${project}`} tabIndex={-1} ref={box}
        style={{ borderColor: "#f5bcc2" }}>
        <h2>Delete {project}</h2>
        <DeleteForm project={project} onCancel={onClose} onDeleted={onDeleted} onBusy={(b) => { busy.current = b; }} />
      </div>
    </div>
  );
}

function DeleteForm({ project, onCancel, onDeleted, onBusy }: {
  project: string; onCancel: () => void; onDeleted?: (result: any) => void; onBusy?: (busy: boolean) => void;
}) {
  const navigate = useNavigate();
  const { data: info, error } = useApi<any>(`${projectPath(project)}/delete-info`);
  const [typed, setTyped] = useState("");
  const [withCode, setWithCode] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (error) return <ErrorNote error={error} />;
  if (!info) return <Loading label="Checking what would be deleted" />;
  const code = info.code;
  const named = typed.trim() === project;
  const del = () => {
    setBusy(true);
    onBusy?.(true);
    setErr(null);
    api.post(`${projectPath(project)}/delete`, { confirm: typed.trim(), delete_code: withCode })
      .then((r) => (onDeleted ? onDeleted(r) : navigate("/", { state: { deleted: r } })))
      .catch((e) => { setErr(e.message); setBusy(false); onBusy?.(false); });
  };
  return (
    <div className="stack">
      <div className="small">
        <b>What goes:</b>
        <ul className="clean" style={{ margin: "4px 0 0" }}>
          <li>Its tickets, settings, run records, evidence and report cards (<code>{info.records}</code>).</li>
          {info.drafts > 0 && <li>Its {info.drafts} draft{info.drafts === 1 ? "" : "s"}.</li>}
          {info.worktrees.length > 0 && <li>The factory's working copies of its code (<code>{info.worktrees.join(", ")}</code>).</li>}
          {info.running.length > 0 && <li><b>What is running for it is stopped first:</b> {info.running.join(", ")}.</li>}
        </ul>
      </div>
      <div className="small">
        <b>Its code:</b>{" "}
        {code.exists ? <>the repository at <code>{code.path}</code> is kept, unless you tick the box below.</>
          : <>there is no code repository to delete{code.path ? <> (<code>{code.path}</code> does not exist)</> : null}.</>}
      </div>
      {code.exists && (
        <label className="row small" style={{ alignItems: "flex-start", flexWrap: "nowrap", gap: 8, cursor: code.deletable ? "pointer" : "not-allowed" }}>
          <input type="checkbox" checked={withCode} disabled={!code.deletable} style={{ marginTop: 3 }}
            onChange={(e) => setWithCode(e.target.checked)} />
          <span>
            <b>Also delete the code repository</b>
            {code.deletable ? (
              <span className="muted">
                {" "}({code.commits} commit{code.commits === 1 ? "" : "s"}
                {code.unmerged_branches?.length ? `; ${code.unmerged_branches.length} factory branch${code.unmerged_branches.length === 1 ? "" : "es"} not merged` : ""}
                {code.uncommitted_changes ? "; uncommitted changes" : ""})
              </span>
            ) : (
              <span className="muted"> (not possible here: {code.why_not})</span>
            )}
          </span>
        </label>
      )}
      {withCode && (code.unmerged_branches?.length > 0 || code.uncommitted_changes) && (
        <Note tone="warn">The repository has work that is not in its main branch. It goes to the Trash with the rest.</Note>
      )}
      <div className="small">
        <b>Where it goes:</b> {info.trash === "the Trash"
          ? "the Trash. To undo, open the Trash in Finder and put the folders back; they are gone for good when you empty the Trash."
          : <>the folder <code>{info.trash}</code>. To undo, move the folders back; delete that folder to free the space.</>}
      </div>
      <label className="field" style={{ marginBottom: 0 }}>
        <span className="small">Type <code>{project}</code> to confirm</span>
        <input type="text" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={project} autoComplete="off" />
      </label>
      <ErrorNote error={err} />
      <div className="row">
        <button className="btn btn-danger" style={{ borderColor: "var(--bad)" }} disabled={!named || busy} onClick={del}>
          {busy ? "Deleting..." : withCode ? `Delete ${project} and its code` : `Delete ${project}`}
        </button>
        <button className="btn btn-ghost" onClick={onCancel} disabled={busy}>Cancel</button>
        {!named && !busy && <span className="small muted">To delete, type the project's name exactly ({project}).</span>}
      </div>
      <div className="small muted">
        <b>How long:</b> {info.expect}. <b>Then:</b> you go back to the home page, which says what was deleted and where it went.
      </div>
    </div>
  );
}
