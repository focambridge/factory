import { useEffect } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useApi } from "../hooks";
import { ProjectDot } from "./ui";

export function Sidebar() {
  const { data: projects, reload: reloadProjects } = useApi<any[]>("/api/projects", 5000);
  const { data: jobs, reload: reloadJobs } = useApi<any[]>("/api/jobs", 3000);
  const { data: drafts, reload: reloadDrafts } = useApi<any[]>("/api/drafts", 3000);
  const navigate = useNavigate();
  const location = useLocation();
  // Refresh on every page change too, so the menu never shows a state that has moved on.
  useEffect(() => {
    reloadProjects();
    reloadJobs();
    reloadDrafts();
  }, [location.pathname, reloadProjects, reloadJobs, reloadDrafts]);
  const running = (jobs || []).filter((j) => j.status === "running").length;
  const openDrafts = (drafts || []).filter((d) => !d.saved);
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark" aria-hidden>
          ⚙
        </div>
        Factory console
      </div>
      <nav className="nav">
        <NavLink to="/" end>
          Home
        </NavLink>
        <NavLink to="/guide">How the factory works</NavLink>
        <NavLink to="/jobs">
          Activity {running > 0 && <span className="chip tone-info">{running} running</span>}
        </NavLink>
        <NavLink to="/tidy">Tidy up</NavLink>

        <div className="nav-section">Projects</div>
        <button className="btn btn-primary new-btn" onClick={() => navigate("/new")}>
          + New project
        </button>
        {(projects || []).map((p) => (
          <NavLink key={p.name} to={`/p/${encodeURIComponent(p.name)}`}>
            <span className="nav-project"><ProjectDot name={p.name} />{p.name}</span>
            {p.ticket_count ? (
              <span className="count">
                {p.merged_count}/{p.ticket_count}
              </span>
            ) : null}
          </NavLink>
        ))}
        {openDrafts.length > 0 && (
          <>
            <div className="nav-section">Drafts to review</div>
            {openDrafts.map((d) => (
              <NavLink key={d.id} to={`/drafts/${encodeURIComponent(d.id)}`}>
                <span className="nav-project" title={d.mode === "project" ? `New project ${d.name}` : `New batch for ${d.name}`}>
                  {d.mode !== "project" && <ProjectDot name={d.name} />}
                  {d.mode === "batch" ? `New batch for ${d.name}` : d.mode === "layer" ? `${d.name}: adding a layer` : `New project ${d.name}`}
                </span>
                <span className="count">{d.label || (d.status === "drafting" ? "drafting" : d.ready ? "ready" : "check")}</span>
              </NavLink>
            ))}
          </>
        )}
      </nav>
    </aside>
  );
}
