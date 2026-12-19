# Rubric: layout options (SPEC §8.4)

The reviewer judges each option of a layout proposal with the option, its re-check report (`scripts/scenario.py check`), the rules and the decision log. Each item is pass / warn / fail with a one-line reason that names the rule ID or the item.

1. **No new ERROR.** A new ERROR in the re-check is disqualifying (fail), unless every item it names is as built (a data problem in the scan or model, not something the option does). A new ERROR naming a planned item always fails.
2. **Every new WARN is accounted for.** Each new WARN cites its rule ID and is either accepted in the rationale (with why) or fixed in the option. A WARN the rationale ignores is a warn.
3. **Planned items are marked.** Everything the option adds or changes carries `src: proposal` after apply, and findings naming them say "(planned)". An as-built item changed without that mark fails.
4. **Brief honoured.** The option does what the brief asked, in the room it named, and the rationale says how.
5. **Decisions really shaped it.** The decision context (`scripts/decisions.py context`) is the input; `scripts/decisions.py check-proposal` has already checked the mechanics (every current decision listed in `decisions_considered`, every `shaped_by` id real, no option tagged with a style a current thumbs-down passed on). The reviewer judges what a script can't: does each cited decision actually show in the option (a thumbs-down on a style is answered by a different choice, not by a sentence; a thumbs-up is built on, not just quoted), does the rationale say how, and does the option avoid what the owner passed on even where it carries no tag (a modern look under a traditional label)? A citation that changes nothing in the option, or an empty `shaped_by` where a decision plainly applies, is a warn; an option that repeats something the owner passed on is a fail.
6. **Structural flags.** Anything touching a bearing wall, plumbing, gas or a new circuit is in `structural` for a licensed pro. A structural change hidden in the patch fails.
7. **Options really differ.** The options differ in substance (a different wall, a different run), not in sizes or labels. Two near-copies is a warn; three is a fail.
8. **No guessed numbers.** The rationale and `expected_findings` don't state clearances the checker didn't compute; low-confidence (L) values driving the choice are flagged for a tape check.

An option fails if item 1, 3 or 6 fails, or if item 5 finds it repeating a rejected choice. A proposal with every option failing goes back to the drafter once, then to the orchestrator.
