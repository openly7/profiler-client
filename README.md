# profiler-client

Prepare your AI agent traces for the AI Agent Profiler on your own machine.
`profiler-client` turns your agent traces into a dataset that keeps what the profiler measures (which operations ran, how often the same
input repeated, tokens, latency, cost) and drops or pseudonymizes everything
that identifies you, your projects or your data.

Only its page, `profiler-client app`, opens a network connection: when you press
Send, when you ask it to install a package, and when you connect your own LLM.
You look at the result before anything is sent.

## Install

Python 3.10 or later; the only dependency is pydantic (and `mcp`, only if you
use the [`mcp` command](#ask-your-coding-agent-about-a-report)). Install a release from
GitHub in a folder of its own, `openly7-client`, and start its page. This works also where
the system refuses a plain `pip install` (`externally-managed-environment`), and nothing
has to be on the PATH.

**Windows** (PowerShell or Command Prompt)

```
py -m venv openly7-client
openly7-client\Scripts\python -m pip install https://github.com/openly7/profiler-client/archive/refs/tags/v0.75.0.tar.gz
openly7-client\Scripts\profiler-client app
```

**Mac** (Terminal)

```
python3 -m venv openly7-client
openly7-client/bin/pip install https://github.com/openly7/profiler-client/archive/refs/tags/v0.75.0.tar.gz
openly7-client/bin/profiler-client app
```

**Linux**

```
python3 -m venv openly7-client
openly7-client/bin/pip install https://github.com/openly7/profiler-client/archive/refs/tags/v0.75.0.tar.gz
openly7-client/bin/profiler-client app
```

Next time, only the last line is needed, from the same folder. Below, commands are written
as `profiler-client`: type `openly7-client\Scripts\profiler-client` on Windows and
`openly7-client/bin/profiler-client` on Mac and Linux. To update, run the same lines with
the new version.

- **`py` or `python3` isn't found, or pip says the package requires a different Python:**
  install Python 3.10 or later from [python.org](https://www.python.org/downloads/). The Python that comes
  with Apple's developer tools can be too old.
- **Ubuntu or Debian says `ensurepip is not available`:** run `sudo apt install python3-venv`, then start again.

Or download the wheel and its checksum from
[openly7.com/downloads](https://openly7.com/downloads). The
[user manual](https://openly7.com/docs/manual) goes from here to a report, step by step. To
work on the client itself, install it from a clone (see Development).

**Hardware:** a 64-bit processor, 4 GB of memory and 1 GB of free disk space. For traces
over 50 MB, 8 GB of memory, and over 150 MB, 16 GB (those need `prepare --max-mb 300` when
the prepared copy passes the upload limit). Preparing traces on the `app` page on Linux took
1.2 GB of memory for 58 MB, 3 GB for 143 MB and 6 GB for 287 MB, and the prepared copy was
about twice their size (it depends on the traces). The memory of the whole computer is an
estimate, with room for the system and a browser.

## Use

```
profiler-client app   # opens a page on this computer: choose files, prepare, send, see the report
profiler-client app ~/traces   # the same page, with a file, ZIP or folder already prepared
profiler-client check ~/.claude/projects/<project>/*.jsonl   # what the analysis can find, before preparing
profiler-client prepare ~/.claude/projects/<project>/<session>.jsonl -o analysis-ready
profiler-client prepare ~/.codex/sessions/2026/10/18/rollout-*.jsonl -o analysis-ready
profiler-client prepare spans.json --keep-names -o analysis-ready
profiler-client inspect analysis-ready
profiler-client validate analysis-ready
profiler-client open report.json
profiler-client names report.json    # the pseudonyms and your names for that report, as a JSON file; never uploaded
profiler-client forget report.json   # delete the local name list and kept reports for that dataset
profiler-client mcp --allow ~/reports   # for a coding agent to start, see below
profiler-client version   # or profiler-client --version
```

`app` opens a page in your browser that runs on this computer. On it you
choose your trace files (as many as you like, a folder, or a ZIP; they make
one report), set the options (names sent as they are, and "Include a
fingerprint of what the model read (no text is sent)"; both off by default), check the summary, paste
a client token from the Openly7 site and send. The page prepares the files
exactly like `prepare`, uploads only the sealed `events.jsonl`, waits for the
report and shows it with your names restored, as `open` does. It looks like the
report page on the Openly7 site: a side menu holds New report, My reports, the open report's
parts, Download JSON, Print and About, which says the client's version. In a wide
window the menu stays open until you close it, and your browser remembers that
you did. It listens on
127.0.0.1 only, on a random port, and the address it prints carries a
one-time token that the page swaps for a cookie; any other host, origin or
request without that cookie is refused. The token you paste is held in memory
only. Your files are copied to a temporary folder that is deleted after
preparing, and the prepared dataset is deleted when the app exits (Ctrl-C).
The report stays in My reports. An
app that is interrupted, for example killed, or on Windows ended by a sign-out
or shutdown, can leave the folder behind; the app deletes it the next time it
starts. Each folder records the app process that made it, so a folder of an app
still running is kept; a folder that can't be matched to an app (for example
one left by a client before 0.40.0) is kept, and the app prints the command to
delete it.

**Agent flow** draws the map of which agent hands work to which, with the calls and
the cost of the work on each path. Click an agent to see only its work. When Openly7
has turned them on for your account, a report has two more screens under it.
**Conversations** shows what each request of a conversation sends again, all agents
together; it appears only when a conversation has a second request. **Expensive
runs** compares the 10% of runs that cost the most with a typical run, and says which
steps make the difference. They explain a cost and add nothing to the savings. They
are off by default.

**My reports** in the menu lists the reports kept on this computer, with each
one's name and the date it was made. Every report `app` makes or `open` opens
is kept, in `~/.local/share/profiler-client/reports/`, outside the installed
package, so they are still there after you update the client. Press one to see
it with your names again; Analyze and a connected coding agent then work on it.
A report starts with the name of its trace files (or of its workflow, when the
file name says nothing, as with a session's id); Rename changes it. Delete
removes the report from this computer, with your decisions about it and its
task for a coding agent. It doesn't touch the Openly7 site.
A report is saved by itself when it is ready, also when you closed its page, as
long as the app is running. To bring in a report you downloaded earlier, open it
once with `profiler-client open report.json`; it is listed by the file's date.
A client before My reports kept only the last report shown, and that one is
added by itself. Reports are never deleted on their own, and the page says how
much space they take.

**Compare two reports**, on My reports, puts two kept reports of one workflow next
to each other, before and after a change: the cost and the calls of a run, the
share of runs with a failed tool call, and the steps whose cost changed. Pick the
step that says a run did its job, such as an approval, and it says whether as many
runs still reach it. Mark the fixes you made, and it shows the saving the first
report expected next to the one measured. It answers only when the numbers allow
it: each report needs at least 25 runs, a share of runs counts as the same when the
whole 95% range of the difference is within 2 points, and otherwise it says that it
can't tell yet. Costs are compared only when both reports have them for nearly all
model calls. It can't say that the change caused the difference, or that an
answer was right. Steps are matched by their names, so it needs the name lists of
both datasets on this computer, or one kept key for both. An agent's model calls
without a name of their own are compared together. It is worked out on this
computer and sends nothing. Compare is off by default: Openly7 turns it on for an
account, and it appears for the reports fetched from then on. A report from before
it was added has only its cost and calls to compare.

`--server` picks another Openly7 address, `--port` a fixed port,
`--no-browser` just prints the address and `--prices-file` gives prices per
model, as for `check`, instead of the page's two price boxes.

`check` reads your raw traces in memory and prints the grade the server will
give them, which findings the analysis can make from them (and which it
can't, and why), and what to turn on or collect to get more. It writes
nothing, keeps no key or name list and opens no connection. Its output holds
only counts, shares and thresholds, so it is safe to send to support; add
`--names` to list workflow and file names. `--prices IN,OUT` ($ per 1M input
and output tokens) shows what cost estimated from tokens would allow; price
models apart with `--prices MODEL=IN,OUT`, once per model (a bare `IN,OUT`
is then every other model), or with `--prices-file prices.json` holding
`{"gpt-5": [1.25, 10], "*": [3, 15]}`. A model is named as the trace names
it, and one no price covers is counted (named with `--names`).
`--json` prints one object, and `--min-grade B` exits 1 when a workflow
grades below B. `prepare` prints the same summary when it finishes.

The server refuses a prepared file over its upload cap, and `prepare` makes
the file about 1.8 times the size of the raw traces. `prepare --max-mb N`
keeps the output to N MB: for each workflow it keeps the newest whole runs
that fit and drops the older ones, never cutting a run in half (the analysis
looks for repeats across runs, and half a run gives false sequences), then
prints one line such as `kept the newest 1,200 of 3,600 runs (287 of 862 MB)
to fit --max-mb 300`. A run is a session (one trace). Its age is its file's
modification time, then its place in the file, so copying or unzipping the
traces without keeping the times (`cp` without `-p`) changes which runs count
as newest. Names kept with `--keep-names` are listed in the seal only when a
kept run uses them. Without `--max-mb` nothing changes. `check --max-mb N`
says when the prepared dataset would be over N MB and suggests the option.
The report covers only the kept runs, and dollar figures are not scaled up.

### Say which tools write

The report never counts a saving from repeating a tool that writes, which means it
changes something, such as sending a letter. The client guesses it from the tool's name
(`send_letter`, `update_status`), and a guess can be wrong, so you see the list and correct it:

- In `app`, the **Check and send** step shows a table of your tools: what each does, how
  we know, and whether you approved it. Change a row, approve it, or **Approve all**.
- `prepare` shows the same table when you run it in a terminal. Type `2 read` or
  `1 4 write` to correct it, and press Enter to approve. `--yes` skips the question, and
  outside a terminal (a script, CI, a coding agent) nothing is asked and no tool is named.
- Both can load a list from a file: **Load a list from a file** on the page, or
  `prepare --tools tools.csv`. It has one tool on each line, by the name in your traces:

```
send_letter
print_label,write
update_view,read
```

A name alone means that it writes. A tool you don't approve goes as the client guessed it, and
one it can't guess stays unknown: the report shows its repeated calls and doesn't count them.
When the trace itself says that a tool changes something, that stays. Your answers are kept on this computer for the next
time, by the tools' real names; `profiler-client forget --all` deletes them.

`prepare` saves a pseudonym-to-name list for the dataset in a private local
directory (`$XDG_DATA_HOME/profiler-client/names/`, `~/.local/share/...` by
default), outside the dataset directory — so it is never uploaded. On Mac and
Linux it is mode 0600; on Windows it has only the access of your user folder
(see [`docs/what-is-sent.md`](docs/what-is-sent.md#kept-on-this-machine-only)).
It holds names, including the project folder's name (the workflow of a Claude
Code or Codex session, never its full path), plus the values of your event
log's input fields that take at most 20 short values (a band, a status, a
flag), so a report can say `defect_band=<1%`. Outputs, ids, prompts and every
other input are never written. Use
`--no-name-list` to skip saving it, and `profiler-client forget <report.json>`
(or a dataset hash, or `--all`) to delete it, together with the reports about
that dataset in My reports.

After downloading a report JSON, `open` writes a local HTML copy with matching
names restored, owner-only on Mac and Linux (mode 0600; on Windows it has the
access of the folder it is written to); no report data is sent anywhere. It
restores only from the list for that exact dataset, says how many pseudonyms it
couldn't match, and — since the HTML holds your real values — keep it local
rather than re-uploading or sharing it.

The page has a light and a dark theme. It follows your system setting until you
press the sun/moon button at the top right; your browser then
remembers that choice (only the word `light` or `dark`, in its local storage for
the page). Printing and PDFs always use the light theme.

`names` exports the same names as a name map (`report.names.json`, owner-only on
Mac and Linux) for that report's datasets only. The file stays on your machine. The
report page on the Openly7 site shows pseudonyms only and has no place to load it: to see
your names, use `open` or `app`.

### Ask your own LLM about a report

In `profiler-client app`, choose **Analyze** in the menu, pick your LLM and
press Connect. Then ask about the report you opened last: what to fix first,
where the money goes, what several fixes save together. It works with
Anthropic, OpenAI, Google Gemini, Azure OpenAI, Amazon Bedrock, a model on your
computer (such as Ollama) and any other LLM or company gateway that speaks
OpenAI's API. The model must be able to use tools. Pick it from the list, or let
the page ask your provider for every model your key can use. For Anthropic, OpenAI,
Azure OpenAI and Gemini you can also choose how much the model reasons.

The page offers questions that fit the report, such as what its costliest loop between
agents costs. They are written on your computer, and one is sent only when you pick it.

The chat goes straight from your computer to that LLM, and you pay for its
tokens. The LLM gets codes such as `h:1a2b3c4d5e6f` instead of the report's
names, and the page puts your names back in the answer. **What your LLM sees**
shows exactly that. What you type that isn't a name in the report goes as you
typed it. The key is held in memory only. The details are in
[What the client can send](docs/what-is-sent.md#analyze-what-your-own-llm-gets).

Under an answer, the page shows the findings it is about. Mark each one Good,
Check first or Not for us, with a note if you like. **Write the task** then makes
one text for your coding agent from the Good ones: what to change and where, in
which order, and what to check first. It has your real names, so the agent can find
the code. Copy it, or pick your project's folder and choose:

- **Approve & run in Codex**: your Codex makes the changes by itself, in a separate
  copy of the project on a new git branch. The page shows what it does, then what it
  changed and which findings it left out. **Keep** commits the changes to that branch,
  for you to merge; **Discard** deletes the copy and the branch. Your own copy isn't
  touched. It needs git, a project with everything committed, and a Codex whose
  [limits](docs/what-is-sent.md#approve--run-what-codex-can-do) work on your computer. Files that git ignores, such as
  `.env` or a virtual environment, aren't in the copy, so some tests may not run there.
- **Prepare to run**: your Claude Code or Codex opens on the task in a window of its
  own, finds the code and shows you a plan. It can't change a file before you say so
  there.

**Your coding agent**, the page's other tab, has the same chat with the Codex on
your computer, on the sign-in it already has. There Codex gets the report's tools
only, not your files. An older Codex that can't be limited like that is refused.

### Ask your coding agent about a report

`mcp` lets Claude Code, Codex or another coding agent on your machine read a
report and tell you what to fix first and where the money goes. It uses the
report you opened last in `app` or with `open`, unless you name another file.
It is an MCP server that the agent starts itself; it opens no connection, and it needs the optional `mcp` package,
which the page of `profiler-client app` can install for you:

```
openly7-client/bin/pip install "profiler-client[mcp] @ https://github.com/openly7/profiler-client/archive/refs/tags/<version>.tar.gz"   # Windows: openly7-client\Scripts\python -m pip install
profiler-client app   # then choose "Connect your coding agent" in the menu
```

What it answers **goes to the model behind the agent**. It shows
pseudonyms instead of your names unless you choose otherwise. **[The guide](docs/mcp.md)** has the steps for Linux, Windows and
Mac, the commands to connect it by hand, what to ask, what the agent sees, and one prompt that goes from your traces to
the report and its answers.

`prepare` reads only the files you name: directories and symlinks are
refused, and it prints the list before reading. Several files make one
dataset: an event log, OpenTelemetry, Langfuse or LangSmith trace that is cut
across files is put back together. A file that is empty, has no LLM or tool
calls, or has the same content as another is left out, and a note says so. Events whose id is in
more than one file are counted each time, with a warning. In `app`, a file that isn't a
supported trace is left out too, and the page lists every file left out
before anything is sent. It writes `events.jsonl` and
`manifest.json` into a new or empty directory. `events.jsonl` is the file you
upload: the profiler accepts only a file prepared by this client.

## Supported traces

Each file is JSON Lines or one JSON document, and its format is detected:

| Format | What it is |
| --- | --- |
| `claude-code` | Claude Code sessions, `~/.claude/projects/<project>/<session>.jsonl` |
| `codex` | OpenAI Codex CLI sessions, `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` |
| `otel` | OpenTelemetry OTLP JSON span exports with GenAI (`gen_ai.*`) or OpenInference attributes: LangChain, LlamaIndex, OpenLLMetry, Langfuse, Phoenix and most agent frameworks |
| `langfuse` | Langfuse exports from the UI or the public API: observations (one per record, or an API page `{"data": [...], "meta": ...}`) or traces with their `observations` |
| `langsmith` | LangSmith run exports: the runs the SDK's `list_runs` returns, dumped as JSON or JSON Lines (`child_runs` and `{"runs": [...]}` are read too) |
| `openai-chat` | OpenAI-style chat trajectories, `{"messages": [{"role", "content", "tool_calls"}, ...]}` |
| `events` | your own agent's event log in the profiler's event shape (`trace_id`, `run_id`, `workflow`, `event_type`, `node`, `tokens`, `cost`, ...), with the field aliases the profiler accepts |

## Your own step names

In your own agents' traces, the workflow, agent, node and tool names are
words you chose, so by default they are pseudonyms too, and the report shows
`h:…`. With `--keep-names` they stay readable, so findings are easier to act
on. Only single-word names (`fetch_diff`, `billing/nightly`) are kept; a
sentence or anything with spaces stays a pseudonym. A decision's selection or
a trigger is kept only when it is one of those names (`fetch_diff`); any other
word, such as the answer `refund`, stays a pseudonym. Inputs, outputs, ids,
commands and script names are never kept. Every kept name is listed under
`kept_names` in the manifest: check it with `inspect` before you send the
dataset. The lint accepts no other names.

## What leaves your machine

| Kept in clear text | Pseudonymized | Dropped |
| --- | --- | --- |
| Claude Code's and Codex's built-in tool names | project directory | prompts and replies |
| well-known programs and sub-commands (`git status`) | session, prompt, message, tool call, trace and span ids | tool output text |
| file types (`.py`) | MCP and custom tool names, your workflow and agent names (unless `--keep-names`) | your request text |
| `claude-*`, `gpt-*` and `o`-series model ids, Claude Code and Codex versions | script names, other programs and sub-commands | timestamps (durations are kept) |
| token counts, latency, cost, stop reasons | every tool input and every tool output | working directories |

The full clear-text vocabulary is in
[`src/profiler_client/policy.py`](src/profiler_client/policy.py). Any word not
on it becomes a pseudonym.
[`docs/what-is-sent.md`](docs/what-is-sent.md) lists, per option, what is
sent and what never leaves the machine.

A pseudonym is `h:` plus HMAC-SHA256 of the value under a secret key. Equal
values get equal pseudonyms, which is all the profiler needs to tell whether
an operation gave the same output for the same input. Your own event log's
input gets one pseudonym per field, so the profiler can tell which field
decides an answer; the field names are pseudonyms too unless you pass
`--keep-names`. This shows how many fields an input has and which calls share
a field's value, never the value itself. Other formats keep one pseudonym for
the whole input, so a custom tool's argument names never leave the machine. Without the key nobody
can check a guess. By default every `prepare` uses a fresh key that isn't kept,
so two datasets can't be linked. To compare datasets over time, pass
`--key-file ~/.config/profiler-client/key`. On Mac and Linux the file is
created with mode 0600; on Windows the key is encrypted for your Windows
account (DPAPI), so a copy is useless to another account or machine. A team
can share one key from its secret store instead, with `--key-env VAR` or
`--key-command COMMAND` (the key in hex, 64 characters, e.g. from
`openssl rand -hex 32`). The command's own error output is shown on the
terminal unchanged, so it must not print the key there. If you lose the key, you can
no longer compare; a key that can't be read is an error, never replaced by a
new one. [`docs/what-is-sent.md`](docs/what-is-sent.md#how-the-key-is-protected)
says what protects the key on each system and what it doesn't. The seal records a `key_id` that
names the key without revealing it: the server combines several datasets into
one report only when they share a key, and `open` restores names from each of
the datasets a combined report lists.

An LLM call's input is dropped by default, so the report can't tell whether
the model was asked the same thing twice. With `--llm-fingerprint`, "include a
fingerprint of what the model read (no text is sent)" (Claude Code, Codex and
chat trajectories; `--llm-inputs` is the old name), each LLM call also gets one pseudonym of
everything the model read in its conversation so far, with call ids and
signatures left out so a re-run of the same conversation matches. The text
itself never leaves your machine, and the manifest records `llm_inputs`.
Two calls match only if their whole conversation matched up to that point, so
this finds repeats across re-runs of the same task, not inside one growing
chat. Claude Code transcripts don't hold its system prompt.

Before writing anything, `prepare` runs a privacy lint over every event. Every
string must be a pseudonym, built from policy words or a kept name listed in
the manifest, otherwise nothing is written and the error names the field, never the value. `validate` runs it
again, and also checks that `events.jsonl` still matches the hash in the
manifest.

Each event has its own id (`event_id`, a pseudonym of the message, tool call
or span id) in the same id space as its `parent`, so the profiler can draw
which step started which. A tool call's parent is the LLM call that chose it,
or its enclosing span in OpenTelemetry, or the LLM call whose output names
the tool span's call id (`gen_ai.tool.call.id`; the ids themselves are never
written) (`parent_relation: invokes`). For your
own event log the client can't know what `parent` means, so it says
`unspecified`.

| Field | Values | Meaning |
| --- | --- | --- |
| `event_id` | pseudonym, or absent (contract v1) | this event's id, in the same id space as `parent` |
| `parent` | an `event_id`, or absent | the event that started this one |
| `parent_by` | `"order"`, or absent (since v0.30.0) | `"order"`: the trace records no parent for this event, so the client took the LLM call that ran just before it (an OpenTelemetry tool span under an agent or chain span the client skips). The map draws it dashed as "ran next", never as a choice. Absent: `parent` is recorded by the trace. The analysis reads `parent` the same either way. |

The first line of `events.jsonl` is a seal: the client, contract and policy
versions, what `parent` means, the event count, the kept names, the tools that
change something (`changing_tools`, since v0.69.0) and the
SHA-256 of the events after it. A tool is listed there when its name starts with
a verb such as send, update or write, or when you said that it writes, and not when you said that it
only reads. It is listed by the name the events carry (its
pseudonym, unless you keep names), so a file you upload yourself says which steps
change something, as `app` does. Datasets from clients before v0.7.0
(contract v1, no `event_id`) are still accepted. The profiler server refuses a file without a matching seal, then runs this
same privacy lint and contract check on every event. The seal is a checksum,
not a signature, so the server's own lint is what decides.

**This is pseudonymization, not anonymity.** How often things happen, the
order of steps and timings stay visible, and they can say something about how
you work.

## Development

```
git clone https://github.com/openly7/profiler-client.git
cd profiler-client
pip install -e '.[dev]'
pytest
```

The tests feed canary strings through every converter (raw, base64,
URL-encoded, hex and JSON-escaped) and fail if any of them shows up in the
output. They also run every command with sockets disabled.

`python scripts/cli_smoke.py` runs the installed `profiler-client` command end
to end as a user would (check, prepare with a key file, validate, inspect,
forget, and the app started and stopped). CI runs it on Windows, from
PowerShell and cmd, after a regular `pip install .`.

A release is a `vX.Y.Z` tag on main, made by the `release-tag` workflow, which
tags the version `pyproject.toml` says. Bump the version in `pyproject.toml`,
`src/profiler_client/__init__.py` and the install line above together;
`python scripts/check_version.py` checks they agree, and CI checks every
pushed tag against them.

## Terms

The full terms and privacy notes are at
[openly7.com/client-terms](https://openly7.com/client-terms).
In short:

- **The software.** The client is open source under Apache-2.0. You may use,
  change and share it under that license. It is provided as is, without
  warranties, and its authors are not liable for what happens when you use
  it (sections 7 and 8 of the license).
- **Your traces.** Run it only on traces you are allowed to use. If they
  belong to your employer or your customers, get their permission first.
- **Your dataset.** The client runs on your machine and sends nothing. The
  dataset it writes is yours, and you decide whether to send it anywhere.
- **Not anonymous.** The dataset is pseudonymized, not anonymous: counts and
  timings can still say something about your work. Read it with `inspect`
  before you share it.
- **Sending it to the beta.** Uploading a dataset to the hosted AI Agent
  Profiler beta is covered by the
  [beta terms and privacy notice](https://openly7.com/#terms),
  which you accept before your first upload.

## License

Apache-2.0. See [LICENSE](LICENSE).

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).
