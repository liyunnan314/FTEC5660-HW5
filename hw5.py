#!/usr/bin/env python3
"""FTEC5660 HW5 starter: a self-improving analyst for an equity research desk.

How this file works
-------------------
Step 1. You run:  python3 hw5.py --desk public_desk
Step 2. The provided code loads the desk's three files:
          learn.json  last quarter's questions WITH the desk's answers
          check.json  more answered questions, to test a new version
          test.json   new questions (used only at the end, to score you)
Step 3. improve() (YOUR CODE) starts from INITIAL_INSTRUCTIONS, finds the
        analyst's mistakes on learn.json, asks an LLM to rewrite the
        instructions, keeps a new version only if it is better, and repeats.
Step 4. The provided code answers test.json with your best instructions,
        writes best_instructions.txt, history.csv and results.csv, and
        prints your score.

You write the part marked ### YOUR CODE HERE. You may also change
INITIAL_INSTRUCTIONS and answer(). Everything below the line
"Everything below is provided" is ready to use: read it to see what the
helpers do.

Grading: we run YOUR improve() on a DIFFERENT desk whose house style is not
the same as this desk's. Rules you copy from this desk's answers will not
help there: only a loop that really learns will.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import operator
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODEL_NAME = "deepseek-v4-flash"
MAX_ROUNDS = 5      # improve() may rewrite the instructions at most this often
MAX_CALLS = 1500    # model calls improve() may make (about US$0.40)
WORKERS = 16        # questions answered at the same time

# The analyst's first instructions. You may change them, but remember: we
# grade on another desk, so do not write this desk's house style here.
INITIAL_INSTRUCTIONS = (
    "You are an analyst at an equity research desk. You answer questions "
    "about a company's annual report. Use the table and the text. "
    "Read the question carefully: the desk has its own convention for each "
    "kind of question (change, growth, share, by how much, average, ratio)."
)

# The reply format is added after the instructions on every call.
ANSWER_FORMAT = """
Reply with JSON only: {"answer": <a number>}
Give amounts in the units of the table (no $ or commas) and percentages as a
number (12.5 means 12.5%). Do not round to fewer than 4 decimals."""


def answer(llm: Any, instructions: str, item: dict) -> float | None:
    """Answer ONE question with the given instructions; return a number.

    ``item`` has "id", "report" and "question". The model writes the
    arithmetic as a formula and calc() evaluates it, so the result does not
    depend on mental arithmetic. Asks again if the formula cannot be used.
    """
    formula_format = """
