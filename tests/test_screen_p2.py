"""화면 점검 P2 수정(2026-12)이 되돌아가지 않게 붙잡는 테스트."""
import io
import re
from datetime import date

import pytest

import routes.views as views_module
from models import Boat, FishingShip, FishingTrip, db

PUBLIC = ['/', '/status', '/weather', '/watches']


@pytest.mark.parametrize('path', PUBLIC)
def test_every_public_screen_has_the_same_four_tabs_with_itself_active(client, path):
    html = client.get(path).get_data(as_text=True)
    for cls in ('bottom-tab', 'header-nav-btn'):
        links = re.findall(rf'<a href="([^"]+)" class="{cls}( active)?"( aria-current="page")?', html)
        assert [href for href, _, _ in links] == ['/', '/status', '/weather', '/watches']
        assert [href for href, active, current in links if active and current] == [path]


def test_unknown_page_offers_a_way_back_in_korean(client):
    rv = client.get('/no-such-page')
    html = rv.get_data(as_text=True)
    assert rv.status_code == 404
    assert '찾는 화면이 없어요' in html
    assert 'href="/status"' in html


@pytest.mark.parametrize('path', ['/api/no-such', '/admin/api/no-such'])
def test_unknown_api_answers_json(client, path):
    rv = client.get(path)
    assert rv.status_code == 404
    assert rv.get_json()['error']


def test_broken_excel_explains_what_to_do(client):
    before = Boat.query.count()
    rv = client.post('/upload_excel', content_type='multipart/form-data', data={
        'admin_key': views_module.BOAT_ADMIN_KEY,
        'excel_file': (io.BytesIO(b'not an excel file'), 'boats.xlsx'),
    })
    body = rv.get_json()
    assert rv.status_code == 400 and body['success'] is False
    assert '손상' in body['message'] and '엑셀 다운로드' in body['message']
    assert 'zip' not in body['message']
    assert Boat.query.count() == before


def test_boat_list_shows_when_this_version_was_deployed(client):
    """첫 화면에서 지금 보는 것이 최신 배포인지 바로 확인할 수 있어야 한다."""
    from build_info import build_time_kst
    assert f'배포 {build_time_kst()[:16]}' in client.get('/').get_data(as_text=True)


def test_this_year_also_lists_next_years_plans_but_not_in_the_total(app):
    from services.fishing_log.trip_service import list_trips
    ship = FishingShip(name='가상호')
    db.session.add(ship)
    db.session.flush()
    db.session.add_all([
        FishingTrip(ship_id=ship.id, trip_date=date(2026, 12, 30), status='planned', cost=100),
        FishingTrip(ship_id=ship.id, trip_date=date(2027, 1, 9), status='planned', cost=200),
        FishingTrip(ship_id=ship.id, trip_date=date(2027, 1, 2), status='cancelled', cost=300),
    ])
    db.session.commit()
    today = date(2026, 12, 23)

    this_year = list_trips(2026, today)
    assert [t['trip_date'] for t in this_year['trips']] == ['2026-12-30', '2027-01-09']
    assert this_year['summary']['planned'] == 1
    assert this_year['summary']['cost_total'] == 100

    # 지난 해를 볼 때는 섞이지 않는다
    assert list_trips(2025, today)['trips'] == []
