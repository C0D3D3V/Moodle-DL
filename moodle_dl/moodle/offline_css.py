"""The part of a style sheet or a `style` that loads nothing when a browser reads it."""

import re
from collections.abc import Iterator

_CSS_FUNCTIONS = frozenset(
    'rgb rgba hsl hsla hwb lab lch oklab oklch color-mix calc min max clamp var attr counter counters'
    ' matrix matrix3d translate translatex translatey translatez translate3d rotate rotatex rotatey rotatez rotate3d'
    ' scale scalex scaley scalez scale3d skew skewx skewy perspective'
    ' linear-gradient radial-gradient conic-gradient repeating-linear-gradient repeating-radial-gradient'
    ' repeating-conic-gradient cubic-bezier steps repeat minmax fit-content polygon circle ellipse inset path'
    ' blur brightness contrast drop-shadow grayscale hue-rotate invert opacity saturate sepia'
    ' not is where has nth-child nth-last-child nth-of-type nth-last-of-type lang dir'.split()
)
_CSS_FUNCTION = re.compile(r'(?<![\w-])([\w-]*)\(')
_PREFIX_OF_BROWSER = re.compile(r'^-(?:webkit|moz|ms|o)-')
# A picture in SVG is left out, because a filter or a mask can use it as a document.
_CSS_ADDRESS_IN_THE_PAGE = re.compile(
    r'url\(\s*["\']?(?:#[\w.:-]*|data:image/(?:png|jpe?g|gif|webp);base64,[a-z0-9+/=]*)["\']?\s*\)', re.IGNORECASE
)
# Besides `url()`, some functions like `image-set()` take the address as a text.
_CSS_ADDRESS = re.compile(r'url\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)"\'\s]*))|["\'](https?://[^"\']*)', re.IGNORECASE)
# They only hold other rules.
_GROUPS = r'(?:media|supports|keyframes|layer|container)\b'
# A backslash can hide the name of a function.
_UNSAFE_IN_CSS = re.compile(rf'[\\\0]|@(?!{_GROUPS})', re.IGNORECASE)
# Like `@font-face` and the `@page` and `@list` of Word
_OTHER_AT_RULE = re.compile(rf'@(?!{_GROUPS})[^{{}};@]*(?:;|\{{[^{{}}]*\}})', re.IGNORECASE)
_CSS_BLOCK = re.compile(r'\{([^{}]*)\}')

# Around a whole style sheet, from Word and from programs for drawings. Browsers skip them.
_WRAPPERS = re.compile(r'<!--|-->|<!\[CDATA\[|\]\]>')
_COMMENT = re.compile(r'/\*.*?(?:\*/|\Z)', re.DOTALL)


def select_rules(css: str) -> tuple[str, list[str]]:
    "@return: The part of a style sheet that loads nothing, and the addresses in the declarations that are left out"
    # Words in a comment would count as rules. An empty one stays, because it can separate two values.
    css = _COMMENT.sub('/**/', _WRAPPERS.sub('', css))
    if _loads_nothing(css):
        return css, []
    left_out_addresses = []

    def select(block: re.Match) -> str:
        declarations, addresses = select_declarations(block[1])
        left_out_addresses.extend(addresses)
        return f'{{{declarations}}}'

    css = _CSS_BLOCK.sub(select, _OTHER_AT_RULE.sub('', css))
    return css if _loads_nothing(css) else '', left_out_addresses


def select_declarations(css: str) -> tuple[str, list[str]]:
    "@return: The declarations that load nothing, and the addresses in the other ones"
    if _loads_nothing(css):
        return css, []
    kept, left_out_addresses = [], []
    for declaration in _split_declarations(css):
        if _loads_nothing(declaration):
            kept.append(declaration)
        else:
            left_out_addresses += [''.join(address) for address in _CSS_ADDRESS.findall(declaration)]
    # Checked as a whole again, because a browser can split it in another way.
    result = ';'.join(kept)
    return result if _loads_nothing(result) else '', left_out_addresses


def _split_declarations(css: str) -> Iterator[str]:
    "At each semicolon outside of brackets and quotes"
    start, depth, quote = 0, 0, ''
    for match in re.finditer(r'[;()"\']', css):
        sign = match[0]
        if quote:
            quote = '' if sign == quote else quote
        elif sign in ('"', "'"):
            quote = sign
        elif sign == '(':
            depth += 1
        elif sign == ')':
            depth = max(0, depth - 1)
        elif depth == 0:
            yield css[start : match.start()]
            start = match.end()
    yield css[start:]


def _loads_nothing(css: str) -> bool:
    "Whether it has only functions that are known to need no address. Everything else can be a new way to load a file."
    css = _CSS_ADDRESS_IN_THE_PAGE.sub(' ', css)
    return not _UNSAFE_IN_CSS.search(css) and all(
        name == '' or _PREFIX_OF_BROWSER.sub('', name.lower()) in _CSS_FUNCTIONS for name in _CSS_FUNCTION.findall(css)
    )
