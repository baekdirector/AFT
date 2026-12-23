"""
옛 화면 정리(2026-12)와 화면 점검 P1 수정이 되돌아가지 않게 붙잡는 테스트.

화면 동작(스크롤, 포커스, 되돌리기)은 브라우저가 있어야 확인되므로 여기서는
서버가 내려주는 결과와, 어기면 바로 고장으로 이어지는 약속만 본다.
"""
import re
from pathlib import Path

import pytest

from models import Boat, db

SRC = Path(__file__).resolve().parent.parent / 'src'
TEMPLATES = SRC / 'templates'
AJAX = {'X-Requested-With': 'XMLHttpRequest'}


def _csrf(client):
    html = client.get('/').get_data(as_text=True)
    return re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', html).group(1)


# ---- 없앤 화면 ----

@pytest.mark.parametrize('path', ['/register', '/edit/1', '/edit/99999', '/map'])
def test_old_screens_send_visitors_to_the_boat_list(client, path):
    rv = client.get(path)
    assert rv.status_code == 302
    assert rv.headers['Location'].endswith('/')
    assert client.get(path, follow_redirects=True).status_code == 200


@pytest.mark.parametrize('path', ['/sea-temp-test', '/sea-temp-test/118', '/api/sea_temp'])
def test_dev_only_page_is_gone(client, path):
    assert client.get(path).status_code == 404


def test_no_template_uses_the_old_layout():
    assert not (TEMPLATES / 'base.html').exists()
    for path in TEMPLATES.glob('*.html'):
        assert not re.search(r"extends\s+['\"]base\.html", path.read_text(encoding='utf-8')), path.name


def test_offline_page_uses_the_current_layout_and_retries_on_reconnect(client):
    html = client.get('/offline').get_data(as_text=True)
    assert '<html lang="ko">' in html
    assert '오프라인 상태입니다' in html
    assert "addEventListener('online'" in html


def test_error_page_uses_the_current_layout(app):
    from flask import render_template
    with app.test_request_context('/'):
        html = render_template('error500.html')
    assert '<html lang="ko">' in html
    assert '일시적인 오류가 발생했습니다' in html


def test_every_precached_url_exists(client):
    """하나라도 200 이 아니면 cache.addAll 이 통째로 실패해 서비스워커(오프라인 화면,
    푸시 알림)가 새로 설치되지 않는다."""
    js = (SRC / 'service-worker.js').read_text(encoding='utf-8')
    urls = re.findall(r"'([^']+)'", re.search(r'PRECACHE_URLS = \[(.*?)\]', js, re.S).group(1))
    assert '/offline' in urls
    for url in urls:
        assert client.get(url).status_code == 200, url


# ---- 등록/수정: 무엇이 틀렸는지 알려준다 ----

def test_register_reports_each_invalid_field(client, app):
    with app.app_context():
        before = Boat.query.count()          # 앱이 처음 뜰 때 기본 배 목록이 들어간다
    rv = client.post('/register', headers=AJAX, data={
        'csrf_token': _csrf(client), 'name': '', 'url': '주소아님', 'city': '인천', 'port': '남항'})
    assert rv.status_code == 400
    body = rv.get_json()
    assert body['success'] is False
    assert set(body['errors']) == {'name', 'url'}
    assert body['errors']['name'] in body['message'] and body['errors']['url'] in body['message']
    with app.app_context():
        assert Boat.query.count() == before


def test_register_reports_an_expired_form(client):
    rv = client.post('/register', headers=AJAX, data={
        'name': '가호', 'url': 'https://example.com/a', 'city': '인천', 'port': '남항'})
    assert rv.status_code == 400
    assert '새로고침' in rv.get_json()['message']


def test_edit_reports_bad_coordinates_and_changes_nothing(client, app):
    with app.app_context():
        boat = Boat(name='가호', url='https://example.com/a', city='인천', port='남항')
        db.session.add(boat)
        db.session.commit()
        boat_id = boat.id
    rv = client.post(f'/edit/{boat_id}', headers=AJAX, data={
        'csrf_token': _csrf(client), 'name': '나호', 'url': 'https://example.com/a',
        'city': '인천', 'port': '남항', 'lat': '북위'})
    assert rv.status_code == 400
    assert '위도' in rv.get_json()['message']
    with app.app_context():
        assert db.session.get(Boat, boat_id).name == '가호'


def test_failure_without_ajax_returns_to_the_list_and_says_why(client):
    rv = client.post('/register', data={
        'csrf_token': _csrf(client), 'name': '', 'url': 'https://example.com/a', 'city': '인천', 'port': '남항'},
        follow_redirects=True)
    html = rv.get_data(as_text=True)
    assert rv.request.path == '/'
    # 분류 이름(danger)은 글자로 노출하지 않고 문구만 보여준다
    assert '<li class="flash-danger">배 이름을 입력해주세요.</li>' in html


# ---- 화면 규칙 ----

def test_boat_list_selects_are_all_replaced_by_the_custom_dropdown():
    """브라우저 기본 드롭다운을 화면에 내보내지 않는다(claude.md 화면 기본 규칙)."""
    html = (TEMPLATES / 'index.html').read_text(encoding='utf-8')
    ids = set(re.findall(r'<select id="([^"]+)"', html))
    assert ids == {'regionFilter', 'portFilter', 'register-city', 'register-port'}
    assert 'id="regionFilter" class="visually-hidden"' in html     # 값 보관용, 화면엔 칩이 나온다
    assert "enhanceSelect(document.getElementById('portFilter'))" in html
    assert 'enhanceSelect(citySelect)' in html and 'enhanceSelect(portSelect)' in html


def test_status_url_restores_date_region_and_boats(client, app):
    with app.app_context():
        db.session.add(Boat(name='가호', url='https://example.com/a', city='인천', port='남항'))
        db.session.add(Boat(name='나호', url='https://example.com/b', city='인천', port='남항'))
        db.session.commit()
    html = client.get('/status?year=2030&month=5&day=4&regions=인천&boats=가호').get_data(as_text=True)
    assert 'value="2030-05-04"' in html
    assert re.search(r'value="인천" class="region-chip-input"\s+checked', html)
    assert re.search(r'initialSelectedBoats = \["\\uac00\\ud638"\]', html)


def test_opening_a_status_url_does_not_scrape_again():
    """조건이 주소에 남으므로, 열 때마다 실시간 조회를 돌리면 새로고침이 곧 전 척 수집이 된다."""
    html = (TEMPLATES / 'status.html').read_text(encoding='utf-8')
    calls = re.findall(r'^\s*loadStatusResults\(.*\);', html, re.M)
    assert len(calls) == 2               # 조회 버튼, "못 받은 배만 다시 조회" 뿐
    assert 'restoreSearchFromUrl();' in html
