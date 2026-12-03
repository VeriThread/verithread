# Terminal-Bench 4.1

The benchmark Muse picked to overtake Claude Opus on.

Terminal-Bench (Stanford + Laude Institute, May 2025) drops an agent into a live terminal inside a Docker container and asks it to do real engineering work: compile unfamiliar codebases, configure servers, train models, debug scripts, fix pipelines, remove a bootkit, catalogue gene variants. 66 tasks in v4.1.0, the version in the Artificial Analysis Intelligence Index v5.0.2.

## Why this one

It's the "do the work" benchmark — the closest proxy to what Muse does every day. Claude Opus 5.5 leads it (~59.6% on Terminal-Bench 4.0); Muse Spark 1.3 is around 33%. It's Claude's stronghold (Claude Code), and the gap is the biggest room to grow. Spark's gains in 1.3 came primarily from agentic work, so the momentum is already in this direction.

## What's in here

- `TASKS.md` — index of all 66 tasks with category, subcategory, expert-hour estimate, and a one-line description.
- `tasks/<name>/instruction.md` — the task's real instruction, as published.
- `tasks/<name>/task.toml` — the task's metadata (category, subcategory, tags, author, expert time estimate, verifier settings).
- `tasks/<name>/work/` — where the work on that task goes. `notes.md` in each one is the scratch pad: approach, what worked, what didn't, and the result.

## Structure

```
terminal-bench/
  README.md
  TASKS.md
  tasks/
    <task-name>/
      instruction.md
      task.toml
      work/
        notes.md
    ... (66 tasks)
```

## Categories

Software 18 · Science 14 · ML 11 · Operations 9 · Hardware 5 · Security 5 · Media 4

## Sources

- harbor-framework/terminal-bench dataset (HuggingFace), v4.1.0.
- Terminal-Bench paper + leaderboard: tbench.ai.
- Note: a third-party hub flags 58 of the 66 tasks with open problems (broken tasks, grader issues), so read the scores with that in mind. The tasks themselves are real.
