# Plan (frozen at Gate 1)

<!-- Claude drafts with the hypothesis-generation, experimental-design and statistical-power
skills; you edit and approve. After Gate 1 this file and design.yaml are committed and only
changed through `--deviation` and an entry in log.md. -->

## Question (from idea.md, unchanged)

## Your rival explanations (written before Claude's)

## Hypotheses and their rivals
| | Hypothesis | Rival | What separates them |
|---|---|---|---|

## Predictions (before any data)
- Yours (direction and rough size):
- Claude's (direction and rough size):

## Conditions
Treatment(s), placebo (same length and persistence, no active ingredient), controls.

## Outcome metrics
Parley outcome metrics first (payoff, deal rate, deal price vs `pv.reservation`,
`m.surplus_share.*`); an LLM judge only where no outcome metric exists. No post-treatment
controls (turn count, transcript length) when estimating a treatment effect.

## Exclusions
Which episodes are left out and why (e.g. provider errors), decided now.

## Analysis
Confirmatory tests (one family, Holm-corrected), unit of analysis, intervals; exploratory
analyses are labelled as such.

## Sample size and budget
From the pilot and the statistical-power skill. Models, episodes per cell, expected cost.

## Metric fixtures
Episodes with hand-computed answers that the metric code must reproduce before the pilot.
