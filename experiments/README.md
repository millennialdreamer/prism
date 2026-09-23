# Experiments

One-off probes, kept because the README and CHANGELOG cite numbers that came out
of them. They are evidence, not product code: they read a local `prism.db` and a
local API key, and they will not run as-is for anyone else.

| script | what it measured | where the result is quoted |
| --- | --- | --- |
| `probe_jev_chinese.py` | Can Jev read Chinese at all? Human labels frozen in the file *before* any API call, so the grading could not drift to fit the answers. | phase-one finding |
| `probe_jev_context_ab.py` | Title only vs title + body, same questions, same labels. 79% → 96% on the posts an independent labeller found unambiguous. | the `known_limitations` block in `framework/config/card_xhs_content.yml`, and the README |

Two notes on method, both learned the hard way:

**Grade against labels made before you see the answers.** The first version of the
A/B graded title+body results against labels derived from titles alone — the wrong
ruler — and appeared to show that context *hurt*.

**Then check your labels against someone else's.** Re-labelling from the full text
produced seven corrections that all happened to agree with the model, which is
exactly what confirmation bias looks like from the inside. An independent blind
labelling (same posts, no access to the model's answers) confirmed five and
overturned one. The final numbers are graded against that external set.