Work out the answer as one arithmetic expression and reply with JSON only:
{"formula": "<expression>"}
The expression may contain only numbers copied from the report and
+ - * / ** ( ), e.g. {"formula": "(1496.5 - 1202.9) / 1202.9 * 100"}.
No names, no words, no % sign. Use amounts in the units of the table. Do not
round; keep at least 4 decimals if you divide."""
    prompt = instructions + "\n" + formula_format
    question = item["report"] + "\n\nQUESTION: " + item["question"]
    for _ in range(3):
        reply = ask(llm, prompt, question)
        data = parse_json(reply)
        formula = data.get("formula")
        value = calc(str(formula)) if formula is not None else None
        if value is not None:
            return value
        value = to_float(data.get("answer"))
        if value is not None:
            return value
    return None


KINDS = ("by how much", "share", "ratio", "average", "growth", "change")


def kind_of(question: str) -> str:
    q = question.lower()
    if q.startswith("by how much"):
        return "by how much"
    if "as a share of" in q:
        return "share"
    if q.startswith("what was the ratio"):
        return "ratio"
    if q.startswith("what was the average"):
        return "average"
    if "growth in" in q:
        return "growth"
    return "change"


def pick_mistakes(rows: list[dict], per_kind: int = 2) -> list[tuple[str, dict]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if not row["correct"]:
            groups.setdefault(kind_of(row["question"]), []).append(row)
    picked = []
    for kind in KINDS:
        wrong = groups.get(kind, [])
        if len(wrong) <= per_kind:
            picked += [(kind, row) for row in wrong]
        elif per_kind == 1:
            picked.append((kind, wrong[0]))
        else:
            step = (len(wrong) - 1) / (per_kind - 1)
            picked += [(kind, wrong[round(i * step)]) for i in range(per_kind)]
    return picked


def pick_right(rows: list[dict]) -> list[tuple[str, dict]]:
    picked, seen = [], set()
    for row in rows:
        kind = kind_of(row["question"])
        if row["correct"] and kind not in seen:
            seen.add(kind)
            picked.append((kind, row))
    return picked


def confirmed_text(row: dict) -> str:
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"DESK ANSWER: {row['correct_answer']}")


OPTIMIZER_SYSTEM = (
    "You rewrite the instructions of an analyst who answers questions about "
    "company annual-report tables. Each research desk has its own house style, "
    "and the analyst's answers are marked against the desk's numbers.\n\n"
    "You are shown the analyst's current instructions and some questions it "
    "got wrong, with the desk's correct answer next to its own. A desk applies "
    "one consistent rule to every question of the same kind, but the same "
    "wording means different things to different desks:\n"
    "- change in X from Y1 to Y2: the amount (Y2 - Y1), the percentage change "
    "against Y1, or against Y2\n"
    "- growth in X from Y1 to Y2: the total percentage change, the total "
    "divided by the number of years, or the compound annual rate "
    "((X2 / X1) ** (1 / (Y2 - Y1)) - 1) * 100\n"
    "- how X as a share of Y changed: the difference in percentage points "
    "((X2/Y2 - X1/Y1) * 100), or the percentage change of the share itself\n"
    "- by how much X increased or decreased: the amount or a percentage\n"
    "- average of some years: the simple mean, or a mean weighted by another "
    "row such as revenue\n"
    "- ratio of X to Y: X / Y or Y / X, possibly times 100, possibly less 100\n"
    "There can also be sign conventions (always positive, or signed).\n\n"
    "Work out which calculation reproduces the desk's numbers in the examples "
    "shown and write that into the instructions so the analyst applies it to "
    "every question of the same kind. If the examples disagree, the rule is "
    "not the right one yet: try another from the list. State the formula "
    "exactly: sign, denominator, multiply by 100 or not.\n\n"
    "You are also shown examples of each kind the analyst already answers "
    "right. Use them to confirm the rule for that kind, and test your formula "
    "against their desk answers. The final instructions must give an exact "
    "formula for every kind of question that appears: never leave a kind as "
    "'follow the desk convention'. Write general rules about kinds of "
    "questions, never a rule about one company or one row. Do not add any "
    "rounding rule: answers must stay unrounded.\n\n"
    "Reply with the complete new instructions only, no preamble."
)


def make_prompt(best: str, best_check: float, groups: dict[str, list[dict]],
                picked: list[tuple[str, dict]], right: list[tuple[str, dict]],
                rejected: list[tuple[float, str]]) -> str:
    summary = ", ".join(f"{k} {len(groups[k])}" for k in KINDS if groups.get(k))
    parts = [
        f"CURRENT INSTRUCTIONS (check score {best_check:.1f}%):\n{best}",
        f"Wrong answers by kind: {summary}.",
        "MISTAKES\n\n" + "\n\n".join(
            f"[{k}]\n" + mistake_text(row) for k, row in picked),
        "ALREADY RIGHT (analyst answer = desk answer)\n\n" + "\n\n".join(
            f"[{k}]\n" + confirmed_text(row) for k, row in right),
    ]
    if rejected:
        parts.append(
            "Earlier rewrites tested on the check set and rejected (not better "
            "than the current instructions; do not repeat them):\n"
            + "\n\n".join(f"score {s:.1f}%:\n{t[:500]}" for s, t in rejected[-3:]))
    parts.append("Write the new instructions.")
    return "\n\n".join(parts)


def clean_instructions(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def improve(llm: Any, llm_creative: Any, learn: list[dict], check: list[dict],
            max_rounds: int = MAX_ROUNDS) -> tuple[str, list[dict]]:
    """Your self-improving loop. Return (best instructions, history).

    ``learn`` and ``check`` are lists of answered questions: each item has
    "id", "report", "question" and "answer" (the desk's correct number).

    Useful helpers (provided below):
        score(llm, instructions, items)  -> (accuracy %, rows), one row per
            question: "id", "question", "report", "model_answer",
            "correct_answer", "correct" (1 or 0)
        mistake_text(row)  -> one wrong row as text for the optimizer
        ask(llm, system, user)  -> the model's reply as text

    Suggested steps (Tutorial 11, Part 3):
        1. score INITIAL_INSTRUCTIONS on learn and on check
        2. show some mistakes to llm_creative (your optimizer prompt) and
           ask for better instructions
        3. score the new instructions on check; keep them only if better
        4. repeat up to max_rounds times

    history: one dictionary per round, e.g.
        {"round": 1, "check_score": 71.0, "kept": True, "instructions": "..."}
    """
    ### YOUR CODE HERE
    history: list[dict] = []
    best = INITIAL_INSTRUCTIONS
    best_check, check_rows = score(llm, best, check)
    rejected: list[tuple[float, str]] = []
    learn_rows = None
    guard = len(learn) + len(check) + 8
    for round_no in range(1, max_rounds + 1):
        if best_check >= 100.0 or llm.calls() + guard > llm.limit:
            break
        if learn_rows is None:
            _, learn_rows = score(llm, best, learn)
        rows = learn_rows
        groups: dict[str, list[dict]] = {}
        for row in rows:
            if not row["correct"]:
                groups.setdefault(kind_of(row["question"]), []).append(row)
        if not groups:
            rows = check_rows
            for row in rows:
                if not row["correct"]:
                    groups.setdefault(kind_of(row["question"]), []).append(row)
        if not groups:
            break
        picked = pick_mistakes(rows)
        prompt = make_prompt(best, best_check, groups, picked,
                             pick_right(rows), rejected)
        new = clean_instructions(ask(llm_creative, OPTIMIZER_SYSTEM, prompt))
        if not new:
            break
        new_check, new_rows = score(llm, new, check)
        kept = new_check > best_check
        if kept:
            best, best_check, check_rows = new, new_check, new_rows
            learn_rows = None
        else:
            rejected.append((new_check, new))
        history.append({"round": round_no, "check_score": new_check,
                        "kept": kept, "best_check": best_check,
                        "instructions": new})
    return best, history


# Everything below is provided. No edits are needed.


def load_env_file(path: Path = Path(".env")) -> None:
    """Load the simple KEY=VALUE entries used by this homework."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LimitedLLM:
    """A DeepSeek model that counts its calls and tokens.

    After ``limit`` calls it stops calling DeepSeek and returns an empty
    reply, so a loop that runs too long cannot cost a lot of money.
    Use it like the usual model: llm.invoke(messages) or
    llm.with_structured_output(MyClass).invoke(messages).
    """

    def __init__(self, model: Any, limit: int, counter: dict | None = None,
                 structured: bool = False):
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        self._model = model
        self._structured = structured
        self.limit = limit
        self.counter = counter if counter is not None else {
            "calls": 0, "lock": threading.Lock(),
            "usage": UsageMetadataCallbackHandler()}

    def invoke(self, messages: Any, config: dict | None = None, **kwargs: Any):
        from langchain_core.messages import AIMessage

        with self.counter["lock"]:
            self.counter["calls"] += 1
            over = self.counter["calls"] > self.limit
        if over:
            return None if self._structured else AIMessage(content="")
        config = dict(config or {})
        config["callbacks"] = list(config.get("callbacks") or []) + [
            self.counter["usage"]]
        return self._model.invoke(messages, config=config, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "LimitedLLM":
        inner = self._model.with_structured_output(schema, **kwargs)
        return LimitedLLM(inner, self.limit, self.counter, structured=True)

    def calls(self) -> int:
        return min(self.counter["calls"], self.limit)

    def tokens(self) -> tuple[int, int]:
        meta = self.counter["usage"].usage_metadata.values()
        return (sum(m.get("input_tokens", 0) for m in meta),
                sum(m.get("output_tokens", 0) for m in meta))


def make_llms(limit: int) -> tuple[LimitedLLM, LimitedLLM]:
    """llm (temperature 0) does the work; llm_creative (0.8) rewrites.

    Both share one call counter and one limit.
    """
    from langchain_deepseek import ChatDeepSeek

    kw: dict[str, Any] = dict(model=os.environ.get("HW5_MODEL", MODEL_NAME),
                              timeout=60, max_retries=2)
    if os.environ.get("DEEPSEEK_API_BASE"):
        kw["api_base"] = os.environ["DEEPSEEK_API_BASE"]
    llm = LimitedLLM(ChatDeepSeek(temperature=0, **kw), limit)
    creative = LimitedLLM(ChatDeepSeek(temperature=0.8, **kw), limit, llm.counter)
    return llm, creative


def ask(llm: Any, system: str, user: str) -> str:
    """One call: a system message and a user message; returns the reply text."""
    try:
        reply = llm.invoke([("system", system), ("user", user)])
    except Exception as exc:  # a failed call counts as an empty reply
        print(f"  (model call failed: {str(exc)[:80]})")
        return ""
    return str(getattr(reply, "content", reply) or "")


def parse_json(text: str) -> dict:
    """The first {...} in the text as a dictionary ({} if there is none)."""
    match = re.search(r"\{.*\}", str(text), re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def to_float(value: Any) -> float | None:
    """12.5, '12.5', '12.5%', '$1,452.4', '(135)' -> a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()"))
    except ValueError:
        return None
    return -number if negative else number


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(formula: str) -> float | None:
    """A safe calculator: + - * / ** ( ), round() and abs() on numbers.

    calc("(1496.5 - 1202.9) / 1202.9 * 100") -> 24.408...
    Returns None if the formula is not valid.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            right = ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("power too large")
            return _OPS[type(node.op)](ev(node.left), right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("round", "abs") and not node.keywords):
            return {"round": round, "abs": abs}[node.func.id](*map(ev, node.args))
        raise ValueError("not allowed")

    try:
        text = re.sub(r"(?<=\d),(?=\d{3})", "", str(formula))  # 1,452.4 -> 1452.4
        return float(ev(ast.parse(text, mode="eval")))
    except Exception:
        return None


def is_correct(model_answer: float | None, correct_answer: float) -> int:
    """1 if within 0.5% of the correct number (or within 0.01), else 0."""
    if model_answer is None:
        return 0
    tolerance = max(0.005 * abs(correct_answer), 0.01)
    return int(abs(model_answer - correct_answer) <= tolerance)


def question_only(item: dict) -> dict:
    """The item without its answer: what answer() is allowed to see."""
    return {"id": item["id"], "report": item["report"], "question": item["question"]}


def score(llm: Any, instructions: str, items: list[dict],
          answer_fn: Any = None) -> tuple[float, list[dict]]:
    """Answer every item (WORKERS at a time); return (accuracy %, rows)."""
    answer_fn = answer_fn or answer

    def one(item: dict) -> float | None:
        try:
            return answer_fn(llm, instructions, question_only(item))
        except Exception as exc:
            print(f"  (answer() failed on {item['id']}: {str(exc)[:80]})")
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(one, items))
    rows = []
    for item, model_answer in zip(items, answers):
        rows.append({"id": item["id"], "question": item["question"],
                     "report": item["report"], "model_answer": model_answer,
                     "correct_answer": item["answer"],
                     "correct": is_correct(model_answer, item["answer"])})
    accuracy = 100 * sum(r["correct"] for r in rows) / max(len(rows), 1)
    return accuracy, rows


def mistake_text(row: dict) -> str:
    """One wrong answer as text, ready to paste into an optimizer prompt."""
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"ANALYST ANSWERED: {row['model_answer']}\n"
            f"CORRECT ANSWER: {row['correct_answer']}")


def load_desk(folder: Path) -> dict[str, Any]:
    """The desk's name and its learn, check and test questions."""
    desk = json.loads((folder / "desk.json").read_text(encoding="utf-8"))
    for name in ("learn", "check", "test"):
        desk[name] = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    return desk


def write_history(history: Any, path: Path) -> None:
    rows = [h for h in (history or []) if isinstance(h, dict)]
    keys = sorted({k for h in rows for k in h}, key=lambda k: (k == "instructions", k))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys or ["round"])
        writer.writeheader()
        writer.writerows(rows)


