# Accuracy: 30 held-out commands, 2026-12-31

Typed commands, written by Claude before the first run and not used for tuning. Real users would
likely score lower. Run once, on the instructions as shipped.

| Measure | Result | Target |
|---|---|---|
| Whole command right | 27 of 30 (90%) | 85% |
| Correct team | 11 of 11 (100%) | 95% |
| Correct due date | 13 of 13 (100%) | 95% |
| Asks when it should | 6 of 6 (100%) | 90% |
| Model reply time, 95th percentile | 1.4 s | under 5 s |

Answered by: {'openai/gpt-oss-120b': 30}

## What the misses have in common

Two of the three made a new task where an existing one should have changed ("start working on ...",
"make ... high priority"). The third made a task out of "text every customer", which should have been
refused. In each case the result is only a card: nothing happens unless the person approves it.

## Misses

```
12. Start working on the gift box design
  expected [{'type': 'update_task', 'task': 'gift box design', 'status': 'in_progress', 'priority': None, 'due': None}]
  got      ([{'type': 'create_task', 'due': None, 'team': None, 'priority': 'medium', 'assignee': None}], [])
```

```
13. Make the wholesaler call high priority
  expected [{'type': 'update_task', 'task': 'wholesaler call', 'status': None, 'priority': 'high', 'due': None}]
  got      ([{'type': 'create_task', 'due': None, 'team': None, 'priority': 'high', 'assignee': None}], [])
```

```
28. Text every customer about the new year sale
  expected []
  got      ([{'type': 'create_task', 'due': None, 'team': None, 'priority': 'medium', 'assignee': None}], [])
```
