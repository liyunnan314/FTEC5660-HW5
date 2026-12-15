# FTEC5660 Homework 5: A Self-Improving Analyst

An equity research desk answers questions about company annual reports in its
own **house style**. For example, it may always answer "the change in revenue"
as a percentage, or "growth over three years" as an average per year. The
house style is **not written down anywhere**. New analysts learn it by being
corrected.

In this homework your LLM analyst learns the house style the same way. You
build a **self-improving loop** (Pattern 16, Learning and Adaptation; Tutorial
11, Part 3):

```
   instructions ──► answer last quarter's questions ──► compare with the desk
        ▲                                                       │
        │ keep the new version only if it scores better         ▼
   new instructions ◄────────── an optimizer LLM reads the mistakes
```

**We grade your loop, not your instructions.** Task 1 runs your `improve()`
on a different desk (also a research desk, with the same kinds of questions)
whose house style is different. Rules you copy by hand from this desk's
answers will not help there: only a loop that really learns will.

## The data

`public_desk/` is the Harbour Equity Research desk:

| File | Questions | What it is for |
| --- | --- | --- |
| `learn.json` | 80 | last quarter's questions **with the desk's answers**: find the mistakes here |
| `check.json` | 100 | more answered questions: test a new version here before you keep it |
| `test.json` | 100 | new questions, used only at the end to print your score |

Each question is about a **real** table and its notes from a company's annual
report (from the TAT-QA dataset, see below). One item looks like this (shortened):

```json
{
  "id": "L000",
  "report": "TABLE\n | 2019 | 2018\nPackaging | 110 | 102\n...\n\nTEXT\n[1] ...",
  "question": "What was the average Packaging over 2018 and 2019?",
  "answer": 106.0
}
```

`answer` is always a number: an amount in the units of the table, or a
percentage written as a number (12.5 means 12.5%). An answer is **correct** if
it is within 0.5% of the desk's number (or within 0.01). So **do not round**:
3.0 for 3.0221 is wrong. Watch for optimizer rules like "round to one decimal".

## Setup

You need **Python 3.10 or newer** (on a Mac, the built-in `python3` may be 3.9:
install a newer Python, e.g. from python.org, and use `python3.12 -m venv .venv`).

```bash
git clone <your fork's url>
cd FTEC5660-HW5
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "DEEPSEEK_API_KEY=your_key_here" > .env
python3 hw5.py --desk public_desk
```

The starter runs as it is, without learning anything. It prints the score of
`INITIAL_INSTRUCTIONS` on `test.json` and writes:

- `best_instructions.txt`: the instructions your loop kept,
- `history.csv`: one row per round of your loop,
- `results.csv`: every test question with your answer and the desk's answer.

A full run with a working loop takes about 5-15 minutes and about US$0.30-0.50
of DeepSeek credit.

## What you write

In `hw5.py`:

