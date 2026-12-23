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


def _run_kit(expr):
    kit = (TEMPLATES / '_ui_kit.html').read_text(encoding='utf-8')
    script = re.search(r'<script>(.*)</script>', kit, re.S).group(1)
    run = 'globalThis.document = { addEventListener() {} };' + script + f'\nconsole.log(JSON.stringify({expr}));'
    done = subprocess.run(['node', '-e', run], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(not shutil.which('node'), reason='node 가 없는 환경')
def test_species_are_read_from_free_text():
    """어종 칸은 사이트마다 제멋대로다. 줄임말은 알아듣고, 비슷한 이름은 헷갈리지 않아야 한다."""
    cases = {
        '쭈꾸미갑오징어': ['주꾸미', '갑오징어'], '먼바다 쭈갑': ['주꾸미', '갑오징어'], '갑오징어전문출조': ['갑오징어'],
        '열기,볼락,붉바리,쏨뱅이': ['열기', '볼락', '붉바리', '쏨뱅이'], '조피볼락': ['우럭'], '불볼락': ['열기'],
        '감성돔': ['감성돔'], '무늬오징어 에깅': ['무늬오징어'], '먼~먼바다외수질': [], '': [],
    }
    found = _run_kit(f'{json.dumps(list(cases))}.map(t => UI.speciesOf(t).map(s => s.label))')
    assert dict(zip(cases, found)) == cases


@pytest.mark.skipif(not shutil.which('node'), reason='node 가 없는 환경')
def test_fish_text_from_sites_is_escaped():
    assert '<img' not in _run_kit("UI.fishTags('<img src=x>')")


def test_watch_list_carries_what_the_alert_rows_show(app):
    from models import Snapshot, Subscriber, Watch
    from services.watch_service import serialize_watches
    with app.app_context():
        _add(('알림배', '여수', '국동항'))
        boat, day = Boat.query.filter_by(name='알림배').one(), date(2099, 1, 3)
        sub = Subscriber(endpoint='https://push.example/rows', p256dh='a', auth='b')
        db.session.add(sub)
        db.session.flush()
        watch = Watch(subscriber_id=sub.id, boat_id=boat.id, ship_name='알림배', target_date=day)
        db.session.add(watch)
        db.session.commit()
        assert [serialize_watches([watch])[0][k] for k in ('fish', 'region', 'port')] == [None, '여수', '국동항']
        db.session.add(Snapshot(boat_id=boat.id, ship_name='알림배', target_date=day, status='open', available=2, fish='문어'))
        db.session.commit()
        assert serialize_watches([watch])[0]['fish'] == '문어'


def test_every_app_icon_is_served_at_its_declared_size(client):
    """아이콘 주소가 하나라도 깨지면 휴대폰이 옛 아이콘이나 빈 그림을 쓴다."""
    manifest = json.loads(client.get('/manifest.json').get_data(as_text=True))
    icons = [(i['src'], i['sizes']) for i in manifest['icons']]
    head = client.get('/').get_data(as_text=True)
    icons += [(href, size) for size, href in re.findall(r'sizes="(\d+x\d+)" href="(/img/icons/[^"]+)"', head)]
    assert len(icons) == 6
    for src, size in icons:
        body = client.get(src)
        assert body.status_code == 200, src
        width, height = (int.from_bytes(body.data[i:i + 4], 'big') for i in (16, 20))   # PNG 머리글
        assert f'{width}x{height}' == size, src
    assert client.get(re.search(r'href="(/img/icons/favicon\.svg[^"]*)"', head).group(1)).status_code == 200
