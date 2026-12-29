"""Prompts the composer picks in the AI client. Each looks first and changes nothing unasked."""

from fl_mcp.core import mcp

ASK_FIRST = "Change nothing until I pick. Then do only that, and tell me how to go back."


@mcp.prompt
def review_my_mix() -> str:
    """Listen to the mix and suggest what to improve."""
    return (
        "Review the mix of the project open in FL Studio. Read it with fl_overview and "
        "fl_get_mixer. Ask me before you render, because that closes and reopens FL, then "
        "measure the render with fl_analyze_audio. Tell me what already works, then the three "
        f"changes that would help most, each with its reason and exact setting. {ASK_FIRST}"
    )


@mcp.prompt
def suggest_a_part(part: str = "bassline") -> str:
    """Ideas for a new part that fits the current pattern, such as a bassline or a melody."""
    return (
        f"Suggest a {part} for the pattern I am on in FL Studio. See fl_status for my focus and "
        "read the notes that are there to find key, chords and rhythm. Describe three different "
        "ideas in a sentence or two each: notes, rhythm and sound. "
        f"{ASK_FIRST} Write it into its own channel so my parts stay as they are."
    )


@mcp.prompt
def arrange_my_ideas() -> str:
    """Plan a song out of the patterns that exist."""
    return (
        "Plan an arrangement from the patterns in the project open in FL Studio. Read them with "
        "fl_get_clips and fl_get_notes. Give me one plan as a table: section, bars, what plays, "
        f"and what builds or drops. Say which parts are missing. {ASK_FIRST} Build it in a new "
        "arrangement so mine stays."
    )


@mcp.prompt
def catch_up() -> str:
    """See what I changed since you last looked."""
    return (
        "I kept working in FL Studio. Call fl_status and fl_changes, then tell me in a few lines "
        "what changed and how it fits what we were doing. Do not change anything."
    )