def write_results(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "model_answer", "correct_answer", "correct"])
        for r in rows:
            writer.writerow([r["id"], r["question"], r["model_answer"],
                             r["correct_answer"], r["correct"]])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run FTEC5660 HW5 on one desk")
    parser.add_argument("--desk", required=True, type=Path,
                        help="folder with desk.json, learn.json, check.json, test.json")
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help=f"rounds for improve() (at most {MAX_ROUNDS})")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file()                                        # read the API key
    desk = load_desk(args.desk)                            # Step 2
    print(f"Desk: {desk['desk']}  learn {len(desk['learn'])}, "
          f"check {len(desk['check'])}, test {len(desk['test'])}")
    start = time.time()

    llm, creative = make_llms(MAX_CALLS)                   # Step 3: your loop
    instructions, history = improve(llm, creative, desk["learn"], desk["check"],
                                    min(args.rounds, MAX_ROUNDS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise SystemExit("improve() must return the instructions as text")
    t_in, t_out = llm.tokens()
    print(f"improve(): {llm.calls()} model calls, {t_in:,} / {t_out:,} tokens"
          + ("  (call limit reached!)" if llm.calls() >= MAX_CALLS else ""))
    Path("best_instructions.txt").write_text(instructions, encoding="utf-8")
    write_history(history, Path("history.csv"))

    test_llm, _ = make_llms(5 * len(desk["test"]))         # Step 4: the test
    accuracy, rows = score(test_llm, instructions, desk["test"])
    write_results(rows, Path("results.csv"))
    minutes = (time.time() - start) / 60
    print(f"Wrote best_instructions.txt, history.csv, results.csv ({minutes:.1f} min).")
    print(f"Test score: {sum(r['correct'] for r in rows)}/{len(rows)} "
          f"({accuracy:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
