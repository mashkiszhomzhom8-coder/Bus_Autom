"""Local, database-relative product photos. Only decoded images are saved."""
import base64
import hashlib
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps

UNCHANGED = object()


def photo_root(db_path):
    return Path(db_path).expanduser().resolve().parent / 'assets' / 'products'


def normalize_photo(raw):
    if not raw or len(raw) > 25_000_000:
        raise ValueError('Фото должно быть не больше 25 МБ')
    try:
        with Image.open(BytesIO(raw)) as original:
            if original.width * original.height > 40_000_000:
                raise ValueError('Слишком большое разрешение фото')
            image = ImageOps.exif_transpose(original).convert('RGBA')
            image.thumbnail((600, 600))
            background = Image.new('RGB', image.size, 'white')
            background.paste(image, mask=image.getchannel('A'))
            result = BytesIO()
            background.save(result, format='JPEG', quality=82, optimize=True)
            return result.getvalue()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError('Не удалось прочитать изображение. Выберите JPG, PNG или WebP.') from exc


def store_photo(db_path, raw):
    data = normalize_photo(raw)
    root = photo_root(db_path)
    root.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(data).hexdigest()[:32] + '.jpg'
    target = root / name
    if not target.exists():
        with NamedTemporaryFile(dir=root,delete=False) as temp:
            temp.write(data)
            temporary = Path(temp.name)
        try:
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return name


def ensure_photo_column(conn):
    if 'photo_path' not in {r['name'] for r in conn.execute('PRAGMA table_info(products)')}:
        conn.execute('ALTER TABLE products ADD COLUMN photo_path TEXT')


def change_photo(conn, db_path, product_id, raw):
    if raw is UNCHANGED:
        return
    ensure_photo_column(conn)
    path = store_photo(db_path, raw) if raw is not None else None
    conn.execute('UPDATE products SET photo_path=? WHERE id=?', (path, product_id))


def resolve_photo(db_path, path):
    if not path:
        return None
    root = photo_root(db_path).resolve()
    for candidate in ((root / path).resolve(),(root.parent.parent / path).resolve()):
        if candidate.is_relative_to(root) and candidate.is_file():
            mime = {'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp','.gif':'image/gif'}.get(candidate.suffix.lower())
            try:
                if mime and candidate.stat().st_size <= 5_000_000:
                    return candidate, mime
            except OSError:
                pass
    return None


def photo_url(db_path,path):
    resolved=resolve_photo(db_path,path)
    if resolved:
        return '/product-photos/'+quote(resolved[0].relative_to(photo_root(db_path).resolve()).as_posix(),safe='/')
    return None


def photo_data(db_path, path):
    resolved=resolve_photo(db_path,path)
    if not resolved:
        return None
    candidate,mime=resolved
    try:
        return f'data:{mime};base64,' + base64.b64encode(candidate.read_bytes()).decode()
    except OSError:
        return None
