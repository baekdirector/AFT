"""앱 아이콘 PNG 를 SVG 원본에서 만든다. 그림을 바꿀 때는 img/icons/ 의 SVG 를 고치고 다시 돌린다.

원본                      만드는 것
app-icon.svg           -> icon-192, icon-512 (모서리 둥글게), apple-touch-icon (iOS 가 스스로 깎으므로 네모 그대로)
app-icon-maskable.svg  -> icon-maskable-512 (안드로이드가 원형 등으로 깎아도 그림이 남도록 안쪽에 모아 그린 것)
favicon.svg            -> favicon-16/32/64 (작게 봐도 보이게 배와 체크만 크게 그린 것)

실행: CHROMIUM=/크롬/경로 python src/scripts/gen_pwa_icons.py   (Pillow 필요)
바꾼 뒤에는 base_design.html 과 manifest.json 의 ?v= 숫자, 서비스워커 CACHE_VERSION 을 올린다.
"""
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ICONS = Path(__file__).resolve().parents[2] / 'img' / 'icons'
BIG = 1024


def render(name: str) -> Image.Image:
    with tempfile.TemporaryDirectory() as tmp:
        page, shot = Path(tmp) / 'i.html', Path(tmp) / 'i.png'
        page.write_text(f'<body style="margin:0"><img src="{(ICONS / name).as_uri()}" width="{BIG}" height="{BIG}">')
        subprocess.run([os.environ.get('CHROMIUM', 'chromium'), '--headless', '--no-sandbox', '--hide-scrollbars',
                        '--allow-file-access-from-files', '--default-background-color=00000000',
                        f'--window-size={BIG},{BIG}', f'--screenshot={shot}', page.as_uri()],
                       check=True, capture_output=True, timeout=60)
        return Image.open(shot).convert('RGBA')


def save(img: Image.Image, name: str, size: int) -> None:
    img.resize((size, size), Image.LANCZOS).save(ICONS / name, optimize=True)


def main() -> None:
    app = render('app-icon.svg')
    save(app.convert('RGB'), 'apple-touch-icon.png', 180)
    mask = Image.new('L', app.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, BIG - 1, BIG - 1), radius=int(BIG * .225), fill=255)
    app.putalpha(mask)
    save(app, 'icon-192.png', 192)
    save(app, 'icon-512.png', 512)
    save(render('app-icon-maskable.svg').convert('RGB'), 'icon-maskable-512.png', 512)
    tab = render('favicon.svg')
    for size in (16, 32, 64):
        save(tab, f'favicon-{size}.png', size)


if __name__ == '__main__':
    main()
