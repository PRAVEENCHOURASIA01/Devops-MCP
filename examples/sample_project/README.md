# textstats

A tiny text-statistics library used as the demonstration project for DevOps MCP.

```python
from textstats import word_count, top_words, reading_time_minutes

word_count("the cat and the hat")
top_words("the cat and the hat", 1)
reading_time_minutes("word " * 400)
```

Run the tests with `pytest` from this directory.
