import io
import struct
import zlib

from app import site
from app.db import connect
from tests.test_feedback import admin_login
from tests.test_web import csrf


def png(seed: int = 0, size: int = 32) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = (b"\x00" + bytes([seed, 128, 64]) * size) * size
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def post(client, **form):
    form.setdefault("name", "まなびば")
    form["csrf_token"] = csrf(client, "/admin/site")
    return client.post("/admin/site", data=form, content_type="multipart/form-data")


def test_site_settings_needs_admin(client):
    assert client.get("/admin/site").status_code == 302


def test_name_and_icon_show_everywhere(client, app, settings):
    admin_login(client)
    r = post(client, name="  まなびば\n", tagline_ja="社内の学び", tagline_zh="内部学习",
             icon=(io.BytesIO(png()), "logo.png"))
    assert r.status_code == 302
    html = client.get("/").get_data(as_text=True)
    assert "まなびば" in html and "社内の学び" in html and "MANABI" not in html
    files = list((settings.data_dir / "branding").iterdir())
    assert len(files) == 1
    icon_url = f"/brand/{files[0].name}"
    assert f'src="{icon_url}"' in html and f'rel="icon" href="{icon_url}"' in html
    r = client.get(icon_url)
    assert r.status_code == 200 and r.mimetype == "image/png" and "immutable" in r.headers["Cache-Control"]
    client.set_cookie("lang", "zh-CN")
    assert "内部学习" in client.get("/").get_data(as_text=True)
    assert "まなびば 管理" in client.get("/admin/site").get_data(as_text=True)
    # a new icon replaces the old one; the old address stops working at once
    post(client, icon=(io.BytesIO(png(9)), "logo2.png"))
    assert client.get(icon_url).status_code == 404
    # the old file is removed later (another worker may be saving a file it just wrote)
    assert len(list((settings.data_dir / "branding").iterdir())) == 2
    with app.app_context():
        site.remove_unused_icons(connect(settings.database_path), grace=-1)
    assert len(list((settings.data_dir / "branding").iterdir())) == 1
    # back to the default icon
    post(client, icon_reset="1")
    assert "/brand/" not in client.get("/").get_data(as_text=True)


def test_icon_must_be_a_raster_image(client, app, settings):
    admin_login(client)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    post(client, icon=(io.BytesIO(svg), "logo.png"))
    assert "/brand/" not in client.get("/").get_data(as_text=True)
    post(client, icon=(io.BytesIO(png() + b"0" * (1024 * 1024)), "big.png"))
    # a signature alone, a cut-off file, or a tiny image is not an icon
    post(client, icon=(io.BytesIO(b"\x89PNG\r\n\x1a\n"), "sig.png"))
    post(client, icon=(io.BytesIO(png()[:-12]), "cut.png"))
    post(client, icon=(io.BytesIO(png(size=8)), "tiny.png"))
    assert not (settings.data_dir / "branding").exists() or not list((settings.data_dir / "branding").iterdir())
    # an empty name is refused and the old one stays
    post(client, name=" ")
    assert "MANABI" in client.get("/").get_data(as_text=True)
    assert client.get("/brand/icon-0000000000000000.png").status_code == 404


def test_wide_design_can_be_previewed_and_switched_back(client, app, settings, tmp_path):
    from tests.test_web import setup_video, sign_in
    setup_video(app, settings, tmp_path)
    sign_in(client)
    pages = ["/", "/series/demo", "/watch/demo-01", "/my", "/my?tab=done", "/search?q=a", "/search?q=a&kind=single", "/learner"]
    for path in pages:
        html = client.get(path).get_data(as_text=True)
        assert 'class="d-classic' in html and "wide.css" not in html, path
    # a preview in this browser only
    assert "wide.css" in client.get("/?design=wide").get_data(as_text=True)
    for path in pages:
        r = client.get(path)
        assert r.status_code == 200 and "d-wide" in r.get_data(as_text=True), path
    assert 'id="w-side"' in client.get("/watch/demo-01").get_data(as_text=True)
    assert "d-classic" in client.get("/?design=default").get_data(as_text=True)
    assert "d-classic" in client.get("/").get_data(as_text=True)
    # the site setting switches everybody, and back
    admin_login(client)
    post(client, design="wide")
    assert "d-wide" in client.get("/watch/demo-01").get_data(as_text=True)
    post(client, design="classic")
    assert "d-classic" in client.get("/watch/demo-01").get_data(as_text=True)
    post(client, design="bogus")
    assert "d-classic" in client.get("/").get_data(as_text=True)
