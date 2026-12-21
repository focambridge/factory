# factory

A software factory driven by tickets. You describe what you want built; the
factory turns it into small, testable tickets, has Claude Code build them one at
a time, and checks every ticket with its own tests before it counts. You review
and merge the result. Everything can be done from a web console.

## Quick start

**You need:** a Mac or Linux machine, `git`, Python 3.10 or later, and a Claude
account. Node is not needed to use the factory; only the projects it builds may
need it.

### Step 1. Set up Claude Code (once per computer)

The factory does all its drafting and building through **Claude Code**: the
`claude` command in Terminal. Without it the console still opens, but nothing
can be drafted or built.

1. Install it:

   ```
   curl -fsSL https://claude.ai/install.sh | bash
   ```

   (On a Mac with Homebrew, `brew install --cask claude-code` works too.)

2. Open a **new** Terminal window and check that the command is found:

   ```
   claude --version
   ```

   It should print a version number. If it says `command not found`, follow
   [Fix your PATH](https://code.claude.com/docs/en/troubleshoot-install.md#command-not-found-claude-after-installation).

3. Sign in, once:

   ```
   claude
   ```

   Follow the prompts to log in with your Claude account. When Claude's prompt
   appears, type `/exit`. Usage counts against your Claude plan; to pay per use
   with an API key instead, see [Signing in to Claude](#signing-in-to-claude).

The Claude desktop app is not enough on its own: it includes Claude Code but
does not add the `claude` command to Terminal, and that command is what the
factory runs.

### Step 2. Install and start the factory

In a Terminal window opened **after** step 1:

```
git clone https://github.com/focambridge/factory.git
cd factory
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install webkit
.venv/bin/python console/server.py
```

The console opens at http://localhost:8765. Leave that Terminal window open
while you use it. **Ctrl+C** stops it (Ctrl+Z only pauses it, and a paused
console keeps the port busy).

The `python3 -m venv`, `pip install` and `playwright install` lines are a
one-time setup (run `pip install` again only if `requirements.txt` changes).
`playwright install webkit` downloads Safari's engine (about 100 MB) for the
demo check, which opens every DEMO READY app in it after a run; without it the
factory works the same and the check says it was skipped. After that, start the
console from the factory folder with just:

```
.venv/bin/python console/server.py
```

If a console is already running, or was paused with Ctrl+Z, it says so. To
stop that one and start a new one in its place (for example after pulling new
code), run:

```
.venv/bin/python console/server.py --restart
```

### Step 3. Make your first project

The factory starts with no projects. Click **+ New project** and fill in both
boxes:

- **Project name**: starts with a letter, then only letters, digits, `_` or `-`.
  **No spaces**: `Quiz_Builder`, not `Quiz Builder`.
- **What should it do?**: at least 30 characters; a sentence or two.

The **Draft the project with Claude** button stays grey until both are right.
Ticking an optional layer changes its label (for example to **Draft the
acceptance spec with Claude**); it is the same button with the same rule.

Click it. Claude drafts the project and its tickets (2 to 6 minutes); review,
edit or ask for changes, save, create its repository, and build it. With the
acceptance layer ticked there is one more step first: Claude drafts the
acceptance spec, you approve it, and only then does Claude draft the tickets
(another 2 to 6 minutes) that you review and save.

You never have to guess what comes next: a banner at the top of every project
and draft page says what is happening, how long it usually takes, and what to
do next, with the button that does it.

### If something does not work

| What you see | What to do |
| --- | --- |
| The Draft button is grey | The line under the button says what is missing: usually a space in the name, or a description under 30 characters. |
| A yellow note: *Claude Code is not installed on this computer* | The console cannot find `claude`. Do step 1, then stop the console (Ctrl+C) and start it again from a new Terminal window. |
| Drafting starts, then fails | Run `claude` in Terminal. If it asks you to log in, do so, type `/exit`, and draft again. |
| Terminal says the console *is already running*, or *Address already in use* | An older console is still running, or was paused with Ctrl+Z. Run `.venv/bin/python console/server.py --restart`: it stops the old one and starts this one. |
| A yellow note: *The factory's code has changed since this console started* | The console is running the old code (for example after a `git pull`). Run `.venv/bin/python console/server.py --restart`, then reload the page. |

**Your projects are yours:** the `projects/` folder is not shared through git,
so the projects you make stay on your machine.

**Deleting a project:** at any stage, from the project's **Settings** tab (or
from its page, if its settings no longer load). It removes the project's
tickets, settings, runs, evidence, drafts and the factory's working copies,
stopping anything running for it first. Its code repository is kept unless you
tick "Also delete the code repository". You type the project's name to
confirm, and the folders go to the Trash, so you can get them back until you
empty it. A draft that has not been saved yet is thrown away with **Discard
draft**, even while Claude is still writing it.

**Where things go:** each project's code is created in its own git repository
next to the factory folder (for example `../My_Project`). The factory folder
keeps the tickets, settings, run records and the evidence for every ticket.
The console's **How the factory works** page explains everything in detail.

## Report cards

Every run makes a PDF **report card** when it stops (completed, paused for
approval, or failed): `projects/<project>/reports/<run-id>.pdf`. Open it from
the batch page or the project's Runs tab in the console. It has:

- the project's name and description, what is being built, and the date and time
- **How to use it**, near the start: what to install, the steps with exact commands, examples
- the run's tickets in plain English: **why** each was written, **what** it
  contributes, what it includes and leaves out, how it is **validated** (each
  acceptance criterion and its result), the **tests** and checks the factory
  ran, and the **coding constraints** it had to follow
- **How it works**: a functional diagram, an explanation of the code and a map of the main files
- sections from the project's modules (e.g. the acceptance spec), and the run's details

Claude reads the run's code (read-only, with the run's sign-in) to write How to
use, How it works and the diagram; that costs roughly $0.20 to $1 a report and
is reused while the code is unchanged. Without Claude (a test builder, or
`reports.narrative: none` in `config/factory.yaml`) the report is still made,
with those parts from the README and the project's settings. To make one again:

