"""Ask GPTinho a question from the command line.

    python -m src.agent "Which Liverpool midfielder lost the ball most often under pressure?" --team Liverpool --date 2015-11-01
"""

from __future__ import annotations

import argparse
import json
import time

from .agent import DEFAULT_MODEL, ToolStep, ollama_chat_fn, run_agent


def _print_step(step: ToolStep) -> None:
    status = "ERROR" if step.is_error else "ok"
    print(f"\n[tool] {step.tool}  ({status})")
    for key, value in step.arguments.items():
        print(f"  {key}: {value}")
    preview = step.result if isinstance(step.result, str) else json.dumps(step.result, ensure_ascii=False)
    print(f"  -> {preview[:400]}{'...' if len(preview) > 400 else ''}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask GPTinho a tactical question.")
    parser.add_argument("question")
    parser.add_argument("--team", help="upcoming opponent, e.g. Liverpool")
    parser.add_argument("--date", help="simulated matchday date, YYYY-MM-DD")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--think", action="store_true", help="enable the model's thinking mode (slower)")
    parser.add_argument("--save", metavar="FILE", help="save the full trace (tool calls, SQL, results) as JSON")
    args = parser.parse_args()

    start = time.time()
    result = run_agent(
        args.question,
        opponent=args.team,
        simulated_date=args.date,
        chat_fn=ollama_chat_fn(model=args.model, think=args.think),
        on_step=_print_step,
    )
    print("\n" + "=" * 70)
    print(result.answer)
    print("=" * 70)
    print(f"{len(result.steps)} tool calls, {result.llm_calls} LLM calls, {time.time() - start:.0f}s")

    if args.save:
        trace = {"model": args.model, "seconds": round(time.time() - start, 1), **result.to_dict()}
        with open(args.save, "w", encoding="utf-8") as f:
            json.dump(trace, f, indent=2, ensure_ascii=False)
        print(f"Trace saved to {args.save}")


if __name__ == "__main__":
    main()
