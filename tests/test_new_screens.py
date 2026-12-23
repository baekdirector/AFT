"""새로 만든 배 목록(/)·예약현황(/status) 화면의 약속"""
import json
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from models import Boat, db
from services.status_service import StatusPageService
from services.tide.mulddae import get_mulddae

ROOT = Path(__file__).parent.parent
TEMPLATES = ROOT / 'src' / 'templates'


def _add(*boats):
    for name, city, port in boats:
        db.session.add(Boat(name=name, url=f'https://example.com/{name}', city=city, port=port))
    db.session.commit()


@pytest.mark.skipif(not shutil.which('node'), reason='node 가 없는 환경')
def test_screen_mulddae_matches_the_server():
    """달력은 물때를 브라우저에서 센다. 서버 값과 하루라도 어긋나면 화면마다 물때가 달라진다."""
    kit = (TEMPLATES / '_ui_kit.html').read_text(encoding='utf-8')
    script = re.search(r'<script>(.*)</script>', kit, re.S).group(1)
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(800)]
    run = "globalThis.document = { addEventListener() {} };" + script + f"""
const out = {{}};
for (const d of {json.dumps(days)}) out[d] = [UI.mulddae(d, '인천'), UI.mulddae(d, '여수')];
console.log(JSON.stringify(out));"""
    done = subprocess.run(['node', '-e', run], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    screen = json.loads(done.stdout)
    server = {d: [get_mulddae(date.fromisoformat(d), city) for city in ('인천', '여수')] for d in days}
    assert screen == server


def test_regions_follow_the_coast_from_north_to_south():
    names = ['고흥', '새지역', '여수', '격포', '인천', '태안']
    assert StatusPageService.region_order(names) == ['인천', '태안', '격포', '여수', '고흥', '새지역']


def test_boat_list_page_never_shows_or_fetches_seats(client, app):
    """첫 화면은 등록된 배 목록이다. 자리는 예약현황에서 날짜와 지역을 고른 뒤에만 묻는다."""
    with app.app_context():
        _add(('가호', '인천', '남항'))
    html = client.get('/').get_data(as_text=True)
    assert '가호' in html
    assert '/api/status' not in html


def test_live_lookup_asks_sites_in_the_order_the_screen_lists_boats(client, app, monkeypatch):
    """화면 순서(지역 순, 지역 안에서는 이름순)대로 물어야 결과가 위에서부터 차례로 채워진다."""
    asked = []

    def fake(url, *args, known_ship_name=None, **kwargs):
        asked.append(known_ship_name)
        return {'entries': []}
    monkeypatch.setattr('routes.views.check_single_boat', fake)
    app.config['STATUS_MAX_WORKERS'] = 1
    with app.app_context():
        Boat.query.delete()
        _add(('하호', '여수', '국동항'), ('나호', '인천', '남항'), ('가호', '인천', '남항'), ('다호', '태안', '안흥항'))
    html = client.get('/status').get_data(as_text=True)
    names = json.loads(re.search(r'const REGIONS = (\[.*?\])', html).group(1))
    by_region = json.loads(re.search(r'const regionBoatsData = (\{.*?\});', html).group(1))
    listed = [b['name'] for region in names for b in by_region.get(region, [])]
    assert listed == ['가호', '나호', '다호', '하호']

    client.post('/api/status', data={'year': 2030, 'month': 5, 'day': 4, 'regions': '전체'}).get_data()
    assert asked == listed


@pytest.mark.parametrize('name', ['index.html', 'status.html', 'weather.html', 'watches.html'])
def test_public_screens_share_one_header_and_one_palette(name):
    html = (TEMPLATES / name).read_text(encoding='utf-8')
    assert "{% include '_site_header.html' %}" in html
    assert ':root' not in html                 # 색은 base_design.html 한 곳에만 있다


def test_every_known_region_has_a_place_on_the_map(app):
    """기본 지역이 지도에서 빠지면 그 지역은 눌러 고를 수 없다."""
    kit = (TEMPLATES / '_ui_kit.html').read_text(encoding='utf-8')
    for region in StatusPageService.region_order(['인천', '안산', '화성', '평택', '당진', '서산', '태안', '보령', '군산', '격포', '여수', '고흥']):
        assert region in kit
