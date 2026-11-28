"""Validate CLI inline images with the native turn caps, then save local readable files."""
import base64
import binascii

from ..agent_core.attachments import MAX_INLINE_MEDIA, MAX_INLINE_IMAGE_CHARS, INLINE_IMAGE_CHARS_TOTAL
from .jobs import session_directory


def validate_images(images):
    if images is None:
        return []
    if not isinstance(images, list) or len(images) > MAX_INLINE_MEDIA:
        raise ValueError('Images must be a list of at most two inline images.')
    if any(not isinstance(row, str) or len(row) > MAX_INLINE_IMAGE_CHARS for row in images):
        raise ValueError('Unsupported or oversized image.')
    if sum(map(len, images)) > INLINE_IMAGE_CHARS_TOTAL:
        raise ValueError('Inline images exceed the total turn size cap.')
    checked = []
    extensions = {'png': 'png', 'jpeg': 'jpg', 'webp': 'webp', 'gif': 'gif'}
    for row in images:
        header, separator, payload = row.partition(',')
        mime = header.removeprefix('data:image/').removesuffix(';base64')
        if not separator or mime not in extensions or header != f'data:image/{mime};base64':
            raise ValueError('Unsupported image type (png, jpeg, webp, gif only).')
        try:
            data = base64.b64decode(payload, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError('Invalid base64 image.') from None
        if not data:
            raise ValueError('Empty image.')
        checked.append((extensions[mime], data))
    return checked


def save_images(store, sid, turn, images):
    if not images:
        return ''
    directory = session_directory(store, 'attachments', sid)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, (extension, data) in enumerate(images, 1):
        path = directory / f'{turn}-{index}.{extension}'
        path.write_bytes(data)
        paths.append(str(path))
    return '\n\nAttached images (open each with your image/file reading tool):\n' + '\n'.join('- ' + path for path in paths)
