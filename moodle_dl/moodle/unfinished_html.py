"""Ends what a page starts and never ends, so that every release of Python reads the page in the same way."""

import re

# A browser ends a comment at each of these, old releases of Python only at "-->".
_ODD_END_OF_COMMENT = re.compile(r'(?<=<!--)-?>|--!>')
# Old releases of Python raise an error for a section with an unknown name.
_SECTION_WITHOUT_CDATA = re.compile(r'<!\[(?!CDATA\[)')
_START_OF_MARKUP = re.compile(r'<(?:[a-zA-Z!?]|/.)', re.DOTALL)


def end_unfinished_markup(page: str) -> str:
    """
    Old releases of Python (3.11.3, 3.12.3) search the whole rest of the page again for every "<" whose end is missing,
    which can take minutes. New ones drop the unfinished part, like a browser.
    """
    page = _ODD_END_OF_COMMENT.sub('-->', page)
    page = _SECTION_WITHOUT_CDATA.sub('<!x', page)
    unfinished_tag = _START_OF_MARKUP.search(page, page.rfind('>') + 1)
    if unfinished_tag:
        page = page[: unfinished_tag.start()]
    # Both show nothing if the page has only mentioned the start, for example in a script.
    if page.rfind('<!--') > page.rfind('-->'):
        page += '<!---->'
    if page.rfind('<![CDATA[') > page.rfind(']]>'):
        page += '<![CDATA[]]>'
    return page
