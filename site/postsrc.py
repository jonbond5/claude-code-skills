"""The ONE definition of what a post's source holds that the page does not show.

A post.md carries notes for the author: HTML comments, markdown comment lines
(`[//]: # (...)`), and everything from a `---SOURCE MAP---` line on. The page never
shows any of them.

build.py imports this to render. publish/export.py imports the same function to
strip those notes from the post.md it publishes, so the public source holds only
what the page renders. One function, so the two cannot drift apart.
"""
import re

SOURCE_MAP = "---SOURCE MAP---"
_COMMENT = re.compile(r"<!--.*?-->", re.S)

# A markdown "comment" is a link-reference definition nobody references, under ANY label --
# `[//]: # (text)`, `[comment]: <> (text)`, `[note]: # "text"` (the title may be (...), "..." or
# '...'). python-markdown swallows every unreferenced definition, so the label is not what makes it
# a comment; a `#` or `<>` target is. Footnote definitions (`[^x]: ...`) are NOT comments. python-markdown consumes such a line
# only when it STARTS a block, so only a block-start line is removed here (the first line of
# the text, or one preceded by a blank line). One in the middle of a paragraph is left alone --
# it renders literally, removing it would change the page, and the site gate then refuses it.
MD_COMMENT_RE = re.compile(
    r"(?:\A|(?<=\n\n))[ ]{0,3}\[(?!\^)[^\]\n]*\]:[ \t]*(?:#|<>)[ \t]*"
    r"(?:\([^\n]*\)|\"[^\n]*\"|'[^\n]*')?[ \t]*(?:\n|\Z)")


def strip_post_notes(text):
    """Drop everything from the first source-map line on, then every HTML comment, then every
    block-start markdown comment line.

    Order matters and is build.py's historical order: the map is cut first, so a
    comment opened inside the map never swallows visible text, and the first `-->`
    closes a comment (a nested-looking comment leaves its tail behind).
    """
    text = _COMMENT.sub("", text.split(SOURCE_MAP)[0])
    while True:   # consecutive definitions: removing one exposes the next as block-start
        new = MD_COMMENT_RE.sub("", text)
        if new == text:
            return text
        text = new
