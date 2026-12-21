import { ComponentType } from "react";
import { Route, Routes, useParams } from "react-router-dom";
import { Sidebar } from "./components/Sidebar";
import { RestartNotice } from "./components/RestartNotice";
import { ToastProvider } from "./components/ui";
import { HomePage } from "./pages/Home";
import { GuidePage } from "./pages/Guide";
import { JobsPage } from "./pages/Jobs";
import { TidyPage } from "./pages/Tidy";
import { DemoPage } from "./pages/Demo";
import { NewProjectPage } from "./pages/NewProject";
import { DraftPage } from "./pages/Draft";
import { ProjectPage } from "./pages/Project";
import { BatchPage } from "./pages/Batch";
import { TicketPage } from "./pages/Ticket";

/** A page that belongs to one project (or one draft) starts afresh whenever the project changes: no form,
 *  text, job or loaded data can carry over from one project's page to another's. */
function Fresh({ page: Page }: { page: ComponentType }) {
  const { project = "", draftId = "" } = useParams();
  return <Page key={`${project}|${draftId}`} />;
}

export default function App() {
  return (
    <ToastProvider>
      <div className="layout">
        <Sidebar />
        <main className="main">
          <RestartNotice />
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/guide" element={<GuidePage />} />
            <Route path="/jobs" element={<JobsPage />} />
            <Route path="/tidy" element={<TidyPage />} />
            <Route path="/new" element={<NewProjectPage />} />
            <Route path="/drafts/:draftId" element={<Fresh page={DraftPage} />} />
            <Route path="/p/:project" element={<Fresh page={ProjectPage} />} />
            <Route path="/p/:project/demo" element={<Fresh page={DemoPage} />} />
            <Route path="/p/:project/:tab" element={<Fresh page={ProjectPage} />} />
            <Route path="/p/:project/u/:unit/b/:batch" element={<Fresh page={BatchPage} />} />
            <Route path="/p/:project/u/:unit/b/:batch/t/:file" element={<Fresh page={TicketPage} />} />
            <Route path="*" element={<div className="empty">Page not found.</div>} />
          </Routes>
        </main>
      </div>
    </ToastProvider>
  );
}
