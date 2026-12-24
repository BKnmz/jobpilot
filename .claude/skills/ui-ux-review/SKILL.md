---
name: ui-ux-review
description: Review or change JobPilot's web interface for usability, clarity and accessibility. Use before and after changing any page, form, list, button, message or layout, and when asked for a UI, UX or web design review.
---

# UI/UX review

JobPilot's users are job seekers, many of them not technical. Judge every screen by one question:
does a person who has never seen it know what to do next, without help?

## How to review

1. Look at the real page: run it with sample data and take screenshots at 1280 px and 700 px. Do not
   judge from code alone.
2. Walk through each state: first start, half set up, working, empty, blocked, error, many items.
3. Check the project rules below, then the categories in `references/quick-reference.md`. Work in this
   order: accessibility, interaction, forms and feedback, layout, navigation, text and colour.
   Skip what does not apply (native apps, maps, 3D, animation presets, design tokens).
4. Report only problems a user would notice, ranked. For each: where, what goes wrong for the user, the
   rule name, and the smallest fix. Streamlit limits what can be styled; prefer fixes it supports.

## Project rules (they win over the general rules)

- One vertical page. Finished sections fold to one line. Setup is not a step.
- At most one filled (primary) button visible at a time.
- The logo is at the top; the coffee link is at the top and in the footer.
- Long lists stay short: the best items first, the rest on request.
- Plain words, no jargon. Every error says what happened and what to do next.
- Never remove a safety note, a confirmation or an undo to save space.
- Scraped or AI-written text is always escaped (`common.esc`, `common.md_escape`).

`references/quick-reference.md` mentions scripts, `--domain` options and CSV files of the original skill.
They are not included here and not needed.
