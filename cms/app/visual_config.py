"""Validation and CSS generation for the visual site builder.

The builder edits a small, declarative overlay on top of the existing public
pages.  It never stores or executes HTML, JavaScript or arbitrary CSS: text is
plain text, links are restricted to safe schemes, and style properties/values
are checked against an explicit allowlist.
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

VISUAL_SCHEMA_VERSION = 1
VISUAL_VERSION_KEEP = 30

VISUAL_PAGES = {
    'home': {
        'label': 'Главная',
        'paths': {'ru': '/', 'en': '/en'},
        'needs_project': False,
    },
    'catalog': {
        'label': 'Каталог проектов',
        'paths': {'ru': '/projects', 'en': '/en/projects'},
        'needs_project': False,
    },
    'publications': {
        'label': 'Публикации',
        'paths': {'ru': '/publications', 'en': '/en/publications'},
        'needs_project': False,
    },
    'links': {
        'label': 'Ссылки',
        'paths': {'ru': '/links', 'en': '/en/links'},
        'needs_project': False,
    },
    'project': {
        'label': 'Страница проекта',
        'paths': {'ru': '/project', 'en': '/en/project'},
        'needs_project': True,
    },
}
VISUAL_LANGS = ('ru', 'en')

MAX_VISUAL_NODES = 500
MAX_VISUAL_CUSTOM = 300
MAX_VISUAL_DEPTH = 8
MAX_VISUAL_JSON_BYTES = 2 * 1024 * 1024
MAX_VISUAL_TEXT = 5000
MAX_VISUAL_HEADING = 500
MAX_VISUAL_BUTTON_TEXT = 200
MAX_VISUAL_URL = 2000
MAX_VISUAL_ALT = 500
MAX_VISUAL_STYLE_PROPS = 60
MAX_VISUAL_STYLE_VALUE = 200
MAX_VISUAL_ORDER = 10000

CUSTOM_TYPES = {
    'section', 'container', 'row', 'grid',
    'heading', 'text', 'eyebrow', 'button', 'image',
    'spacer', 'divider', 'project-grid', 'social-links',
    'clone',
}

ANCHOR_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z')
CUSTOM_ID_RE = re.compile(r'custom-[0-9a-f]{8,32}\Z')
CATEGORY_RE = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}\Z')

_MODE_KEYS = ('desktop', 'tablet', 'mobile')
_SAFE_VALUE_MARKERS = (';', '{', '}', '<', '>', '\\', 'url(', 'expression',
                       '@', '/*', '*/', '!important')


class VisualValidationError(ValueError):
    pass


def page_label(page: str) -> str:
    return VISUAL_PAGES[page]['label']


def page_path(page: str, lang: str, project_id: str | None = None) -> str:
    path = VISUAL_PAGES[page]['paths'][lang]
    if VISUAL_PAGES[page].get('needs_project') and project_id:
        path = f'{path}?id={quote(str(project_id), safe="")}'
    return path


def empty_document(page: str, lang: str) -> dict:
    return {
        'schema': VISUAL_SCHEMA_VERSION,
        'page': page,
        'lang': lang,
        'overrides': {},
        'custom': [],
    }


def canonical_json(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _fail(message: str):
    raise VisualValidationError(message)


def _text(value, field: str, limit: int, required: bool = False) -> str:
    if not isinstance(value, (str, int, float, bool)):
        _fail(f'Invalid {field}')
    result = str(value)
    if required and not result.strip():
        _fail(f'{field} is required')
    if len(result) > limit:
        _fail(f'{field} is too long')
    if any(0xD800 <= ord(char) <= 0xDFFF for char in result):
        _fail(f'Invalid {field}')
    if any(ord(char) < 32 and char not in '\n\t' for char in result):
        _fail(f'Invalid {field}')
    return result


def _bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        _fail(f'Invalid {field}')
    return value


def _order(value, field: str) -> int:
    if isinstance(value, bool):
        _fail(f'Invalid {field}')
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        _fail(f'Invalid {field}')
    if result < 0 or result > MAX_VISUAL_ORDER:
        _fail(f'Invalid {field}')
    return result


def _safe_url(value, field: str, image: bool = False) -> str:
    if not isinstance(value, str):
        _fail(f'Invalid {field}')
    result = value.strip()
    if not result:
        return ''
    if len(result) > MAX_VISUAL_URL:
        _fail(f'{field} is too long')
    if any(ord(char) < 32 or ord(char) == 127 for char in result):
        _fail(f'Invalid {field}')
    if result.startswith('//') or result.startswith('\\\\'):
        _fail(f'Invalid {field} (protocol-relative URLs are not allowed)')
    if result.startswith('/') or result.startswith('#'):
        return result
    try:
        parsed = urlsplit(result)
    except ValueError:
        _fail(f'Invalid {field}')
    scheme = parsed.scheme.lower()
    allowed = {'http', 'https'} if image else {'http', 'https', 'mailto', 'tel'}
    if scheme not in allowed:
        _fail(f'Unsafe URL scheme in {field}')
    if scheme in ('http', 'https') and not parsed.netloc:
        _fail(f'Invalid {field}')
    return result


def _color(value: str) -> str:
    v = _clean_value(value, 'color')
    low = v.lower()
    if low in ('transparent', 'currentcolor') or low in _NAMED_COLORS:
        return v
    if re.fullmatch(r'#[0-9a-fA-F]{3,8}', v):
        return v
    if re.fullmatch(r'(?:rgb|rgba|hsl|hsla)\([0-9.,%/\s+-]+\)', v, re.I):
        return v
    _fail(f'Invalid color: {value}')


_NAMED_COLORS = {
    'aliceblue', 'antiquewhite', 'aqua', 'aquamarine', 'azure', 'beige',
    'bisque', 'black', 'blanchedalmond', 'blue', 'blueviolet', 'brown',
    'burlywood', 'cadetblue', 'chartreuse', 'chocolate', 'coral',
    'cornflowerblue', 'cornsilk', 'crimson', 'cyan', 'darkblue', 'darkcyan',
    'darkgoldenrod', 'darkgray', 'darkgreen', 'darkgrey', 'darkkhaki',
    'darkmagenta', 'darkolivegreen', 'darkorange', 'darkorchid', 'darkred',
    'darksalmon', 'darkseagreen', 'darkslateblue', 'darkslategray',
    'darkslategrey', 'darkturquoise', 'darkviolet', 'deeppink', 'deepskyblue',
    'dimgray', 'dimgrey', 'dodgerblue', 'firebrick', 'floralwhite',
    'forestgreen', 'fuchsia', 'gainsboro', 'ghostwhite', 'gold', 'goldenrod',
    'gray', 'green', 'greenyellow', 'grey', 'honeydew', 'hotpink',
    'indianred', 'indigo', 'ivory', 'khaki', 'lavender', 'lavenderblush',
    'lawngreen', 'lemonchiffon', 'lightblue', 'lightcoral', 'lightcyan',
    'lightgoldenrodyellow', 'lightgray', 'lightgreen', 'lightgrey',
    'lightpink', 'lightsalmon', 'lightseagreen', 'lightskyblue',
    'lightslategray', 'lightslategrey', 'lightsteelblue', 'lightyellow',
    'lime', 'limegreen', 'linen', 'magenta', 'maroon', 'mediumaquamarine',
    'mediumblue', 'mediumorchid', 'mediumpurple', 'mediumseagreen',
    'mediumslateblue', 'mediumspringgreen', 'mediumturquoise',
    'mediumvioletred', 'midnightblue', 'mintcream', 'mistyrose', 'moccasin',
    'navajowhite', 'navy', 'oldlace', 'olive', 'olivedrab', 'orange',
    'orangered', 'orchid', 'palegoldenrod', 'palegreen', 'paleturquoise',
    'palevioletred', 'papayawhip', 'peachpuff', 'peru', 'pink', 'plum',
    'powderblue', 'purple', 'rebeccapurple', 'red', 'rosybrown', 'royalblue',
    'saddlebrown', 'salmon', 'sandybrown', 'seagreen', 'seashell', 'sienna',
    'silver', 'skyblue', 'slateblue', 'slategray', 'slategrey', 'snow',
    'springgreen', 'steelblue', 'tan', 'teal', 'thistle', 'tomato',
    'turquoise', 'violet', 'wheat', 'white', 'whitesmoke', 'yellow',
    'yellowgreen',
}


def _clean_value(value, field: str) -> str:
    if isinstance(value, bool):
        _fail(f'Invalid {field}')
    v = str(value).strip()
    if not v or len(v) > MAX_VISUAL_STYLE_VALUE:
        _fail(f'Invalid {field}')
    lowered = v.lower()
    if any(marker in lowered for marker in _SAFE_VALUE_MARKERS):
        _fail(f'Unsafe CSS value in {field}')
    return v


def _length(value: str, allow_auto: bool = False, allow_none: bool = False,
            allow_negative: bool = False, max_number: float = 10000) -> str:
    v = _clean_value(value, 'length')
    low = v.lower()
    if allow_auto and low == 'auto':
        return 'auto'
    if allow_none and low == 'none':
        return 'none'
    match = re.fullmatch(r'(-?\d{1,6}(?:\.\d{1,3})?)(px|rem|em|%|vh|vw|svh|svw)?', v, re.I)
    if not match:
        _fail(f'Invalid length: {value}')
    number = float(match.group(1))
    if not allow_negative and number < 0:
        _fail(f'Negative length is not allowed: {value}')
    if abs(number) > max_number:
        _fail(f'Length is too large: {value}')
    return f'{match.group(1)}{(match.group(2) or "").lower()}'


def _line_height(value: str) -> str:
    v = _clean_value(value, 'line-height')
    if v.lower() == 'normal':
        return 'normal'
    if re.fullmatch(r'\d{1,2}(?:\.\d{1,3})?', v):
        number = float(v)
        if number < 0.5 or number > 4:
            _fail('Line height is out of range')
        return v
    return _length(v)


def _opacity(value: str) -> str:
    try:
        number = float(_clean_value(value, 'opacity'))
    except ValueError:
        _fail('Invalid opacity')
    if number < 0 or number > 1:
        _fail('Opacity must be between 0 and 1')
    return f'{number:g}'


def _int_range(value: str, minimum: int, maximum: int, field: str) -> str:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        _fail(f'Invalid {field}')
    if number < minimum or number > maximum:
        _fail(f'{field} is out of range')
    return str(number)


def _enum(*values):
    allowed = {value.lower() for value in values}

    def validator(value: str) -> str:
        v = _clean_value(value, 'value').lower()
        if v not in allowed:
            _fail(f'Unsupported value: {value}')
        return v
    return validator


def _font_family(value: str) -> str:
    v = _clean_value(value, 'font-family')
    parts = [part.strip().strip('"\'').lower() for part in v.split(',')]
    allowed = {'dm sans', 'manrope', 'inter', 'system-ui', 'sans-serif',
               'serif', 'monospace', 'georgia', 'ui-monospace'}
    if not parts or any(part not in allowed for part in parts):
        _fail('Unsupported font family')
    return v


def _border_radius(value: str) -> str:
    v = _clean_value(value, 'border-radius')
    parts = v.split()
    if len(parts) not in (1, 2):
        _fail('Invalid border radius')
    return ' '.join(_length(part, allow_negative=False) for part in parts)


def _box_shadow(value: str) -> str:
    v = _clean_value(value, 'box-shadow')
    if v.lower() == 'none':
        return 'none'
    pattern = (
        r'(?:-?(?:0|\d{1,5}(?:\.\d{1,3})?(?:px|rem))\s+){2,4}'
        r'(?:#[0-9a-fA-F]{3,8}|rgba?\([0-9.,%/]+\)|hsla?\([0-9.,%/]+\)|[a-zA-Z]+)?'
    )
    if not re.fullmatch(pattern, v):
        _fail('Invalid box shadow')
    return v


def _grid_columns(value: str) -> str:
    v = _clean_value(value, 'grid-template-columns')
    low = v.lower()
    if low == 'none':
        return 'none'
    fixed = re.fullmatch(r'repeat\(\s*(\d{1,2})\s*,\s*minmax\(\s*0\s*,\s*1fr\s*\)\s*\)', low)
    if fixed:
        count = int(fixed.group(1))
        if 1 <= count <= 12:
            return f'repeat({count}, minmax(0, 1fr))'
    auto = re.fullmatch(r'repeat\(\s*auto-fit\s*,\s*minmax\(\s*(\d{2,3})px\s*,\s*1fr\s*\)\s*\)', low)
    if auto:
        number = int(auto.group(1))
        if 100 <= number <= 600:
            return f'repeat(auto-fit, minmax({number}px, 1fr))'
    _fail('Invalid grid columns')


def _gap(value: str) -> str:
    v = _clean_value(value, 'gap')
    parts = v.split()
    if len(parts) not in (1, 2):
        _fail('Invalid gap')
    return ' '.join(_length(part) for part in parts)


_STYLE_VALIDATORS = {
    'color': _color,
    'background-color': _color,
    'border-color': _color,
    'border-top-color': _color,
    'border-right-color': _color,
    'border-bottom-color': _color,
    'border-left-color': _color,
    'font-size': lambda value: _length(value),
    'font-family': _font_family,
    'font-weight': _enum('normal', '400', '500', '600', '700', '800', '900', 'bold'),
    'font-style': _enum('normal', 'italic', 'oblique'),
    'line-height': _line_height,
    'letter-spacing': lambda value: _length(value, allow_negative=True),
    'text-align': _enum('left', 'right', 'center', 'justify', 'start', 'end'),
    'text-transform': _enum('none', 'uppercase', 'lowercase', 'capitalize'),
    'opacity': _opacity,
    'border-width': lambda value: _length(value),
    'border-style': _enum('none', 'solid', 'dashed', 'dotted', 'double'),
    'border-radius': _border_radius,
    'box-shadow': _box_shadow,
    'padding-top': lambda value: _length(value),
    'padding-right': lambda value: _length(value),
    'padding-bottom': lambda value: _length(value),
    'padding-left': lambda value: _length(value),
    'margin-top': lambda value: _length(value, allow_auto=True, allow_negative=True),
    'margin-right': lambda value: _length(value, allow_auto=True, allow_negative=True),
    'margin-bottom': lambda value: _length(value, allow_auto=True, allow_negative=True),
    'margin-left': lambda value: _length(value, allow_auto=True, allow_negative=True),
    'width': lambda value: _length(value, allow_auto=True),
    'height': lambda value: _length(value, allow_auto=True),
    'min-width': lambda value: _length(value, allow_auto=True),
    'min-height': lambda value: _length(value, allow_auto=True),
    'max-width': lambda value: _length(value, allow_auto=True, allow_none=True),
    'max-height': lambda value: _length(value, allow_auto=True, allow_none=True),
    'display': _enum('block', 'inline-block', 'flex', 'inline-flex', 'grid', 'inline-grid'),
    'flex-direction': _enum('row', 'row-reverse', 'column', 'column-reverse'),
    'flex-wrap': _enum('nowrap', 'wrap', 'wrap-reverse'),
    'justify-content': _enum('flex-start', 'flex-end', 'center', 'space-between',
                             'space-around', 'space-evenly', 'start', 'end'),
    'align-items': _enum('stretch', 'flex-start', 'flex-end', 'center',
                         'baseline', 'start', 'end'),
    'align-content': _enum('stretch', 'flex-start', 'flex-end', 'center',
                           'space-between', 'space-around', 'start', 'end'),
    'gap': _gap,
    'row-gap': lambda value: _length(value),
    'column-gap': lambda value: _length(value),
    'order': lambda value: _int_range(value, -100, 100, 'order'),
    'flex-grow': lambda value: _int_range(value, 0, 10, 'flex-grow'),
    'flex-shrink': lambda value: _int_range(value, 0, 10, 'flex-shrink'),
    'grid-template-columns': _grid_columns,
    'object-fit': _enum('cover', 'contain', 'fill', 'none', 'scale-down'),
}


def validate_styles(raw) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        _fail('styles must be an object')
    unknown_modes = set(raw) - set(_MODE_KEYS)
    if unknown_modes:
        _fail('Unknown style mode')
    result = {}
    for mode in _MODE_KEYS:
        values = raw.get(mode)
        if values is None:
            continue
        if not isinstance(values, dict):
            _fail(f'{mode} styles must be an object')
        if len(values) > MAX_VISUAL_STYLE_PROPS:
            _fail('Too many style properties')
        cleaned = {}
        for prop, value in values.items():
            if prop not in _STYLE_VALIDATORS:
                _fail(f'Unsupported CSS property: {prop}')
            if value is None or value == '':
                continue
            cleaned[prop] = _STYLE_VALIDATORS[prop](value)
        if cleaned:
            result[mode] = cleaned
    return result


def _validate_content(raw, *, custom_type: str | None = None) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        _fail('content must be an object')
    if custom_type is None:
        allowed = {'text', 'markdown', 'href', 'src', 'alt', 'title', 'fields'}
    elif custom_type in ('heading', 'text'):
        allowed = {'text', 'markdown'}
    elif custom_type == 'eyebrow':
        allowed = {'text'}
    elif custom_type == 'button':
        allowed = {'text', 'href'}
    elif custom_type == 'image':
        allowed = {'src', 'alt'}
    elif custom_type == 'project-grid':
        allowed = {'category', 'limit', 'featured'}
    else:
        allowed = set()
    if set(raw) - allowed:
        _fail('Unsupported content field')
    result = {}
    for key, value in raw.items():
        if key == 'text':
            limit = (MAX_VISUAL_HEADING if custom_type == 'heading'
                     else MAX_VISUAL_BUTTON_TEXT if custom_type == 'button'
                     else MAX_VISUAL_TEXT)
            result[key] = _text(value, 'text', limit)
        elif key == 'markdown':
            result[key] = _bool(value, 'markdown')
        elif key == 'href':
            result[key] = _safe_url(value, 'href')
        elif key == 'src':
            result[key] = _safe_url(value, 'src', image=True)
        elif key in ('alt', 'title'):
            result[key] = _text(value, key, MAX_VISUAL_ALT)
        elif key == 'category':
            category = _text(value, 'category', 40)
            if category and not CATEGORY_RE.fullmatch(category):
                _fail('Invalid category')
            result[key] = category
        elif key == 'limit':
            result[key] = _int_range(value, 1, 24, 'limit')
        elif key == 'featured':
            result[key] = _bool(value, 'featured')
        elif key == 'fields':
            if not isinstance(value, dict):
                _fail('fields must be an object')
            if len(value) > 12:
                _fail('Too many text fields')
            cleaned_fields = {}
            for field_key, field_value in value.items():
                if (not isinstance(field_key, str)
                        or not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}', field_key)):
                    _fail('Invalid text field name')
                cleaned_fields[field_key] = _text(
                    field_value, f'field {field_key}', MAX_VISUAL_TEXT)
            result[key] = cleaned_fields
    return result


def _validate_parent(value) -> str:
    if value in (None, '', 'root'):
        return 'root'
    if not isinstance(value, str) or not (
            ANCHOR_ID_RE.fullmatch(value) or CUSTOM_ID_RE.fullmatch(value)):
        _fail('Invalid parent element')
    return value


def _validate_override(raw) -> dict:
    if not isinstance(raw, dict):
        _fail('override must be an object')
    allowed = {'content', 'styles', 'hidden', 'deleted', 'parent', 'order'}
    if set(raw) - allowed:
        _fail('Unsupported override field')
    result = {}
    if 'content' in raw:
        content = _validate_content(raw['content'])
        if content:
            result['content'] = content
    if 'styles' in raw:
        styles = validate_styles(raw['styles'])
        if styles:
            result['styles'] = styles
    if 'hidden' in raw:
        result['hidden'] = _bool(raw['hidden'], 'hidden')
    if 'deleted' in raw:
        result['deleted'] = _bool(raw['deleted'], 'deleted')
        if result['deleted']:
            result['hidden'] = True
    if 'parent' in raw:
        result['parent'] = _validate_parent(raw['parent'])
    if 'order' in raw:
        result['order'] = _order(raw['order'], 'order')
    return result


def _validate_custom(raw) -> dict:
    if not isinstance(raw, dict):
        _fail('custom element must be an object')
    allowed = {'id', 'type', 'parent', 'order', 'content', 'styles', 'hidden', 'source'}
    if set(raw) - allowed:
        _fail('Unsupported custom element field')
    element_id = raw.get('id')
    if not isinstance(element_id, str) or not CUSTOM_ID_RE.fullmatch(element_id):
        _fail('Invalid custom element id')
    element_type = raw.get('type')
    if not isinstance(element_type, str) or element_type not in CUSTOM_TYPES:
        _fail('Unsupported element type')
    parent = _validate_parent(raw.get('parent', 'root'))
    if parent == element_id:
        _fail('An element cannot contain itself')
    order = _order(raw.get('order', 0), 'order')
    content = _validate_content(raw.get('content'), custom_type=element_type)
    styles = validate_styles(raw.get('styles'))
    hidden = _bool(raw.get('hidden', False), 'hidden')
    source = None
    if element_type == 'clone':
        source = raw.get('source')
        if (not isinstance(source, str) or not ANCHOR_ID_RE.fullmatch(source)
                or CUSTOM_ID_RE.fullmatch(source)):
            _fail('Invalid clone source')
    elif 'source' in raw:
        _fail('source is only supported for clone elements')
    result = {
        'id': element_id,
        'type': element_type,
        'parent': parent,
        'order': order,
        'content': content,
        'styles': styles,
        'hidden': hidden,
    }
    if source:
        result['source'] = source
    return result


def validate_document(page: str, lang: str, raw) -> dict:
    if page not in VISUAL_PAGES:
        _fail('Unknown page')
    if lang not in VISUAL_LANGS:
        _fail('Unknown language')
    if not isinstance(raw, dict):
        _fail('document must be an object')
    allowed = {'schema', 'page', 'lang', 'overrides', 'custom', 'meta'}
    if set(raw) - allowed:
        _fail('Unsupported document field')
    if raw.get('schema') != VISUAL_SCHEMA_VERSION or isinstance(raw.get('schema'), bool):
        _fail('Unsupported visual schema version')
    if raw.get('page') != page or raw.get('lang') != lang:
        _fail('Document page/language mismatch')

    overrides_raw = raw.get('overrides', {})
    if not isinstance(overrides_raw, dict):
        _fail('overrides must be an object')
    if len(overrides_raw) > MAX_VISUAL_NODES:
        _fail('Too many overrides')
    overrides = {}
    for element_id, override in overrides_raw.items():
        if not isinstance(element_id, str) or not ANCHOR_ID_RE.fullmatch(element_id):
            _fail('Invalid element id')
        cleaned = _validate_override(override)
        if cleaned:
            overrides[element_id] = cleaned

    custom_raw = raw.get('custom', [])
    if not isinstance(custom_raw, list):
        _fail('custom must be an array')
    if len(custom_raw) > MAX_VISUAL_CUSTOM:
        _fail('Too many custom elements')
    custom = []
    seen = set()
    for item in custom_raw:
        cleaned = _validate_custom(item)
        if cleaned['id'] in seen:
            _fail('Duplicate custom element id')
        if cleaned['id'] in overrides:
            _fail('Custom element id conflicts with an override')
        seen.add(cleaned['id'])
        custom.append(cleaned)

    if len(overrides) + len(custom) > MAX_VISUAL_NODES:
        _fail('Too many visual nodes')

    parents = {}
    for element_id, override in overrides.items():
        if 'parent' in override:
            parents[element_id] = override['parent']
    for item in custom:
        parents[item['id']] = item['parent']

    for element_id in parents:
        seen_chain = set()
        current = element_id
        depth = 0
        while current in parents:
            if current in seen_chain:
                _fail('Cyclic element nesting')
            seen_chain.add(current)
            depth += 1
            if depth > MAX_VISUAL_DEPTH:
                _fail('Element nesting is too deep')
            current = parents[current]

    document = {
        'schema': VISUAL_SCHEMA_VERSION,
        'page': page,
        'lang': lang,
        'overrides': overrides,
        'custom': custom,
    }
    payload = canonical_json(document)
    if len(payload.encode('utf-8')) > MAX_VISUAL_JSON_BYTES:
        _fail('Visual document is too large')
    return document


def _css_selector(element_id: str) -> str:
    if not (ANCHOR_ID_RE.fullmatch(element_id) or CUSTOM_ID_RE.fullmatch(element_id)):
        return ''
    return f'html body [data-visual-id="{element_id}"]'


def _declarations(styles: dict, mode: str) -> str:
    values = styles.get(mode) if isinstance(styles, dict) else None
    if not isinstance(values, dict):
        return ''
    parts = []
    for prop, value in values.items():
        validator = _STYLE_VALIDATORS.get(prop)
        if not validator:
            continue
        try:
            safe = validator(value)
        except (VisualValidationError, TypeError, ValueError):
            continue
        parts.append(f'{prop}:{safe}!important')
    return ';'.join(parts)


def document_css(document: dict | None) -> str:
    """Build a public stylesheet from an already validated visual document."""
    if not isinstance(document, dict):
        return ''
    blocks = []
    entries = []
    overrides = document.get('overrides') if isinstance(document.get('overrides'), dict) else {}
    for element_id, override in overrides.items():
        if isinstance(override, dict):
            entries.append((element_id, override.get('styles') or {},
                            bool(override.get('hidden') or override.get('deleted'))))
    custom = document.get('custom') if isinstance(document.get('custom'), list) else []
    for item in custom:
        if isinstance(item, dict):
            entries.append((item.get('id'), item.get('styles') or {}, bool(item.get('hidden'))))

    for element_id, styles, hidden in entries:
        selector = _css_selector(str(element_id or ''))
        if not selector:
            continue
        desktop = _declarations(styles, 'desktop')
        tablet = _declarations(styles, 'tablet')
        mobile = _declarations(styles, 'mobile')
        if desktop:
            blocks.append(f'{selector}{{{desktop}}}')
        if tablet:
            blocks.append(f'@media (max-width: 900px){{{selector}{{{tablet}}}}}')
        if mobile:
            blocks.append(f'@media (max-width: 640px){{{selector}{{{mobile}}}}}')
        if hidden:
            blocks.append(f'{selector}{{display:none!important}}')
    return '\n'.join(blocks)
