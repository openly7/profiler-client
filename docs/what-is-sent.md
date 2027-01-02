# What the client can send

A short list for the privacy notice. It covers profiler-client v0.74.1
(contract 2, policy 5). The code that decides it is
[`policy.py`](../src/profiler_client/policy.py) for the clear-text words and
[`contract.py`](../src/profiler_client/contract.py) for the event fields. The
[README](../README.md#what-leaves-your-machine) explains how the pseudonyms work.

## Only one command sends anything

`profiler-client app` is the only command that opens a network connection. It
sends your dataset when you press Send. If you connect your own LLM on its
Analyze page, it sends your questions there: see
[what your own LLM gets](#analyze-what-your-own-llm-gets). And it can download one Python package:
if `mcp` is missing and you press **Install it**, the page runs `pip install`
for it, which holds nothing about your traces, reports or names. The other
commands work on this machine only: `prepare`, `check`, `validate`, `inspect`,
`open`, `show-event`, `names`, `forget`, `mcp` and `version`. `prepare` writes
a dataset directory, and nothing leaves until you send it, either with `app` or
by uploading `events.jsonl` on the site yourself. `mcp` answers a coding agent
on this machine, which passes the answers on to its model: see
[what your coding agent gets](#mcp-what-your-coding-agent-gets).

`prepare --max-mb N` sends less, never more: it leaves out whole older runs so
the file fits N MB (see the README). It adds nothing to an event or the seal;
the kept and total run counts are only printed here and noted in the local
manifest, which is not uploaded.

### Analyze: what your own LLM gets

Nothing goes to an LLM until you choose one on the Analyze page and press
Connect. From then on the requests go from this computer straight to the
address of that LLM, never through Openly7, which doesn't get the chat. Your
agreement with the LLM's provider covers what happens there.

- **Connect** sends a short test: a fixed text that asks the model to use a
  tool. Nothing from your report is in it. For some LLMs it is sent again in
  another request format, until one works.
- **Show every model my key can use** (or **Show its models**) asks that LLM's
  server for its list of models, with your key and nothing else.
- **Each question** sends the chat so far, our own instructions, and what the
  LLM asks to read from the report you opened last. It reads through the same
  tools as `mcp` [below](#mcp-what-your-coding-agent-gets), always with
  pseudonyms: it gets counts, amounts, kinds of finding, risks and public model
  ids as they are, and a code for every other name, also when the report was
  prepared with `--keep-names`. It can't open files, change anything or call
  `forget`.
- **Your question** goes as you typed it, except that a name from the report is
  replaced by its code: workflow, agent, step, tool and field names, and the
  short field values in this computer's name list, in capitals or not, with
  spaces, `-` or `_`. The page shows the text as it will leave while you type. A
  name that is a single character, only digits, or a word such as `from` or
  `to` goes as it is, and so do words of the public vocabulary. So does
  anything else: a name the report doesn't have, a misspelled one, or a prompt
  you paste.
- Without this computer's name list for the report, a name you type can't be
  recognized, unless the report has it as it is. The page says so.
- Your **key** goes to that LLM only, with each request. It is held in the
  app's memory, never saved and never sent back to the page, and is gone when
  you disconnect or stop the app. If a variable such as `ANTHROPIC_API_KEY` is
  already set on this computer, the page says its name, and uses it only when
  you press Connect, or ask for its models, with the key box empty.
- An address must use https, unless the LLM is on this computer. A redirect is
  refused.
- OpenAI and Azure OpenAI are asked not to store the requests (`store: false`)
  when their Responses API is used.

**Codex on the same page.** "Start a chat with Codex" starts the `codex` program
of this computer, with the sign-in it already has, which this client doesn't
read. The rules above hold there too: the same short test, the same tools, the
same codes. Codex asks its model as it always does, so its own settings and your
agreement with its provider apply, and Codex may send usage data of its own. For
this chat it is started without its own tools, your other MCP servers and your
instruction files, and with no access to files, programs or the web. Codex says
that it did so before it gets a question; one that doesn't is refused. If it still
uses anything else, it is stopped. The chat isn't saved among your Codex sessions.

**Your decisions** (Good, Check first, Not for us, and your notes) are never sent to
the LLM or to Openly7. **The task** made from them holds your real names, because a
coding agent has to find the code, and values from this computer's name list where
a rule needs them. The client only shows it: it goes where you paste it, and the
model behind that agent reads it. With **Prepare to run** the client writes the task to a
file [on this machine](#kept-on-this-machine-only) and starts your Claude Code or Codex
in the folder you pick, in a window of its own, with that file's path. The agent reads
the task and your project there, as when you start it yourself, on its own sign-in and
settings, except that it starts in a mode that changes no file before you agree.
The client doesn't see what it does. To let you pick the folder, the page lists the
names of the folders on this computer; they stay on it.

The real names are put back in the answer on this computer. The chat is held in
memory only, and is gone when you start a new one, open another report,
disconnect or stop the app. Your decisions are [kept](#kept-on-this-machine-only).

### Approve & run: what Codex can do

**Approve & run in Codex** gives the task, with your real names, to the Codex on your
computer. Codex sends it, and the code it reads, to its model at OpenAI on the sign-in
it already has, as when you start it yourself. The client sends nothing to Openly7.

Nobody approves single steps during the run, so it has these limits:

- It works in a copy of your project (a git worktree) on a new branch.
- The commands it runs are in Codex's own sandbox: they can write in the copy and in
  temporary folders, and have no network. They can't commit, merge or push. They can
  read other files that your account can read.
- Your Codex settings, MCP servers, apps, hooks and rules, and web search, are left
  out. Only the model and its reasoning effort are taken over. A Codex that is set to
  another provider is refused.
- Before each run a small program tries in that sandbox to write outside the copy and
  to open a connection on this computer. If either works, or can't be tried, nothing
  is run.

The client stops it after an hour, when you press Stop, or when the app stops. It
commits only when you press Keep, without your git hooks and signing, and never merges
or pushes. What Codex says it did and checked is its own word; the changed files and
lines come from git.

### `mcp`: what your coding agent gets

`profiler-client mcp` opens no connection. It answers a coding agent that you
connect to it on this machine, and that agent passes the answers to the model
behind it, which usually runs at a provider such as Anthropic or OpenAI. Your
agreement with that provider covers what happens there, not this client. This
is what an answer can hold:

| | By default (`--names pseudonyms`) | With `--names real` |
| --- | --- | --- |
| Workflow, agent, step, tool and field names | Public vocabulary words as they are; every other name as a short pseudonym, also when the report was prepared with `--keep-names` | Your own names, from the name list on this machine, cut to 80 characters. For Claude Code and Codex sessions that includes the project folder's name |
| Input values and results of a step | Short pseudonyms, or a fixed word such as `success` or `tool_calls` | The same: never the value |
| Counts, amounts, the kind of finding, its risk and replay result, public model ids | As they are | As they are |
| How a workflow runs: spend per agent and step, which agent hands work to which, how often it loops back, the order of an agent's steps and how often each ran, and what the traces lack | As counts, amounts and our own words, with the names above | The same |
| Prompts, replies, tool output and full paths | Never | Never |
| The name of a script file or a project folder, where it is part of a step or workflow name | As a code | As it is |

You add it to the agent yourself: with a command, or with the Connect button of
`profiler-client app`, which runs the agent's own `mcp add` command and
sends nothing. The answers use codes there unless you choose **Real names**.

It reads the report you opened last in `app` or with `open`, from the copy
[kept on this machine](#kept-on-this-machine-only). When you name another file,
it reads it only from the folders given with `--allow`, and never through a
symlink. The Connect button gives your home folder. The agent can't change the folders or the name setting. It can call
`forget`, which deletes one report's name list, event references and kept reports from this
machine, so refuse that call if you didn't ask for it. This covers
only what these tools answer: a coding agent that can open files itself may
still read a report or a trace file without them.

## What a dataset holds: `events.jsonl`

This file is the only data that is ever uploaded. Its first line is a seal:
the client, contract and policy versions; what `parent` means; the number of
events; the kept names; which tools change something; the SHA-256 of the
events; and a `key_id` that names the key without revealing it. Then there is one line per LLM call or tool call.

| Option | What is sent | What never leaves the machine |
| --- | --- | --- |
| **Default** (`prepare`, no options; the app with both boxes off) | Each call's **numbers**: token counts, latency, cost.<br>Its **kind** (`decision` or `tool_call`) and outcome (`success`, `error` or a stop reason).<br>**Clear text from the public vocabulary only**: built-in tool names, well-known programs and sub-commands, file types, `claude-*`/`gpt-*`/`o`-series model ids, and the word `respond` for a model call that answered instead of picking a next step.<br>**Pseudonyms** (`h:` + HMAC-SHA256) of everything else: workflow, agent, step and tool names; session, run, trace, span and call ids; every tool input and output; your own event log's field names and values.<br>The **order** of calls and which call started which. | Prompts and model replies.<br>Your request text.<br>Tool output text, file contents, paths and working directories, commands' arguments.<br>Timestamps (durations are kept).<br>The key, unless you give it to someone. |
| **`--keep-names`** ("Send workflow, agent, step and tool names as they are") | Everything in the default, but workflow, agent, step and tool names, and your event log's field names, are in **clear text**. What a decision selected and what triggered a call are in clear text only when they name a workflow, agent, step or tool of the same dataset. This applies only to single words of up to 80 characters (letters, digits, `_ . / -`); a longer name stays a pseudonym. Every kept name is listed in the seal. | Values: tool inputs and outputs, and your event log's field values, are still pseudonyms. So is an answer of the model in one word: a selection or a trigger such as `refund` that names no step of yours. Prompts, replies and text, as in the default. |
| **`--llm-fingerprint`** ("Include a fingerprint of what the model read (no text is sent)"; old name `--llm-inputs`) | Everything in the default, plus **one pseudonym per LLM call** of everything the model had read so far in its conversation. It only says whether two calls read exactly the same thing. Claude Code, Codex, chat trajectories, and Langfuse and LangSmith exports only. | The prompt, the conversation and the reply. The pseudonym can't be turned back into text without the key, and even with the key only a guessed text can be checked. |
| **A kept key** (`--key-file FILE`, `--key-env VAR` or `--key-command COMMAND`) | The same fields as the default. Because the key is the same every time, the same value gets the same pseudonym across datasets, so datasets can be compared over time. The seal's `key_id` shows which datasets share a key. | The key itself: it is never written to the dataset, the manifest or the seal. [How the key is protected](#how-the-key-is-protected) says what keeps it on this machine. Without one of these options, a fresh key is made for each `prepare` and then thrown away. |

### Which tools change something

A tool whose name starts with a verb such as send, update, write, place, create
or delete is marked, so the report does not count a saving that depends on
repeating it. You can correct the marks before anything is sent: in the table on the app's send
screen, in the terminal when you run `prepare`, or with a file (since v0.71.0). This machine makes the mark, because only it can read the names. It
is a list in the seal (`changing_tools`, since v0.69.0) of tool names
as the dataset carries them: pseudonyms, or the names themselves if you chose to
send names as they are. So for each tool the seal says whether it writes, by its name or by
your answer, and nothing else about it. With `prepare`, each call of a tool you approved as writing or
only reading also says so (`has_side_effects`, true or false). With the app, your answers go with the analysis settings
instead. No other name and no text is added, and a list you load from a file stays on this machine.
`prepare` and the app's send screen say how many tools are marked, and
`inspect` lists them.

Every trace format is read under these same rules: Claude Code and Codex
sessions, OpenTelemetry span exports, Langfuse exports (observations and
traces), LangSmith run exports, OpenAI-style chat trajectories and your own
event log. From a Langfuse generation or a LangSmith LLM run, only the model,
the token counts, the cost, the latency and the stop reason are read as they
are. The prompt and the reply are never written. A Langfuse or LangSmith tool
or retriever call's input and output become pseudonyms, as for any tool.

**This is pseudonymization, not anonymity.** Counts, the order of steps,
timings and costs are visible. Equal pseudonyms show that two values were
equal.

## What the app sends besides the dataset

`profiler-client app` sends to the Openly7 server:

- the `events.jsonl` above;
- the client token (`pc_…`) you paste in, as the `Authorization` header. It is held in the app's memory and never saved;
- the analysis settings: the kind of report and, if you give them, the two token prices, or with
  `--prices-file` the prices per model, keyed by the model names the dataset carries (pseudonyms for
  models outside the public list);
- with those settings, which tools change something and which you approved as only reading, by the names the
  dataset carries (see [above](#which-tools-change-something));
- a random `Idempotency-Key` per request, so a retried request doesn't run twice.

It never sends Openly7 your chat with your own LLM, or that LLM's key.

It downloads the report. The report holds pseudonyms only; the app restores
your names on this machine.

It never sends:

- the trace files you choose (they are copied into a temporary folder on this machine and deleted when the app exits; an interrupted app, for example one killed, or on Windows ended by a sign-out or shutdown, can leave the folder behind; the next start deletes it, or prints the command to delete it when it can't tell that no app is using it);
- `manifest.json`;
- the name list;
- the event references.

## Kept on this machine only

| File | Where | What it holds |
| --- | --- | --- |
| name list | `~/.local/share/profiler-client/names/` | pseudonym → original name, so reports show your names; for Claude Code and Codex sessions that includes the project folder's name, not its path |
| event references | `~/.local/share/profiler-client/refs/` | which trace file, record and place each event came from, for `show-event` |
| last report | `~/.local/share/profiler-client/last-report.json` | the report JSON you opened last in `app` or with `open`, as it came from Openly7, with pseudonyms unless you kept names, for `mcp`. The next report replaces it |
| my reports | `~/.local/share/profiler-client/reports/` | every report you made in `app` or opened with `open`, as it came from Openly7, with pseudonyms unless you kept names; and beside each, the name it has in My reports (at first its trace file's, folder's or workflow's), its date, its dataset's hash, whether Compare is on for it, and which of its fixes you marked as made on the Compare page. Kept until you delete it there or with `forget` |
| decisions | `~/.local/share/profiler-client/decisions/` | what you marked on the Analyze page, by finding number, and your notes, one file per report |
| task | `~/.local/share/profiler-client/tasks/` | after **Prepare to run**: the task with your real names, and the small script that opened your agent, one folder per report. The next one replaces it, and deleting the report in My reports deletes it |
| run | `~/.local/share/profiler-client/runs/` | after **Approve & run**: the copy of your project and a record of what Codex did, with your real names and the changed lines, until you keep or discard the changes. `forget` doesn't delete it |
| your tools | `~/.local/share/profiler-client/tools.json` | what you said each tool does (write, read or unknown), by its real name, to offer it again the next time. Not written with `--no-name-list`; `forget --all` deletes it |
| `manifest.json` | the dataset directory | a summary of the dataset (counts, versions, options used) |
| name map | where `names` writes it (by default beside the report JSON) | pseudonym → name for that report's datasets. The Openly7 page doesn't load it; never uploaded |
| report page | where `open` writes it (by default beside the report JSON) | the report with your names restored |
| key file | where you put it, if you use `--key-file` | the secret key, protected as [below](#how-the-key-is-protected) |

On Mac and Linux, the name list, the event references, the last report, my reports, the decisions, the task, the run, your tools and the report page
are readable only by you (mode 0600, and 0700 for the script). **On Windows
they are not protected by the client.** Windows has no such file modes, so
each file gets the access of the folder it is in. For the name list, the
event references, the last report, my reports, the decisions, the task, the run and your tools, that is your user profile folder, which by default you, the
machine's administrators and Windows itself can read. The report page gets the
access of the folder you write it to, which may be a shared folder. Protecting
these files on Windows as the key is protected is planned.

`--no-name-list` skips the name list and the event references.
`profiler-client forget` deletes them, and the last report, the reports in My reports, your decisions and the task if
they are about the same dataset.

## How the key is protected

Whoever holds the key can check a guessed value against a pseudonym, so the
key is what the pseudonyms' protection rests on. The client never sends it
anywhere.

| Where the key comes from | What protects it | What it does not protect against |
| --- | --- | --- |
| No key option (the default) | A fresh key is made for each `prepare`, held in memory and never written. | Nothing is kept once `prepare` ends. |
| `--key-file` on Mac and Linux | The file holds the key in hex and must be readable only by you (mode 0600). `prepare` refuses a key file that other users can read. | An administrator of the machine (root), malware running as you, and copies of the file, such as backups. |
| `--key-file` on Windows | The key is encrypted with Windows DPAPI for your Windows account. A copy of the file can't be decrypted by another account or on another machine. A key file that an earlier version wrote without encryption is encrypted the first time it is used. | An administrator of the machine or of your Windows domain, malware running as you, and anyone who signs in as you. Copies of a key file an earlier version wrote without encryption, such as in OneDrive, backups or File History, stay unencrypted: delete them. |
| `--key-env VAR` | Whatever protects that environment variable: your shell, your CI system or your secret store. | Anyone who can read your processes' environment, such as an administrator or malware running as you. |
| `--key-command COMMAND` | The secret store the command reads from. The client runs the command without a shell, reads the key from its output and never shows that output. The command's own error output is shown on the terminal unchanged, so the command must not print the key there. | Whoever can read that secret store or run the command as you. |

Only one key option can be given. Whatever the source, the key is never
written to the dataset, the manifest, the seal or the name list, and no
message the client prints shows it; only its `key_id` appears. A key that
can't be read (another Windows account or machine, a damaged file, an empty
variable, a failing or slow command) stops `prepare` with an error. No new key is
made in its place, because a dataset made with a new key can't be compared
with earlier ones.

The Openly7 server also sees what any web server sees, such as your IP
address and the time of each request. Its privacy notice covers that and how
long data is kept; this client does not control it.