```
.venv/bin/python core/report/report_card.py projects/<project>
```

(`--run <run-id>` for an older run, `--no-claude` to skip Claude.)
`run_batch.py --no-report`, or `reports.auto: false`, turns them off.

### In the project's repository

When a run **completes**, the factory adds one more commit to the run's
branch, so these reach the base branch with the tickets when you merge:

- `report-cards/<run-id>.pdf`: the run's report card.
- The unit's **built output**, if its `unit.yaml` says what to publish: for
  example a web app's `dist/` copied to `docs/`, ready for GitHub Pages or any
  static host. The unit's build command runs first, so the copy matches the
  last ticket's code.
- A highlighted block at the top of the repository's `README.md` linking the
  latest report card and the built output. A README is made if there is none;
  later runs replace the block, never repeat it.

```yaml
# services/web/unit.yaml
publish:
  output: dist     # the folder the unit's build makes
  to: docs         # where it goes in the repository (default site/<unit>)
```

The `to` folder must be outside every unit's folder. Paused and failed runs add
nothing, so they can still be resumed. Turn parts off under `repository:` in
`config/factory.yaml`.

## Run it: try what was built, on this computer

The console can start what a unit built and open it in your browser: from a
run's own copy of the code (to try it at a review pause or before you merge)
or from the merged work. Use **Run it on this computer** on a project's
Overview tab, or the panel on a batch page when a run pauses for review or
finishes.

- **A Vite app needs no settings.** If the unit's `package.json` has a
  `preview` script that uses vite, Run it installs its packages (only when
  `node_modules` is missing), runs the unit's build command, then
  `npm run preview -- --port <port> --strictPort`. With only a `dev` script it
  starts the dev server instead.
- **Anything else** says how it runs in its `unit.yaml`:

  ```yaml
  # services/api/unit.yaml
  serve:
    command: node server.js   # keeps running; {port} becomes the port the console chose, and PORT is set
    build: true               # the unit's build command first (the default); false: none; or a command
    port: 4173                # first port to try; the next free one is used
    path: /                   # the page to open
  ```

