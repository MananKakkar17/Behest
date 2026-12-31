# Accuracy: 70 tuning commands, 2026-12-31

Typed commands, written by Claude, not by real users. Model: openai/gpt-oss-120b (all 70).

| Measure | Result | Target |
|---|---|---|
| Whole command right | 67 of 70 (96%) | 85% |
| Correct team | 37 of 37 (100%) | 95% |
| Correct due date | 37 of 37 (100%) | 95% |
| Asks when it should | 13 of 13 (100%) | 90% |
| Model reply time, 95th percentile | 1.5 s | under 5 s |

## Misses

- "Start the product photo shoot": made a new task instead of changing the existing one.
- "Make the order form fix high priority": said it was unclear.
- "Assign the courier call to Ravi": made a new task for Ravi. Behest cannot reassign a task.

## Backup model

openai/gpt-oss-20b is used when the main model cannot answer. At first it gave no usable reply to more
than half of what it was asked: Groq's schema check kept refusing its output. It is now given the
schema to read and asked for plain JSON, and the app checks the reply as strictly as before.

On the 26 commands it had failed or got wrong, it then answered all 26 and got 19 right. These are the
hardest ones, so this is not its overall score. It is weaker than the main model: besides the misses
above, it made cards for "rename" and "mark as paid", which Behest cannot do.

## Not measured

- Spoken recordings.
- The backup model on all 70.

See `heldout.md` for the score on commands that nothing was tuned on.
