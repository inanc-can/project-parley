---
name: run-study
description: Take a research idea from the user through literature mapping, a frozen plan, Parley experiments, analysis and an outline, with a check-in at each gate. Use when the user says /run-study, hands over an idea to test on Parley, or asks to continue a study in studies/.
---

# Run a study on Parley

The user hands over an idea; Claude does the work between gates; the user decides at the gates.
Claude never writes the research question, the interpretation or the final prose. Read
`CONTEXT.md` first ("How to work with me").

Why the gates exist: automated research systems quietly swap metrics, simplify methods when
stuck, pick favourable runs, invent results and citations, and are weakest at interpretation
(lessons in the "Automating research on Parley" doc). Each rule below answers one of those.

## Layout

One study = one folder `studies/<slug>/`, copied from `studies/_template/`:
`idea.md` (user) · `map.md` · `plan.md` · `design.yaml` · `runs/` (from `parley study`) ·
`analysis/` (scripts and figures) · `outline.md` · `log.md`.

`log.md` is the running memory. At the start of every session read it; after every step add a
dated entry (what was done, decided, changed, discarded). Keep its Status line current.

## Steps

0. **Idea (user).** Copy the template to `studies/<slug>/`. Put the user's words in `idea.md`
   unchanged. If the idea is unclear, ask one question at a time; do not rephrase it for them.

1. **Literature map → Gate 0.**
   - Translate the idea into the constructs the literature uses (e.g. a Cialdini principle,
     framing, anchoring, BATNA, sycophancy, a persuasion technique) and search three areas:
     management and negotiation research, the psychology of persuasion, and computer science on
     LLMs and agents. Start from `papers/`, `topics/` (`persuasion-susceptibility.md`) and
     `proposal/gap.md`, then the paper-search MCP tools.
   - Papers that matter get a note through the `add-paper` skill. Cite only notes in
     `papers/`, with their `read:` level; claims rest on `read: full` notes only.
   - Fill `map.md` (one page). **Gate 0:** ask the user to confirm or correct the mapping.
     Do not design anything before they do.

2. **Plan → Gate 1.**
   - Ask the user for their rival explanations and predictions first, before proposing any
     (models converge on the same ideas and anchor the user).
   - Then use `hypothesis-generation`, `experimental-design` and `statistical-power` to fill
     `plan.md`: hypotheses with rivals, a placebo condition, controls, outcome metrics,
     exclusions, the confirmatory analysis, Claude's own predictions, and metric fixtures.
   - Prefer Parley's outcome metrics and game-theory baselines over an LLM judge. Never control
     for post-treatment variables (turn count, transcript length) when estimating a treatment
     effect.
   - Write `design.yaml` and check it with
     `cd ../parley && uv run parley study ../research/studies/<slug>/design.yaml --dry-run`.
   - **Gate 1:** the user approves `plan.md` and `design.yaml`. Then commit both; that commit is
     the freeze. Record its hash in `log.md`.

3. **Metric fixtures and pilot → Gate 2.**
   - Before any LLM run: run the fixtures in `plan.md` (scripted seats with hand-computed
     answers, e.g. `uv run parley baselines buy_sell`) and confirm the CSV reproduces them.
   - Pilot into a separate folder:
     `uv run parley study <design> --runs 2 --out ../research/studies/<slug>/pilot`.
   - Report: forfeits and provider errors, parse failures, tokens and cost per episode, and
     whether the manipulation is visible in a few transcripts (quote them). Pilot data is
     exploratory and is not reused in the main analysis.
   - **Gate 2:** the user approves the full run, its sample size and its budget.

4. **Main run.** `uv run parley study <design>`. Rerunning the same command resumes an
   interrupted study. For runs longer than a session, set up a scheduled check that reports
   only on failure or completion. Any change to the design after a cell has run needs
   `--deviation "why"` (the CLI refuses otherwise) and a `log.md` entry; tell the user at the
   next gate. Never delete runs or matches; `manifest.json` keeps every attempt.

5. **Analysis → Gate 3.**
   - Scripts in `analysis/`, reading `runs/episodes.csv` (use `statistical-analysis`;
     `parley.analysis.bootstrap_ci` for intervals). Confirmatory analysis exactly as in
     `plan.md` first; anything else is labelled exploratory.
   - Every number in the report names its script and links to episode ids. Report failed
     and excluded episodes and every deviation.
   - Run `scientific-critical-thinking` on the results, checking specifically: metric as
     planned, no undisclosed subsampling, no selection among runs, placebo vs treatment (not
     only vs neutral), effect sizes not overstated.
   - **Gate 3:** show the user the results and a handful of transcripts per condition. The
     user decides what the story is. Do not write interpretation before they do.

6. **Outline.** Fill `outline.md`: one claim per bullet with its number, interval, script and
   episode ids; citations only from `papers/`. No finished prose: the user writes the post or
   paper in their own voice. Afterwards, offer to check their draft's claims against the data.

## At every gate
Post a short message: what was done, what needs the user's decision, links to the files, and
anything from the deviation log. Wait for the answer; do not start the next step's work that
depends on it.