- **It starts by itself** when a run started from the console pauses for your
  review or completes (`previews.auto_start` in `config/factory.yaml`), and the
  next-step banner says where it is running.
- It keeps running until you press Stop, start another copy of the same unit,
  continue the run, delete the project, or stop the console. The runner's rules
  apply: cloud and Claude credentials are removed from its environment, and
  `runner.forbidden_commands` are refused.
- Do not put a command that keeps running (such as `npm run dev`) under a
  unit's `commands:`: the runner runs every one of those on every ticket and
  waits for it to finish. That is what `serve:` is for.

Each unit runs on its own; starting several units of one project together, in
order, is not done yet.

## Optional modules

The factory works from a description and tickets alone. **Modules** are extra
layers you can add on top, each a self-contained folder in `modules/`. A project
uses one by listing it in its `project.yaml`:

```
modules: [acceptance]
```

Projects that do not list a module never see it. Delete a module's folder and
the factory still runs; a project that still lists it is refused with a clear
message. The console shows each module's screens (as a project tab, on tickets
and drafts) without any change to the web app.

| Module | What it adds |
| --- | --- |
| `acceptance` | An **acceptance spec** between the description and the tickets: a glossary and domain model (DDD), features with Given/When/Then scenarios (BDD), domain rules proven by unit tests, and architectural and financial constraints. Tickets link to it and are built **test-first** (TDD). See `modules/acceptance/README.md`. |

A module could equally live in its own git repository, cloned into
`modules/<name>`: the core has no code specific to any module, and its own
tests pass with the `modules/` folder empty.

### Writing a module

```
modules/<name>/
  module.yaml       name, title, description, version, requires_api: "1.2"
  __init__.py       MODULE = MyModule()   (a subclass of core.modules.FactoryModule)
  tests/            the module's own tests
```

- **Hooks.** Override the `FactoryModule` methods you need: extra ticket
  fields, gate checks, files committed at the start of a run, phases within an
  attempt (e.g. tests first, then code), checks after the build, spend limits,
  builder prompt lines, and console screens, routes and drafting steps. The list
  is at the top of `core/modules.py`.
- **The module API.** A module calls only the hooks' arguments, the functions
  under "The core API for modules" in `core/modules.py` (load a project, its
  tickets, run records, ticket reports, gate limits...), and, in its console
  code, `console/backend/module_api.py`. Everything else in the factory may
  change.
- **Versions.** `core/modules.API_VERSION` (now `1.2`) names that promise. A
  module says which version it was written for with `requires_api`; it loads
  when the major number matches and its minor number is not newer. Additions
  to the API raise the minor number, changes that can break modules the major.
  A module that cannot load is shown with the reason on the console's guide
  page, and the gate refuses projects that use it.
- **Tell the person what to do next** (API 1.2). Every console screen says what
  is happening, how long it takes, and what to do next and how (see "The rule
  for every screen" in `console/README.md`). If your layer adds a step (a spec
  to approve, say), return it from `next_step(project)` and
  `draft_next_step(draft_dir, meta)`; it then appears in the banner at the top
  of the project and draft pages. Give every background job you start how long
  it takes and what follows: `module_api.start_job(..., expect=, then=, limit=)`.
- **Report cards** (API 1.1): `report_blocks(project, run_state)` adds a
  section to each run's PDF, drawn from the same blocks as console screens.
- **Console screens** are lists of blocks (headings, text, tables, code,
  notes, file editors, action buttons) returned by the module and drawn by
  `console/web/src/components/ModuleBlocks.tsx`, so no web build is needed.
- **Tests.** `console/testing.py` starts the console on a temporary copy of the
  factory with only your module and a stand-in for Claude. See
  `console/tests/test_modules.py` for a small module that uses most hooks, and
  `modules/acceptance/tests` for a full one. Name test files
  `test_<module>_*.py` so they never clash with the core's or another module's.