| Part | Must you change it? | What it is |
| --- | --- | --- |
| `improve(llm, llm_creative, learn, check, max_rounds)` | **yes** (`### YOUR CODE HERE`) | your self-improving loop; returns `(best_instructions, history)` |
| `INITIAL_INSTRUCTIONS` | optional | where the loop starts (do **not** write this desk's house style here) |
| `answer(llm, instructions, item)` | optional | how the analyst answers one question; e.g. ask for a formula and compute it with `calc()` |

`llm` (temperature 0) answers the questions. `llm_creative` (temperature 0.8)
is for your optimizer, which writes new instructions. Useful helpers, all
provided:

| Helper | What it does |
| --- | --- |
| `score(llm, instructions, items)` | answers every item, returns `(accuracy %, rows)`; each row has `id`, `question`, `report`, `model_answer`, `correct_answer`, `correct` |
| `mistake_text(row)` | one wrong row as text, ready for your optimizer prompt |
| `ask(llm, system, user)` | one model call, returns the reply text |
| `parse_json(text)`, `to_float(x)` | read the model's JSON reply / a number |
| `calc(formula)` | a safe calculator: `calc("(169.8 - 157.5) / 157.5 * 100")` |

Limits (set in `hw5.py`, the same when we grade): at most **5 rounds** and
**1,500 model calls** in `improve()`. After 1,500 calls the model returns empty
replies, so stop before that. One `score()` on `check.json` is 100 calls.

## Data source

The tables and their notes come from TAT-QA (Zhu et al., "TAT-QA: A Question
Answering Benchmark on a Hybrid of Tabular and Textual Content in Finance",
ACL 2021, <https://github.com/NExTplusplus/TAT-QA>), licence CC BY 4.0. The
questions and the desks' answers were written for this course.

## Homework 5 solution

### The loop

```mermaid
flowchart LR
    A[INITIAL_INSTRUCTIONS] --> B["score best on check.json"]
    B --> C["score best on learn.json"]
    C --> D["wrong rows: up to 2 per kind + 1 right row per kind"]
    D --> E["llm_creative rewrites the instructions"]
    E --> F["score new on check.json"]
    F -->|"higher than best"| G["new becomes best"]
    F -->|"otherwise"| H["record as rejected"]
    G --> C
    H --> C
    C -->|"no mistakes / 5 rounds / calls left cannot cover a round"| I["answer test.json"]
```

Each round scores the current best instructions on `learn.json` and groups the
wrong answers by question kind. The optimizer sees two lists: up to two
mistakes per kind (the first and the last when a kind has more), passed as
`mistake_text(row)` with the report, the question, the analyst's number and the
desk's number; and one example of every kind the analyst already gets right,
with the desk's answer. That second list is what pins down the kinds that never
show up as mistakes: the analyst happened to read `by how much`, `average` and
`ratio` the way this desk does, and without those examples the optimizer would
only write "follow the desk convention", which says nothing.

The optimizer prompt lists the readings a desk can choose between — amount or
percentage; change measured against the first or the second year; total,
per-year or compound growth; percentage points or a relative change of the
share; a simple or a weighted mean; a ratio either way and times 100 or not;
signed or always-positive answers — and asks for an exact formula for every
kind, confirmed against the examples shown. It is told never to write a rule
about one company or one row, and never to add a rounding rule; the user message
carries the current instructions, the check score, and up to three earlier
rewrites that were rejected with their scores. A rewrite is kept whenever its
check score is strictly higher than the best so far. The loop stops after five
rounds, when the check score reaches 100, when no wrong answers are left on
`learn.json` (it then looks at the wrong answers on `check.json` instead), or
when the calls left cannot pay for another round (80 + 100).

The analyst writes its arithmetic as a formula — `{"formula": "(X2 - X1) / X1
* 100"}` — and `calc()` evaluates it, so the answer no longer depends on the
model doing the arithmetic in its head; the earlier version that asked for a
number directly once answered 11,131 where a test question's desk answer was
11,126, and was marked right only because the tolerance is wide.
`answer()` asks again, up to three times, when the reply cannot be used.

### Results

![Check score per round, and test score](check_score.png)

The initial instructions score 56.0% on `check.json`: the analyst reads `change`
as the amount and `growth` as a percentage per year, while the desk means the
percentage change against the earlier year and the compound annual rate. Round 1
writes rules for all six kinds and scores 91.0% (kept); round 2 corrects the
sign convention on `by how much` and a handful of `change` rows and reaches
100.0% (kept). The test score is 100/100 (100.0%). The run used 462 of the
1,500 model calls and took 0.7 minutes.

### What the loop learned

The final `best_instructions.txt` states a formula for each kind:

- `change`: signed percentage change against the earlier year,
  `(X at Y2 - X at Y1) / (X at Y1) * 100`;
- `growth`: compound annual growth rate,
  `((X at Y2 / X at Y1) ^ (1 / (Y2 - Y1)) - 1) * 100`;
- a change in a share: the difference in percentage points,
  `(X at Y2 / Total at Y2 - X at Y1 / Total at Y1) * 100`;
- `by how much`: the absolute amount, always nonnegative, whichever way the
  question is worded;
- `average`: the simple mean over the named years, not weighted by another row;
- `ratio`: X over Y, not multiplied by 100.

The first three are the rules the loop had to discover; the other three were
already read correctly by the starting analyst and stayed because the
right-answer examples confirmed them. There is no rounding instruction and no
rule names a company or a row. Two edges are untested: the formulas do not
guard a zero or negative value at Y1 (`change` divides by it, `growth` assumes
it is positive), and the "always positive" sign for `by how much` is inferred
from the learned examples and is the one wording I would expect a different desk
to reverse. On three other desks I built from the same public questions with
different conventions (amount for `change`, simple annual growth, relative
change of the share, ratio times 100), the loop reached 100/100 on their test
sets as well.

### One remaining mistake on test.json

This run has no wrong row in `results.csv`: the analyst answered all 100 test
questions correctly. The formulas are evaluated by `calc()`, so the answers match
the desk to its own four-decimal rounding; the tightest is T010, "What was the
ratio of Non-U.S. DB plans to DC plans in 2019?", 0.233654 against the desk's
0.2337, which is that rounding and nothing else.

## Task 3: Reflection

I used to think of collaborating with AI as handing over a task and checking
the answer. Building the loop for this homework changed that picture. The
optimizer and the analyst did the proposing and the answering, but neither of
them decided what counted as an improvement: I set the check set, the rule
for keeping a rewrite, and the point at which the loop had to stop. My own
work was mostly reading wrong answers rather than writing prompts. That seems
like the right division of labour — the model tries many versions quickly, and
the person says what would make one version better.

So the first guideline I would give is that the person has to own the
definition of "better". An AI will optimise the nearest measurable thing; on
this assignment, without a held-out check set and a rule that a rewrite is kept
only when it scores higher on questions it has not learned from, the loop would
have been happy to fit the 80 learn questions and call that learning. Choosing
the measure and the threshold before looking at the results is a human
decision, and it is also what keeps the partnership honest.

The second is to keep a hand in the work. It is tempting to let the agent do
the reading and only approve its output. Here I re-derived a few of the desk's
numbers by hand to see whether the learned formula was right. That is how I
noticed that 91% after round one meant the `by how much` sign was still wrong,
not that a rule was missing altogether. A final score alone would have told me
much less.

The third is to make the collaboration bounded and visible. Our loop shows the
optimizer the mistakes it needs, records the attempts that were rejected with
their scores, and only keeps a rewrite that scores higher; it cannot read the
test set. That pattern seems to generalise: give the model a defined role
and the evidence it needs, write down what changed, and leave the judgement to
a person who can look at the record and disagree.

Finally, building this changed what I notice in my own work. I catch myself
asking whether I can say why I prefer one answer to another, the way the
optimizer had to when it read a wrong answer next to a right one. If I cannot,
the model will simply fill the gap with its default. Working with agents has
made me write my criteria down more often and accept confident answers more
slowly. That, more than speed, is what I would call AI expanding rather than
replacing human judgement.
