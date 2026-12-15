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
    C --> D["wrong rows: up to 2 per question kind"]
    D --> E["llm_creative rewrites the instructions"]
    E --> F["score new on check.json"]
    F -->|"more than 1.0 above best"| G["new becomes best"]
    F -->|"otherwise"| H["record as rejected"]
    G --> C
    H --> C
    C -->|"no mistakes / 5 rounds / calls left cannot cover a round"| I["answer test.json"]
```

Each round scores the current best instructions on `learn.json`, groups the wrong
answers by question kind, and shows the optimizer up to two from each kind (the
first and last one when a kind has more), so a round never just repeats ten
mistakes of the same type. A mistake is passed as `mistake_text(row)` — the
report table, the question, the analyst's answer and the desk's answer. The
optimizer prompt lists the readings a desk can choose between (amount or
percentage, total or per-year or compound growth, percentage points or a
relative change of the share, a ratio either way), asks for one general formula
per kind and never for one company or one row, and forbids rounding rules; the
user message carries the current instructions, the check score, and up to three
earlier rewrites that were rejected with their scores. A rewrite is kept only
if its check score is more than 1.0 point higher than the best so far, i.e. at
least two questions out of 100. The loop stops after five rounds, when the check
score reaches 100, when the best instructions make no more mistakes on
`learn.json`, or when the calls left cannot pay for another round (80 + 100).
The analyst answers in one call with the instructions plus the JSON format from
the starter; `answer()` asks again, up to three times, when a reply cannot be
parsed.

### Results

![Check score per round, and test score](check_score.png)

The initial instructions score 56.0% on `check.json`. Round 1 writes rules for
`change` and `growth` and scores 88.0% (kept); round 2 adds the `share` rule and
reaches 100.0% (kept). The test score is 100/100 (100.0%). The run used 462 of
the 1,500 model calls and took 1.5 minutes.

### What the loop learned

The final `best_instructions.txt` holds three of the Harbour desk's conventions:
`change` is the percentage change `(X at Y2 - X at Y1) / (X at Y1) * 100`;
`growth` is the compound annual growth rate
`((X at Y2 / X at Y1) ^ (1 / (Y2 - Y1)) - 1) * 100`; and a change in a share is
the difference in percentage points,
`(X at Y2 / Total at Y2 - X at Y1 / Total at Y1) * 100`.

`by how much`, `average` and `ratio` never appeared among the mistakes (the
starting analyst already read them the way the desk does, i.e. the absolute
amount, the mean over the two named years, and X over Y), so the loop wrote no
rule for them and the instructions only say to apply the desk's convention. The
three rules it did write match all 280 public answers, and there is no rounding
instruction. The formulas do not guard a zero or negative value at Y1
(`change` divides by it, `growth` assumes it is positive); no public question
tests that case, so the rules are right on this desk but that edge is untested.

### One remaining mistake on test.json

This run has no wrong row in `results.csv`: the analyst answered all 100 test
questions correctly. The closest call is T048, "What was the average Opening
balance over 2018 and 2019?". It answered 11131 against the desk's 11126, a
0.05% gap inside the 0.5% tolerance. The two figures in the table are 13,783
and 8,469, whose mean is 11,126; this is a slip in the arithmetic, not a
missing rule, and it was only marked correct because the tolerance is wide.

## Task 3: Reflection

I used to think of collaborating with AI as handing over a task and checking
the answer. Building the loop for this homework changed that picture. The
optimizer and the analyst did the proposing and the answering, but neither of
them decided what counted as an improvement: I set the check set, the margin
for keeping a rewrite, and the point at which the loop had to stop. My own
work was mostly reading wrong answers rather than writing prompts. That seems
like the right division of labour — the model tries many versions quickly, and
the person says what would make one version better.

So the first guideline I would give is that the person has to own the
definition of "better". An AI will optimise the nearest measurable thing; on
this assignment, without a held-out check set and a margin of two questions,
the loop would have been happy to fit the 80 learn questions and call that
learning. Choosing the measure and the threshold before looking at the results
is a human decision, and it is also what keeps the partnership honest.

The second is to keep a hand in the work. It is tempting to let the agent do
the reading and only approve its output. Here I re-derived a few of the desk's
numbers by hand to see whether the learned formula was right. That is how I
noticed that 88% after round one meant the share rule was still missing while
change and growth were already fixed. A final score alone would have told me
much less.

The third is to make the collaboration bounded and visible. Our loop shows the
optimizer the mistakes it needs, records the attempts that were rejected with
their scores, and only keeps a rewrite that clears a margin; it cannot read
the test set. That pattern seems to generalise: give the model a defined role
and the evidence it needs, write down what changed, and leave the judgement to
a person who can look at the record and disagree.

Finally, building this changed what I notice in my own work. I catch myself
asking whether I can say why I prefer one answer to another, the way the
optimizer had to when it read a wrong answer next to a right one. If I cannot,
the model will simply fill the gap with its default. Working with agents has
made me write my criteria down more often and accept confident answers more
slowly. That, more than speed, is what I would call AI expanding rather than
replacing human judgement.