## Factory console

The web interface for everything below: projects, tickets, drafting new projects
with Claude, building, approving, running what was built, merging and outputs. Every screen says what is
happening, how long it takes, and what to do next. See `console/README.md`,
including "The rule for every screen".

## Projects, services and integrations

A project is **one git repository** made of units:

- **services**: largely self-contained pieces (a React front end, an AWS datastore, a messaging system)
- **integrations**: the wiring that connects services (docker compose, Kubernetes, or something else)

A project can be as small as a single service with no integration and no
containers, or many linked services. The factory mirrors the repository:

```
projects/<project>/
  project.yaml                     workspace repo, base branch, default platform, optional stages
  services/<unit>/unit.yaml        kind, packaging, technical defaults, contracts
  services/<unit>/tickets/<batch>/
  integrations/<unit>/unit.yaml    kind, the services it connects, platform
  integrations/<unit>/tickets/<batch>/
  artifacts/<ticket-id>/           report.json, changes.patch, ticket.yaml, logs/
  runs/<run-id>.json               run record
```

A unit's code lives in the same folder of the repository (`services/<unit>/`)
unless `unit.yaml` sets `path`. `path: .` lets a single-unit project use the
repository root. Ticket paths are relative to the unit folder, and a ticket can
never change files outside its unit.

**Contracts.** A service lists the contracts it `provides` (an OpenAPI spec, a
JSON Schema, an event schema...) and the ones it `uses` from other services.
Services never depend on each other's code, only on contracts. The gate refuses
a `uses` that nothing provides, warns when a service uses another but no
integration connects them, and warns when a ticket may change a contract that
other units use.

**Done means merged.** The factory never merges. A ticket counts as done for
other batches once its commit (trailer `Factory-Ticket: <id>`) is in the base
branch, whether by merge, fast-forward, rebase or squash. A ticket blocked by
one outside its batch is refused until that one is merged.

**Merge before the next batch.** A new run starts from the base branch, so
work an earlier run built but nobody merged (a finished run, one paused for
review, or the built part of a failed one) is not in it: the new batch would be
built without it, and the two branches clash when the second is merged. So a
new run does not start while such work exists (`core/unmerged.py`). The
console's Build button turns into a warning naming that work, with *Merge it
now*, *Won't merge it* (sets the run aside: it stops counting, its branch
stays, undo on its batch page) and *Build anyway, without it*. In the
terminal, `run_batch.py` prints the same and stops; `--build-anyway` builds
regardless, and the run's report card says what it was built without.

**Demo it.** The **Demo it** button (on the project page and its home card) shows
what is merged, as fresh as the first time: it makes a fresh copy of the base
branch in `work/demos/<project>` (files the app saved are removed; installed
packages are kept, so the second demo is quick), builds it, starts it on a web
address no app has used before (so the browser holds no saved data, offline
cache or service worker for it), and opens it in a new Safari window, full
screen. The demo steps from the unit's `demo-steps.yaml` (or the README's "Demo
in 2 minutes" section) are on the demo page, to tick as you present. Full
screen needs Terminal to be allowed under System Settings > Privacy & Security >
Accessibility (Safari asks once whether Terminal may control it); without
that, the page tells you to press Control-Command-F.

**Tidy up.** The **Tidy up** page (in the menu) moves what the factory no
longer needs to the Trash: working copies of runs that are merged, set aside or
replaced, drafts Claude did not finish or for projects that no longer exist,
old builds of the console's page and files left from copying. Each item says
why it can go, and anything holding unmerged or unsaved work, or in use, is
kept. Saved drafts and demo copies are offered unticked.

**Stages** (optional) give a build order, e.g. services first, then
integrations. The gate warns when an earlier stage has unmerged tickets.

## Starting a new project

```
cp -R templates/project projects/<project-name>
```

Then follow `projects/<project-name>/README.md`: point `project.yaml` at a git repo,
name the first unit, and write tickets from the example ticket in its `batch-1`.

## Layout of the factory

