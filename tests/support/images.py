"""Real, tiny images for upload tests: uploads are decoded and drawn again (files.store.sanitise), so a file that
only starts like a PNG is refused."""
import io


def png_bytes(size=(8, 8), color=(30, 120, 200)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


def jpeg_with_gps(size=(16, 12)) -> bytes:
    """A JPEG whose EXIF holds a camera model and a GPS position (27.7172 N, 85.3240 E), as a phone photo would."""
    from PIL import Image
    img = Image.new('RGB', size, (200, 60, 30))
    exif = Image.Exif()
    exif[0x0110] = 'PhoneCam X1'                       # Model
    exif[0x8825] = {1: 'N', 2: (27.0, 43.0, 1.92), 3: 'E', 4: (85.0, 19.0, 26.4)}   # GPS IFD
    buf = io.BytesIO()
    img.save(buf, format='JPEG', exif=exif.tobytes())
    return buf.getvalue()
