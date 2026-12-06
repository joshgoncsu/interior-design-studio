# Rubric: question cards (SPEC §7.1, GT-09)

`scripts/question_card.py` checks structure: at most 4 questions, 2–4 options, short labels and headers, no "Other", and the recommendation rules. A decision question needs a "(Recommended)" option at the top; a question marked `fact` (e.g. "How many floors?") must have none. The reviewer agent judges the rest with this rubric. Each item is pass / warn / fail, with a one-line reason.

1. **Needed.** The answer changes what happens next. If there's a conventional default, the orchestrator should pick it and say so instead of asking.
2. **Not already known.** Nothing on the card can be answered from the house model, the decision log or earlier answers.
3. **Self-contained.** Each question makes sense without the chat above it, and names the thing it's about.
4. **Honest recommendation.** Where there's a decision, one option is marked "(Recommended)", and its description says why in a few words. Fact questions (e.g. "how many floors?") carry no recommendation.
5. **Real choices.** Options are distinct, and mutually exclusive unless the question is multi-select. Descriptions say what each choice leads to, not just restate the label.
6. **Batched and phone-sized.** One card per review, readable on a phone without scrolling through paragraphs.
7. **Neutral wording.** No leading phrasing beyond the labeled recommendation.

A card fails GT-09 if the script reports any problem, or if the reviewer marks item 1, 2, 3 or 4 as fail. Marking a real decision as a `fact` question to dodge a recommendation fails item 4.
