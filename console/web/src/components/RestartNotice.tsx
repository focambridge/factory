// Tells the person when the factory's code has changed since this console started (for example after
// a git pull), so it is running the old version: what to do, and the command to do it.
import { useApi } from "../hooks";
import { CommandBox, Note } from "./ui";

export function RestartNotice() {
  const { data: config } = useApi<any>("/api/config", 20000);
  if (!config?.restart_needed) return null;
  return (
    <Note tone="warn">
      <b>The factory's code has changed since this console started, so it is still running the old version.</b> To
      use the new one, restart the console: in the Terminal window where it runs, press Ctrl+C (not Ctrl+Z, which
      only pauses it), then start it again. Or run this in any Terminal window, in the factory folder; it stops this
      console and starts the new one (it waits if something is running):
      <div style={{ margin: "8px 0 4px" }}>
        <CommandBox command=".venv/bin/python console/server.py --restart" />
      </div>
      Then reload this page. It takes a few seconds.
    </Note>
  );
}
