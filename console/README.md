# Factory console

A web interface for the factory: list projects, read and edit tickets, draft new
projects with Claude, build batches, approve, merge, and see every output.

## Start it

From the factory folder:

```
.venv/bin/python console/server.py
```

It opens http://localhost:8765 in your browser. It only listens on this computer.
Stop it with Ctrl+C in the Terminal window.

Options: `--port 9000` to use another port, `--no-browser` to not open a window,
`--restart` to stop a console that is already running (or paused with Ctrl+Z)
on the port and start this one in its place. Without `--restart`, a second
start says what holds the port and what to do. When the factory's code changes
under a running console (a `git pull`, say), every page shows a note saying it
needs restarting, with the command.

## The rule for every screen

Every screen, in every state, answers three questions:

1. **What is happening now?** If work is running in the background, the screen
   shows it: what it is, how far it has got, and its log.
2. **How long will it take?** Every action and every background job says how
   long it usually takes ("a few seconds", "usually 2 to 6 minutes", or a build
   estimate from this computer's own earlier runs), says when it is taking longer
   than usual, and says when it gives up by itself.
3. **What should I do next, and how?** The screen names the next step and the
   button that does it, says what happens after that, and never offers a
   button that would do harm at that moment (Save while Claude is still
   writing, say). A greyed-out button always says why it is grey.

How the console keeps it:

- **The next-step banner** at the top of every project page and draft page.
  `console/backend/nextstep.py` works out the one thing to do next (or what is
  running), with its button and how long it takes; `NextStep.tsx` draws it.
  The project page refreshes it every few seconds, and the home page shows each
  project's next step on its card.
- **Jobs say how long they take.** Every background job carries `expect` (how
  long it usually takes), `expect_max` (seconds; past it the panel says it is
  taking longer than usual), `then` (what happens when it finishes and what to
  do then) and `limit` (when it gives up). `JobPanel.tsx` shows all of them,
  and for a build, which ticket it is on ("ticket 2 of 5").
- **Build estimates come from history**: `factory.build_estimate` uses how long
  Claude-built tickets really took on this computer (their attempts only: time a
  run spends paused for review never counts), this project's own tickets once it
  has five, else every project's, plus about 2 minutes to finish the run. The
  runner keeps the history in `work/build-times.json`, so it outlives deleted
  projects. With no history yet: 2 to 5 minutes a ticket.
- **The backend refuses what the screen would not offer**: a draft cannot be
  saved while Claude is still writing it, or while it has no tickets.
- **Modules follow the rule too**: a module's layer says what it needs next
  through `next_step` and `draft_next_step`, and its jobs say how long they
  take (module API 1.2, see `core/modules.py`).

When you add or change a screen, check each of its states against the three
questions; when you add a background job, give it `expect`, `then` and `limit`.

## What it does

- **Projects**: every project in `projects/`, with its units, batches and tickets.
- **Tickets**: each ticket in plain English with every part explained; edit the
  YAML and the gate re-checks it on save; the evidence from every build attempt
  (checks, logs, Claude's summary, the code changes).
- **New project**: give a name and a description; Claude drafts the project
  (units and a batch of tickets) following `console/backend/planning_guide.md`.
  Review, edit or ask for a revision, then save. Drafts live in `work/drafts/`.
- **New batch**: describe more work for an existing project; Claude drafts the
  tickets; you review and add them.
- **Build**: create the project's repository, run a batch (Claude, or the
  fixture / noop builders for testing), follow progress, approve at pauses,
  see why a ticket failed, merge finished work. Building a batch while other
  work in the project is built but not merged shows a warning instead of the
  Build button: merge it first, set its run aside (you will not merge it), or
  build anyway.
- **Demo it**: the merged work in a fresh copy (work/demos), rebuilt, on a new
  web address so it starts from its own demo data, opened full screen in
  Safari, with the demo steps beside it (`console/backend/demo.py`).
- **Tidy up**: old working copies, unfinished drafts, demo copies and leftover
  files to the Trash, each with why it can go (`console/backend/tidying.py`).
- **Delete**: a project at any stage (Settings tab, or the page of a project
  that no longer loads): stops what is running, removes its records, drafts and
  working copies, and optionally its code repository (only when that is safe),
  into the Trash. Drafts can be discarded even while Claude is writing them.
- **Run it**: start what a unit built and open it in the browser, from a run's
  copy of the code or the merged work (`console/backend/previews.py`; a unit's
  `serve:` setting, or a Vite app with none). It starts by itself when a run
  started here pauses for review or completes, and says what it is doing, how
  long it takes, and where it is running. Apps are not jobs: they run until
  stopped and never hold up a build. They stop with the console (Ctrl+C,
  `--restart` or kill); any left by a console killed outright are stopped the
  next time it starts (`work/previews/running.json`).
- **Outputs**: where the code, artifacts and settings are, with Show in Finder,
  a file browser for the project repository, and its recent history.
- **Report cards**: each run's PDF report card, from the batch page (with a
  button to make it again) and the Runs tab.
- **Guide**: how the factory works, its limits and where everything lives.
- **Modules**: optional layers (see `modules/`) appear as an extra project tab,
  sections on ticket and draft pages, and an option on the new-project page.
  A module describes these screens as blocks (`console/web/src/components/ModuleBlocks.tsx`
  draws them), so adding a module needs no web build.

Everything it does goes through the same files and commands as the terminal
tools (`core/ticket_check/dor_check.py`, `core/runner/run_batch.py`), so you can
mix the console and the terminal freely.

## Layout

```
console/server.py            start command
console/backend/             Python API (standard library HTTP server)
  factory.py                 reads projects, tickets, runs, artifacts; edits files
  jobs.py                    background jobs: runs, resumes, merges, repository set-up; each says how long it takes
  nextstep.py                what to do next on a project or draft (the banner at the top of those pages)
  deleting.py                deleting a project at any stage (to the Trash)
  tidying.py                 Tidy up: what the factory no longer needs, to the Trash
  demo.py                    Demo it: a fresh copy of the merged work, full screen in Safari
  previews.py                Run it: starting what a unit built, on this computer, until it is stopped
  drafts.py                  Claude drafting of projects and batches
  planning_guide.md          the rules Claude follows when drafting
  http.py                    routes, including the routes modules add
  module_api.py              what a module's console code may call (part of the module API)
console/web/                 React app (Vite + TypeScript); dist/ is the built app
console/testing.py           helpers for end-to-end tests, also used by modules' tests
console/tests/               end-to-end API tests with a stand-in for Claude
```

## Changing the web app

The built app in `console/web/dist` is what the server shows, so you do not need
Node to use the console. To change the app:

```
cd console/web
npm install
npm run dev
```

`npm run dev` serves the app with live reload on http://localhost:5173 and
forwards API calls to the console server, which must be running. When done:
`npm run build`.

## Tests

```
.venv/bin/python -m pytest -q console/tests modules/acceptance/tests
```

`console/tests/test_console.py` tests the console itself and
`console/tests/test_modules.py` the module system, with small modules the tests
write themselves. Neither depends on any module in `modules/`.