```
config/factory.yaml     paths, gate limits, runner settings
schema/                 ticket, project and unit JSON Schemas; ticket template
templates/project/      a project to copy for new projects
core/project.py         project model shared by the gate and the runner
core/ticket_check/      Definition-of-Ready gate (dor_check.py)
core/runner/            batch runner (run_batch.py), builders, and what a completed run adds to the repository (publish.py)
core/report/            PDF report cards (report_card.py; content, narrative, diagram, pdf)
core/modules.py         loads optional modules and defines their hooks
modules/                optional modules, e.g. acceptance/
work/                   run worktrees and demo workspaces (git-ignored)
```

## Signing in to Claude

Quick start step 1 covers the usual case. The terminal tools below do the same
as the console.

The default builder is Claude, through the Claude Code CLI (`claude`). It signs
in one of two ways, set in `builder.auth` in `config/factory.yaml` or per run
with `run_batch.py --auth`:

- `subscription` (the default): the Claude account you signed in with by running
  `claude` (Quick start step 1). Usage counts against your plan.
- `api_key`: set `ANTHROPIC_API_KEY` in your shell, or store the key in the
  macOS Keychain and name the item in `builder.claude.api_key_keychain_service`.
  Each ticket's report shows its cost.

The key never goes in the factory's files, and project commands never see it.

## Check a batch

```
.venv/bin/python core/ticket_check/dor_check.py projects/<project>/services/<unit>/tickets/<batch>
```

## Run a batch

```
.venv/bin/python core/runner/run_batch.py projects/<project>/services/<unit>/tickets/<batch>
```

1. The gate validates the batch and the project. If anything fails, nothing runs.
2. A git worktree is created on `factory/<unit>/<batch>/<timestamp>` from the
   base branch. Your own checkout is not touched.
3. Tickets run in sequence order, each building on the previous ticket's commit.
   Each attempt: reset to the last good commit, build, check the changed files
   stay inside the unit and its `affected_paths`, run `technical.commands` from
   the unit folder, then check every acceptance criterion.
4. A passing ticket is committed (only the builder's changes) and its artifact
   written. A ticket that fails `runner.max_attempts` attempts stops the batch.
5. A ticket with `human_approval_required: true` pauses the batch. Review it, then
   `run_batch.py <batch> --resume <run-id> --approve <ticket-id>`.
6. Review the branch and merge it into the base branch yourself.

Commands run without cloud credentials. Commands matching
`runner.forbidden_commands` (terraform apply, kubectl apply...) are never run,
except where `runner.allowed_commands` permits them, e.g. kubectl against a
local `kind-` or `k3d-` cluster context.

## Demos

The repository ships no projects. The console's tests include a small demo
project that builds with the fixture builder, without Claude. To try the
factory that way, copy it into `projects/`:

```
cp -R console/tests/fixture_project/demo projects/demo
```

Then in the console: open demo, **Create repository**, open `calc / batch-1`,
choose the **fixture** builder and **Build this batch**.

## Builders

- `claude` (default): Claude Code run headless in the unit folder of the run's
  worktree. Its prompt holds the ticket (with unit defaults), the unit's
  contracts and, on a retry, why the previous attempt failed. It may edit files
  and run the commands in `builder.claude.allowed_tools` plus the ticket's own
  commands; everything else is denied. It never commits. The prompt, Claude's
  output stream, turns and cost are saved in each attempt's logs and report.
  `max_cost_usd_per_ticket` stops further attempts once spent.
- `fixture`: copies prepared files from `<project>/fixtures/<ticket-id>/` into the
  unit folder (with optional `attempt-N/` subdirectories). For testing the factory.
- `noop`: changes nothing.

Whatever the builder, the runner verifies the result itself: scope, commands and
every acceptance criterion, plus any checks the project's modules add.

## Tests

```
.venv/bin/python -m pytest -q console/tests modules/acceptance/tests
```

`console/tests` tests the core, including the module system (with throwaway
modules); each module tests itself in `modules/<name>/tests`.
