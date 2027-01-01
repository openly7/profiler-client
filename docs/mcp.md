# Ask your coding agent about a report

`profiler-client mcp` lets Claude Code, Codex or another coding agent on your
computer read a report from Openly7 and tell you what to fix first. It can
also check trace files before you send them. It is an MCP server: the agent
starts it by itself, on your computer, and it opens no connection. It changes
none of your code, reports or traces.

It works on Linux, Windows and Mac, with Python 3.10 or later.

This guide is about asking in your agent's own window. You can also ask on the
**Analyze** page of `profiler-client app`, with your own LLM or with Codex, and
turn the findings into a task for your coding agent there: see
[Ask your own LLM about a report](../README.md#ask-your-own-llm-about-a-report).

## What you need

The client, and one more package, `mcp`. If it is missing, the page in the
steps below has an **Install it** button that adds it with pip. To install
both at once:

```
openly7-client/bin/pip install "profiler-client[mcp] @ https://github.com/openly7/profiler-client/archive/refs/tags/<version>.tar.gz"
```

On Windows, start the line with `openly7-client\Scripts\python -m pip install`. `openly7-client` is
the folder from the [install steps](../README.md#install).

## Connect it

1. Run `profiler-client app`. A page opens in your browser.
2. Choose **Connect your coding agent** in the menu, on this page or on a report.
   The Analyze page opens at **Ask in your coding agent's own window**.
3. Choose **Codes** or **Real names** for the agent's answers. Codes are the
   default: see [what the agent sees](#what-the-agent-sees).
4. Press **Connect Claude Code** or **Connect Codex**. The page shows a button
   for each one it finds.
5. Start the agent again. It has the tools in every project.

To change the names setting, connect again. **Disconnect** removes the
server from both agents.

The app first starts the server once, to see that it works. Then it runs the
agent's own command, so you can also do it by hand:

| Agent | Command |
| --- | --- |
| Claude Code | `claude mcp add --scope user openly7 -- profiler-client mcp --allow <folder>` |
| Codex | `codex mcp add openly7 -- profiler-client mcp --allow <folder>` |

The page gives your home folder as `<folder>`. By hand you can give a smaller
one, or leave `--allow` out: then the agent reads only the report you opened
last. Give the full path of `profiler-client` if the agent doesn't find it. For
another agent that starts MCP servers, **Set up by hand** on the page shows the
settings to paste.

If you already added `openly7` to one project of Claude Code by hand, that
entry is used there instead, with its own folders and names setting. The page
says so and shows the line that removes it: in that project's folder,
`claude mcp remove openly7 --scope local`.

## What to ask

About a report, with no file to name. The agent uses the report you opened last
in `profiler-client app` or with `profiler-client open`, and says its date:

- "What should I fix first, and how much does it save?"
- "Where does the money go, by agent and by step?"
- "What do I save if I do the first three fixes together?"

For another report, name it: "What should I fix first in
~/reports/november.json?" A report you see only on the Openly7 site, or on a
server of your own, is not on this computer until you download its JSON.

About trace files, before you send them. Name the file:

- "What can the analysis find in ~/traces/events.jsonl?"
- "Does ~/traces/events.jsonl have enough runs to find savings?"
- "What should I record to get more out of my traces?"

The agent picks from these tools:

| Tool | What it answers |
| --- | --- |
| `check_traces` | the grade of raw trace files and what the analysis can find in them, as counts only, like `check` |
| `list_findings` | what to fix first in a report, then its findings: kind, steps, amount, evidence and replay result. It can filter by agent, kind, risk and smallest saving |
| `get_finding` | one finding in full, with its rule or decision table |
| `explain_costs` | where the money goes in a workflow: spend and possible saving per agent, and per step |
| `show_flow` | which agent hands work to which, and what each loop back costs. When the traces have no links between agents: the steps of each agent in order, and how often each ran |
| `plan_fixes` | what several findings save together, with each call counted once, the order to try them, and what to check before each. When the report can't tell how much they overlap, it gives a range |
| `report_quality` | the report's grade, what your traces lack, what that hides and what to record next time, and what the client leaves out on purpose |
| `forget` | deletes the name list, event references and kept reports of one report's datasets, like `forget` |

## Add the skill

The tools give the agent the answers. A skill, one text file, tells it how to work with them: which tool to use
for which question, how to read each kind of finding, and how to go from a finding to a small change that is tested
on past calls. It has no program in it, and it changes nothing in what the tools answer or what the agent may read.
You can read it first: [openly7-report](../skills/openly7-report/SKILL.md).

It is most useful when you want the agent to make a change in your code. [Connect the agent](#connect-it) first, then save
the file in its skills folder:

| Agent | Folder |
| --- | --- |
| Claude Code | `~/.claude/skills/openly7-report/` |
| Codex | `~/.agents/skills/openly7-report/` |

On Linux or Mac, for Codex. For Claude Code, change the folder in the first line:

```
folder=~/.agents/skills/openly7-report
mkdir -p "$folder"
curl -fsSL -o "$folder/SKILL.md" https://raw.githubusercontent.com/openly7/profiler-client/main/skills/openly7-report/SKILL.md
```

In PowerShell on Windows:

```
$folder = "$HOME\.agents\skills\openly7-report"
New-Item -ItemType Directory -Force $folder
Invoke-WebRequest https://raw.githubusercontent.com/openly7/profiler-client/main/skills/openly7-report/SKILL.md -OutFile "$folder\SKILL.md"
```

Then ask as you did before. The agent uses the skill when your question fits. To name it yourself, write
`/openly7-report` in Claude Code or `$openly7-report` in Codex. If the agent doesn't find it, start it again. To get
a newer version, save the file again. To remove it, delete the folder.

- "What should I fix first, and why that one?"
- "Make the first fix in this project. Show me the plan before you edit."

## From traces to answers with one prompt

Connect the agent first, then paste this. Put your own file, ZIP or folder in
the second line:

```
Make an Openly7 report from my traces and help me read it.
My traces: ~/traces

1. If that is a file or a folder of files, grade them with the openly7 tool
   check_traces and tell me what is missing. Skip this for a ZIP.
2. Find the full path of the profiler-client program that the openly7 server
   runs: `claude mcp get openly7` or `codex mcp get openly7` shows it. A plain
   profiler-client can be an older copy. Run it in the background and leave it
   running, with my path in quotes:
   <that program> app "<my traces>"
   It opens a page on this computer, which your sandbox may block. If you have a
   sandbox, ask me to approve running this one command outside it. If you can't,
   give me the full command to run in my own terminal, and go on when I say that
   the report is open.
   It opens a page in my browser with the files prepared. Tell me to read what
   will be sent, give the token prices if the page asks for them, paste my client
   token on that page and press Send. Never ask me for the token, and don't send
   anything yourself. If I paste the token in this chat, don't use it: tell me to
   revoke it and make a new one.
3. Wait until the command prints "The report is ready". It prints "Sent" first,
   when the upload is done. The report opens in my browser.
4. Then use the openly7 tools, with no path, to answer:
   - What should I fix first, and how much does it save?
   - Where does the money go, by agent and by step?
   - What do I save if I do the first three fixes together?

Don't open the trace files or the report yourself: use the tools.
```

**Your token goes on the page, not in the chat.** What you write in the chat goes
to the agent's model and stays in the chat's history. If you pasted it there,
revoke it on the Openly7 site under Client tokens and make a new one.

**The answers show codes such as `h:1a2b3c4d5e6f`**, while your report shows your
real names, unless you connected the agent with **Real names**. The page starts
with **Codes** each time it opens.

Change the questions in step 4 to your own. For a server of your own, add
`--server http://localhost:<port>` to the command.

**You press Send.** The files are read and prepared on your computer, and
nothing is sent before that. The agent may ask you to approve the command,
because it opens your browser. If it can't run a command in the background, run
it yourself in a terminal and tell the agent when the report is open. Stop the
command when you are done: that deletes the files it copied.

## From answers to changes

These tools change none of your code. When you know what you want to fix, you can ask the agent for the change in
its own window, best with [the skill](#add-the-skill), or go on in `profiler-client app`:

1. Choose **Analyze** in the menu, connect your LLM or start a chat with Codex,
   and ask what to fix first. This chat is a new one: it doesn't have what you
   asked in your agent's window.
2. Mark each finding under the answer **Good**, **Check first** or **Not for us**.
3. Press **Write the task**. It makes one text for your coding agent from the
   Good ones, with your real names so that the agent can find the code.
4. Copy it, or choose your project's folder and press **Prepare to run** (your
   agent shows you a plan first) or **Approve & run in Codex** (Codex makes the
   changes on a new git branch, and you keep or discard them).

[The README](../README.md#ask-your-own-llm-about-a-report) says what each one
needs, and [What the client can send](what-is-sent.md) says what goes to the
model behind it.

## What the agent sees

What a tool answers is read by the coding agent and **goes to the model behind
it**, under your agreement with that model's provider. So you decide two things
when you connect it, and the agent can't change them:

- **Which files it may read:** the report you opened last, and a file you name
  if it is in a folder given with `--allow DIR` (repeat it for each). The page
  gives your home folder. Folders and symlinks are refused.
- **Whether it sees your names:** by default workflow, agent, step, tool and
  field names are pseudonyms, even in a report prepared with `--keep-names`.
  With `--names real` they are your own names, from the name list on this
  machine.

Prompts, replies and input values are never in an answer: a value is always a
pseudonym, in both modes. This covers only what these tools answer. A coding
agent that can open files itself may still read the report or your traces
without them. The list that turns pseudonyms back into your names is on this
computer too, in `~/.local/share/profiler-client/names/`, so an agent that opens
it can match the names. If that matters to you, don't let the agent read that
folder.

[What the client can send](what-is-sent.md#mcp-what-your-coding-agent-gets)
lists it in full.

## If it doesn't work

| What you see | What to do |
| --- | --- |
| "One package is missing" | Press **Install it**. If that fails, run the command the page shows and reload the page |
| No button for your agent | The app didn't find it. Install it, or use **Set up by hand** |
| The agent doesn't have the tools | Start it again. Then `/mcp` in the agent, or `claude mcp list` or `codex mcp list` in a terminal, shows the servers |
| "This file is outside the folders this server may read" | The file is not in your home folder. Move it there, or add its folder with **Set up by hand** |
| "No report was opened on this computer yet" | Open one in `profiler-client app` or with `profiler-client open`, or name the file |
| "Operation not permitted" or "was not allowed to start its page" | The agent's sandbox blocks it, as Codex's does by default. Approve running the command outside the sandbox, or run it yourself in a terminal and tell the agent when the report is open |
| Codex says it can't ask to run the command outside its sandbox | Its approval policy is probably `never`. Run the command it gives you in a terminal, then go on in the same Codex session. To be asked instead, check `/permissions` in Codex, or start it with `codex --ask-for-approval on-request` |
| The agent stops the command, or waits for it to end | Ask it to run the command in the background, or run it yourself in a terminal |
| Names look like `h:1a2b3c4d5e6f` or `name:fc05c42a5bd6` | The agent was connected with **Codes**. Choose **Real names** on the page, connect again and restart the agent |
