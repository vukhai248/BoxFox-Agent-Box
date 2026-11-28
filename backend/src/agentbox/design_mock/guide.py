"""`mock_guide`: the on-demand canvas design skill (read once before designing, not sent every turn)."""
from __future__ import annotations

from typing import Any

ALL_GUIDE_TOPICS = ("workflow", "quality", "build", "edit")
GUIDE_TOPICS = ("workflow", "quality", "build", "edit", "slides")

GUIDE: dict[str, str] = {
    "workflow": (
        "Workflow:\n"
        "1. Clarify goal, users and screens; ask 1-2 questions only if key info is missing.\n"
        "2. Call mock_context (tokens, components and folders). Read at most 2 project files "
        "only to match an existing screen; prefer mock_context refresh: true. "
        "style.set its styleHead if UI exists, else 5-7 colours, 1-2 fonts, 3 radii, 4px scale.\n"
        "3. Sizes: app 390 (tablet 768); website one 1440 screen with @media 768/390 responsive CSS "
        "(not 3 frames; owner checks widths with Responsive); email 600; social/banner/print artboard with height. "
        "frame.create all, then build each in 4-6 mock_edit calls (~1.5-3 KB).\n"
        "4. Run mock_lint and fix issues.\n"
        "5. Summarize and list decisions."
    ),
    "quality": (
        "Quality:\n"
        "- One spacing scale (4/8/12/16/24/32); 4-5 type sizes, body >= 14px, nothing < 12px.\n"
        "- Contrast >= 4.5:1 (3:1 for 24px+ or bold 19px+); tap targets >= 44px.\n"
        "- Empty, loading and error states where applicable.\n"
        "- Realistic content in the owner's language (names, prices, dates), no lorem ipsum.\n"
        "- Same header, nav, buttons and tokens on every screen; colours via tokens only."
    ),
    "edit": (
        "Edit:\n"
        "- Edit in place: mock_outline (or mock_read one node), then node.text/attrs/replace "
        "on that target; never rebuild for small edits.\n"
        "- node.move to reorder; node.copy to repeat; input.fill for sample input.\n"
        "- If already built in code, note it now differs and offer to update.\n"
        "- Variants: new frames (or ask owner to duplicate); never overwrite the chosen one.\n"
        "- Comments (💬 in mock_outline): fix in place, then mock_comments resolve; reply only to ask."
    ),
    "build": (
        "Build (mock_handoff, mock_check, mock_mark); scope x mode:\n"
        "- screen: whole frame in screens folder.\n"
        "- part: one node into an existing screen.\n"
        "- layout: grid, regions and order only; project content and style.\n"
        "- style: colours, type, radii, shadows into theme; no markup.\n"
        "- component: one node as a reusable component.\n"
        "- mode guide: fit project components/tokens; exact: copy structure, classes and CSS.\n"
        "- After running locally, mock_compare checks structure/text on localhost vs mock."
    ),
    "slides": (
        "Slides:\n"
        "- One deck id per deck; 5-12 slides unless asked.\n"
        "- Size: 16:9 1280x720 unless asked (1920x1080 for full HD, 1080x1350 for a carousel).\n"
        "- Set the deck theme once with style.set.\n"
        "- One idea per slide: title <= 8 words, body text >= 24px, <= 40 words per slide, no scrolling.\n"
        "- Put speaker notes in notes (frame.create / frame.notes), not on the slide.\n"
        "- Build slide by slide (optional index); reorder with deck.order.\n"
        "- Check mock_lint and fix issues."
    ),
}


def guide(topic: str | None = None) -> dict[str, Any]:
    """The guide text for one topic, or all general topics joined (<= 2,000 characters; excludes `slides`)."""
    if topic is None:
        return {"topic": "all", "guide": "\n\n".join(GUIDE[name] for name in ALL_GUIDE_TOPICS)}
    return {"topic": topic, "guide": GUIDE[topic]}
