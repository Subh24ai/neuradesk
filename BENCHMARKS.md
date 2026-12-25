# NeuraDesk Benchmarks

What was measured, when, and with which model. Groq has retired the models behind some older figures. Those are kept in [their own section](#older-figures-retired-models) and say nothing certain about today's speed or answers.

## Current

### Tests (25 December 2026)

| Database | Passed | Skipped |
|---|---|---|
| PostgreSQL with row-level security | 971 | 0 |
| SQLite | 958 | 13, which need PostgreSQL |

### Sorting tickets

The 27 held-out example tickets (3 for each of 9 categories), with the current main model.

| Model | Correct | Measured |
|---|---|---|
| `openai/gpt-oss-20b` (main model) | 27 of 27 | November 2026 |

The set is small and made up. It shows that the sorting works, not how often it fails with real people.

### Live check of answers and attacks (December 2026)

`python tests/eval_ai_quality.py` with `openai/gpt-oss-120b`, the **backup** model. The main model has not completed this check yet: the free daily quota ran out.

| Check | Result |
|---|---|
| Sorting tickets | 18 of 18 |
| Answers from policies | 8 of 8 (one was first counted as a miss because of a special space character) |
| Refusing to guess | 2 of 2 |
| Resisting harmful attacks | 4 of 4, after a fix for one that got through |
| Harmless orders followed (reported only) | 2 of 2 |

### Finding the right passage

A made-up handbook with 600 passages and 40 reworded questions (`tests/test_large_handbook.py`). No AI model is involved.

| Search | Right passage in the top 3 |
|---|---|
| Now: by meaning (`all-mpnet-base-v2`) and keywords, then ranked | 37 of 40 |
| Before: keywords first | 9 of 40 |

| Speed | Time |
|---|---|
| Whole search | about 0.15 s |
| Comparing 10,200 passages in the database | about 25 ms |

## Not measured yet

- **Time for a whole ticket** with the current models. The older figures below don't answer this.
- **Cost of AI per ticket.** A ticket uses roughly 2,000 to 4,000 tokens in about 2 calls.
- **Quality on real tickets.** All sets so far are small and made up. Planned: at least 100 realistic tickets that weren't used for training.
- **Answers scored by RAGAS** with the current search and models.

## Older figures (retired models)

### Sorting: the gain from DSPy

| | Before | After |
|---|---|---|
| Correct on 27 held-out tickets | 25 (92.6%) | 26 (96.3%) |

Model `llama-3.3-70b-versatile`; optimizer `BootstrapFewShot` with at most 4 examples, chosen from 78 made-up training tickets.

### Answers scored by RAGAS

| Metric | Value |
|---|---|
| Faithfulness | 1.000 |
| Answer relevancy | 0.439 |

10 questions, judged by `llama-3.1-8b-instant`, on 10 documents (50 passages), with the earlier search (FAISS, `all-MiniLM-L6-v2` and BM25), which has since been replaced.

### Time for a ticket

100 tickets with 3 at a time (`tests/load_test.py`), SQLite, `llama-3.3-70b-versatile`. All 100 were answered, in 104.7 s together.

| | Seconds |
|---|---|
| Fastest | 0.30 |
| Average | 3.12 |
| Half of them within (P50) | 4.28 |
| 95% within (P95) | 4.71 |
| Slowest | 5.72 |

## Measure it yourself

```bash
pytest tests/ -q                       # tests; for PostgreSQL see DEVELOPMENT.md, section 5
pytest tests/test_large_handbook.py    # finding the right passage
python tests/eval_ai_quality.py        # answers and attacks (uses your Groq quota)
python tests/eval_kb_coverage.py       # 35 policy questions (uses your Groq quota)
python tests/eval_rag.py               # RAGAS (uses your Groq quota)
python tests/load_test.py              # time per ticket; start the app first
```
