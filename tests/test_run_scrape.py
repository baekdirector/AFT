"""
스케줄러 파이프라인 테스트 (Phase D).

네트워크를 타지 않는다. check_single_boat 를 목으로 대체한다.
수집 -> 스냅샷 -> 전환 -> 발송이 한 줄로 이어지는지, 그리고 한 척이 터져도
나머지가 계속되는지를 본다.
"""
import sys
from datetime import timedelta
from pathlib import Path

import pytest

SCHEDULER_DIR = Path(__file__).resolve().parents[1] / 'src'
if str(SCHEDULER_DIR) not in sys.path:
    sys.path.insert(0, str(SCHEDULER_DIR))

from db import add_boat_instance, db
from models import Notification, Snapshot, Watch, WatchCheckLog
from scheduler import run_scrape
from services.notify import webpush
from services.watch_service import add_watch, upsert_subscriber
from timeutil import kst_today

# 항상 미래여야 한다(지난 날짜 정리에 걸리면 안 된다). 고정 날짜를 적어두면 그날이 지난 뒤
# 코드와 무관하게 실패하므로 오늘 기준으로 계산한다.
DATE = (kst_today() + timedelta(days=30)).isoformat()


def entry(ship, status, available=None):
    """check_single_boat() 이 실제로 내놓는 entry 모양.

    중요: 실제 파서는 entry 별로 source_url 을 넣지 않는다(source_url/used_url 은
    result 최상위에만 있다). 예전에 이 헬퍼가 'source_url' 을 끼워 넣고 있어서,
    entries_to_observations 가 그 값을 그대로 읽어가는 바람에 스케줄러가
    per-entry source_url 을 채워주지 않는 버그를 테스트가 못 잡았다.
    """
    return {'ship_name': ship, 'status': status, 'available': available,
            'display_status': f'{status} {available if available is not None else ""}'.strip(),
            'fish': '광어'}


@pytest.fixture
def scene(app, monkeypatch):
    """배 2척, 각각 감시 1건씩 걸어둔 상태."""
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    with app.app_context():
        boats = [
            add_boat_instance(name=f'배{i}호', url=f'https://b{i}.example/x',
                              city='인천', port='남항(인천항)', note='', is_shared=False)
            for i in range(2)
        ]
        sub = upsert_subscriber('https://push.example/aaa', 'k', 'a', '나')
        add_watch(sub, boats[0].id, '1호', DATE)
        add_watch(sub, boats[1].id, '2호', DATE)
        yield app, [b.id for b in boats]


def patch_fetch(monkeypatch, responses):
    """boat.url -> check_single_boat 반환값 매핑."""
    def fake(boat_url, year, month, day, debug_enabled=False, known_ship_name=None):
        return responses.get(boat_url, {'entries': []})

    monkeypatch.setattr('services.reservation_checker.check_single_boat', fake)
    return fake


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(webpush, 'send',
                        lambda info, payload, timeout=10: (calls.append(payload), (webpush.SENT, ''))[1])
    return calls


# --- 파이프라인 -------------------------------------------------------------

def test_first_run_stores_snapshots_without_notifying(scene, monkeypatch, sent):
    """첫 수집은 비교 대상이 없으므로 저장만 하고 알리지 않는다."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    summary = run_scrape.run(delay=0)

    assert summary['targets'] == 2 and summary['collected'] == 2
    assert summary['sent'] == 0
    with app.app_context():
        assert Snapshot.query.count() == 2
    assert sent == []


def test_second_run_detects_change_and_notifies(scene, monkeypatch, sent):
    """만석이던 배에 자리가 나면 알림이 나간다. 이 서비스의 목적이다."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    run_scrape.run(delay=0)

    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 3)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    summary = run_scrape.run(delay=0)

    assert summary['transitions'] == 1 and summary['sent'] == 1
    assert len(sent) == 1
    assert '자리 3석 열림' in sent[0]['title']
    with app.app_context():
        assert Notification.query.filter_by(result=webpush.SENT).count() == 1


def test_unchanged_state_sends_nothing(scene, monkeypatch, sent):
    """상태가 그대로면 매 시간 돌아도 조용하다."""
    app, _ = scene
    responses = {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    }
    patch_fetch(monkeypatch, responses)

    run_scrape.run(delay=0)
    summary = run_scrape.run(delay=0)

    assert summary['sent'] == 0 and sent == []


def test_notification_links_to_the_actual_boat_page_not_status(scene, monkeypatch, sent):
    """알림을 눌렀을 때 조회 화면(/status)이 아니라 실제 배 예약 페이지로 가야 한다.

    실측 버그: check_single_boat() 의 entries 는 배별 source_url 을 담지 않는다
    (result 최상위의 used_url/source_url 에만 있다). 스케줄러가 raw entries 를
    그대로 Observation 으로 옮기면 source_url 이 항상 빈 문자열이 되고,
    build_payload 가 '' or '/status' 로 폴백해 자리남 알림을 눌러도 조회
    화면으로만 갔다. 사용자가 실제로 이걸 겪었다.
    """
    app, boat_ids = scene

    def fake(boat_url, year, month, day, debug_enabled=False, known_ship_name=None):
        # 실제 파서처럼 entry 에는 source_url 이 없고, result 최상위에만 있다.
        return {'entries': [entry('1호', 'full', 0)], 'used_url': boat_url + '/ship/schedule_fleet/202612'}

    monkeypatch.setattr('services.reservation_checker.check_single_boat', fake)
    run_scrape.run(delay=0)

    def fake_open(boat_url, year, month, day, debug_enabled=False, known_ship_name=None):
        return {'entries': [entry('1호', 'open', 3)], 'used_url': boat_url + '/ship/schedule_fleet/202612'}

    monkeypatch.setattr('services.reservation_checker.check_single_boat', fake_open)
    run_scrape.run(delay=0)

    assert len(sent) == 1
    assert sent[0]['url'] == 'https://b0.example/x/ship/schedule_fleet/202612'
    assert sent[0]['url'] != '/status'


# --- 실패 격리 --------------------------------------------------------------

def test_fetch_error_is_counted_as_failure_not_success(scene, monkeypatch, sent):
    """조회 실패를 '수집 성공, 변화 없음' 으로 세면 안 된다.

    실측(2026-09, Actions): 6척 중 5척이 연결 실패인데 로그에는
    collected=6, failed=0 으로 찍혔다. 실패를 성공으로 세면 무엇이 망가졌는지
    아무도 모르고, 알림이 안 와도 원인을 찾을 수 없다.
    """
    app, _ = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [], 'error': 'http_error:connect timeout'},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    summary = run_scrape.run(delay=0)

    assert summary['collected'] == 1
    assert summary['failed'] == 1


def test_fetch_error_does_not_wipe_last_known_state(scene, monkeypatch, sent):
    """조회 실패는 '상태가 사라졌다'가 아니다. 기존 스냅샷을 지우면 안 된다."""
    app, _ = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 5)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    run_scrape.run(delay=0)

    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [], 'error': 'http_status:403'},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    summary = run_scrape.run(delay=0)

    assert summary['sent'] == 0, '조회 실패로 가짜 알림이 나가면 안 된다'
    with app.app_context():
        row = Snapshot.query.filter_by(ship_name='1호').one()
        assert (row.status, row.available) == ('open', 5), '마지막으로 알던 상태가 남아야 한다'


def test_one_boat_raising_does_not_stop_the_rest(scene, monkeypatch, sent):
    app, _ = scene
    import scheduler.run_scrape as rs
    original = rs.collect_one

    def flaky(boat, target_date, dry_run):
        if boat.name == '배0호':
            raise RuntimeError('터짐')
        return original(boat, target_date, dry_run)

    monkeypatch.setattr(rs, 'collect_one', flaky)
    patch_fetch(monkeypatch, {
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    summary = run_scrape.run(delay=0)

    assert summary['failed'] == 1 and summary['collected'] == 1
    with app.app_context():
        assert Snapshot.query.count() == 1


def test_one_boat_db_failure_does_not_poison_the_rest(scene, monkeypatch, sent):
    """실측 버그(2026-09-15 레드히어로): 위 격리 테스트는 순수 파이썬 예외로만
    실패를 흉내 냈는데, 그건 SQLAlchemy 세션 자체를 오염시키지 않아 다음 배가
    문제없이 처리됐다. 진짜 DB 오류(제약 위반)로 세션이 오염되면 얘기가
    다르다 - rollback 없이 다음 배로 넘어가면 그 배의 저장·알림까지 전부
    조용히 실패한다. 이게 실제로 겪은 것과 같은 종류의 버그다: 체크 기록
    로그엔 남는데 푸시는 하나도 안 갔다."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    run_scrape.run(delay=0)   # 1회차: 베이스라인(둘 다 마감, 비교 대상 확보)

    import scheduler.run_scrape as rs
    original = rs.collect_one

    def flaky(boat, target_date, dry_run):
        if boat.name == '배0호':
            # watch_id 는 nullable=False - 실제 제약 조건 위반으로 세션을
            # 진짜로 오염시킨다(순수 RuntimeError 와 다르게).
            db.session.add(Notification(watch_id=None, dedup_key='x', channel='webpush', result='sent'))
            db.session.flush()
        return original(boat, target_date, dry_run)

    monkeypatch.setattr(rs, 'collect_one', flaky)
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'open', 3)]},   # 2호는 이번에 진짜 자리남 전환
    })

    summary = run_scrape.run(delay=0)

    assert summary['failed'] == 1
    assert summary['sent'] == 1, 'DB 오류로 세션이 오염돼도 뒤이은 배(2호)는 정상 알림이 가야 한다'
    assert len(sent) == 1


# --- 대상 선정 --------------------------------------------------------------

def test_only_watched_targets_are_collected(app, monkeypatch, sent):
    """감시 안 걸린 배는 수집하지 않는다. 이게 수집량을 작게 유지하는 핵심이다."""
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    fetched = []

    with app.app_context():
        watched_boat = add_boat_instance(name='감시배', url='https://watched.example/x',
                                         city='인천', port='남항(인천항)', note='', is_shared=False)
        add_boat_instance(name='안보는배', url='https://ignored.example/x',
                          city='인천', port='남항(인천항)', note='', is_shared=False)
        sub = upsert_subscriber('https://push.example/aaa', 'k', 'a')
        add_watch(sub, watched_boat.id, '1호', DATE)

    def fake(boat_url, year, month, day, debug_enabled=False, known_ship_name=None):
        fetched.append(boat_url)
        return {'entries': [entry('1호', 'full', 0)]}

    monkeypatch.setattr('services.reservation_checker.check_single_boat', fake)
    run_scrape.run(delay=0)

    assert fetched == ['https://watched.example/x']


def test_past_date_watches_are_purged(app, monkeypatch, sent):
    """지난 날짜 감시는 화면에서 자동 해제될 뿐 아니라 아예 지워진다 -
    슬롯을 계속 먹거나 표에 남아있으면 안 된다(사용자 결정)."""
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    with app.app_context():
        boat = add_boat_instance(name='배', url='https://b.example/x',
                                 city='인천', port='남항(인천항)', note='', is_shared=False)
        sub = upsert_subscriber('https://push.example/aaa', 'k', 'a')
        add_watch(sub, boat.id, '1호', '2020-01-01')      # 지난 날짜
        add_watch(sub, boat.id, '2호', DATE)              # 미래

    monkeypatch.setattr('services.reservation_checker.check_single_boat',
                        lambda *a, **kw: {'entries': [entry('2호', 'full', 0)]})

    summary = run_scrape.run(delay=0)

    assert summary['expired_watches'] == 1
    assert summary['targets'] == 1, '지난 날짜는 수집 대상에서 빠진다'
    with app.app_context():
        remaining = Watch.query.all()
        assert len(remaining) == 1 and remaining[0].ship_name == '2호', \
            '지난 날짜 감시 행은 비활성이 아니라 완전히 삭제돼야 한다'


def test_main_refuses_to_run_without_database_url(monkeypatch, capsys):
    """DATABASE_URL 없이 돌면 로컬 SQLite 를 보게 되어 감시를 하나도 못 찾고,
    아무 일도 안 한 채 성공한 것처럼 끝난다. CI 에서 초록불인데 알림은 영영
    안 오는 상태가 되므로 크게 실패해야 한다."""
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr('sys.argv', ['run_scrape.py'])

    called = []
    monkeypatch.setattr(run_scrape, 'run', lambda **kw: called.append(kw) or {})

    assert run_scrape.main() == 2
    assert called == [], '수집을 시도조차 하면 안 된다'


def test_allow_local_db_opt_out(app, monkeypatch):
    """개발 중에는 로컬 DB 로 돌려볼 수 있어야 한다."""
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr('sys.argv', ['run_scrape.py', '--allow-local-db'])
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)

    assert run_scrape.main() == 0


def test_main_fails_when_nothing_could_be_collected(app, monkeypatch):
    """감시가 있는데 하나도 못 긁었으면 실패다. 조용히 넘어가면 매시간
    초록불을 내면서 알림은 오지 않는다."""
    monkeypatch.setenv('DATABASE_URL', 'postgresql://x/y')
    monkeypatch.setattr('sys.argv', ['run_scrape.py'])
    monkeypatch.setattr(run_scrape, 'run',
                        lambda **kw: {'targets': 5, 'collected': 0, 'failed': 5,
                                      'transitions': 0, 'sent': 0, 'expired_watches': 0})

    assert run_scrape.main() == 1


def test_no_targets_is_a_clean_noop(app, monkeypatch):
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    summary = run_scrape.run(delay=0)
    assert summary['targets'] == 0 and summary['collected'] == 0


# --- dry-run ---------------------------------------------------------------

def test_dry_run_writes_nothing(scene, monkeypatch, sent):
    app, _ = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 3)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    run_scrape.run(dry_run=True, delay=0)

    with app.app_context():
        assert Snapshot.query.count() == 0
    assert sent == []


# --- 체크 기록 로그 ----------------------------------------------------------

def test_watched_ship_gets_a_check_log_row(scene, monkeypatch, sent):
    """감시 중인 선박은 확인할 때마다 이력이 한 줄 남아야 한다."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 3)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    run_scrape.run(delay=0)

    with app.app_context():
        rows = WatchCheckLog.query.filter_by(boat_id=boat_ids[0], ship_name='1호').all()
        assert len(rows) == 1
        assert rows[0].available == 3
        assert rows[0].target_date == DATE


def test_check_log_changed_flag_matches_whether_a_notification_fired(scene, monkeypatch, sent):
    """자리가 나서 알림이 간 확인은 changed=True, 그대로인 확인은 False."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    run_scrape.run(delay=0)  # 1회차: 최초 저장, 전환 없음

    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 3)]},   # 자리 남 - 변화
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},   # 그대로
    })
    run_scrape.run(delay=0)  # 2회차: 배0만 변화

    with app.app_context():
        latest_b0 = (WatchCheckLog.query.filter_by(boat_id=boat_ids[0], ship_name='1호')
                    .order_by(WatchCheckLog.id.desc()).first())
        latest_b1 = (WatchCheckLog.query.filter_by(boat_id=boat_ids[1], ship_name='2호')
                    .order_by(WatchCheckLog.id.desc()).first())
        assert latest_b0.changed is True
        assert latest_b1.changed is False


def test_check_log_skips_ships_nobody_is_watching(app, monkeypatch):
    """같은 배 페이지에 실린 다른 선박(감시 안 함)은 기록하지 않는다.

    sunsang24 선단 페이지처럼 한 배 URL이 여러 선박을 같이 내놓을 수 있다.
    체크 기록 로그는 '내가 감시하는 것을 확인했다'는 확인용이지 전체 수집
    로그가 아니다.
    """
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    with app.app_context():
        boat = add_boat_instance(name='선단호', url='https://fleet.example/x',
                                 city='인천', port='남항(인천항)', note='', is_shared=False)
        sub = upsert_subscriber('https://push.example/aaa', 'k', 'a', '나')
        add_watch(sub, boat.id, '감시함호', DATE)   # '감시안함호'는 안 건다
        boat_id = boat.id

    patch_fetch(monkeypatch, {
        'https://fleet.example/x': {'entries': [
            entry('감시함호', 'open', 5), entry('감시안함호', 'open', 2),
        ]},
    })
    run_scrape.run(delay=0)

    with app.app_context():
        ship_names = {row.ship_name for row in WatchCheckLog.query.filter_by(boat_id=boat_id).all()}
        assert ship_names == {'감시함호'}


def test_collection_failure_still_logs_an_attempted_check(scene, monkeypatch, sent):
    """수집이 실패해도 '확인을 시도는 했다'를 정직하게 남긴다(자리 수는 모름)."""
    app, boat_ids = scene
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [], 'error': 'http_error:connect timeout'},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })

    run_scrape.run(delay=0)

    with app.app_context():
        row = WatchCheckLog.query.filter_by(boat_id=boat_ids[0], ship_name='1호').one()
        assert row.available is None
        assert row.changed is False


# --- 반복 알림(자리 열림 뒤 30분 간격 최대 2회) ------------------------------

def test_seat_stays_open_gets_two_reminders_then_stops(scene, monkeypatch, sent):
    """사용자 요청: 자리남 최초 알림 뒤에도 자리가 계속 있으면 다음 두 번의
    수집 주기(30분 간격)에 반복 알림이 나가고, 그 다음부터는 조용해진다."""
    app, boat_ids = scene
    open_responses = {
        'https://b0.example/x': {'entries': [entry('1호', 'open', 3)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    }
    patch_fetch(monkeypatch, {
        'https://b0.example/x': {'entries': [entry('1호', 'full', 0)]},
        'https://b1.example/x': {'entries': [entry('2호', 'full', 0)]},
    })
    run_scrape.run(delay=0)                       # 1회차: 최초 저장, 전환 없음

    patch_fetch(monkeypatch, open_responses)
    first = run_scrape.run(delay=0)                # 2회차: 자리남 - 최초 알림
    second = run_scrape.run(delay=0)                # 3회차: 여전히 열림 - 반복 1
    third = run_scrape.run(delay=0)                 # 4회차: 여전히 열림 - 반복 2
    fourth = run_scrape.run(delay=0)                # 5회차: 여전히 열림 - 더 없음

    assert first['sent'] == 1 and first['reminders_sent'] == 0
    assert second['sent'] == 0 and second['reminders_sent'] == 1
    assert third['sent'] == 0 and third['reminders_sent'] == 1
    assert fourth['sent'] == 0 and fourth['reminders_sent'] == 0
    assert len(sent) == 3, '최초 1 + 반복 2 = 총 3건이어야 한다'


def test_purge_removes_only_logs_older_than_retention(app):
    """2일 지난 체크 기록만 정리하고, 최근 것은 남긴다."""
    from datetime import datetime, timedelta

    from services.snapshot_repository import purge_old_check_logs

    with app.app_context():
        boat = add_boat_instance(name='배호', url='https://x.example/x',
                                 city='인천', port='남항(인천항)', note='', is_shared=False)
        old = WatchCheckLog(boat_id=boat.id, ship_name='1호', target_date=DATE,
                            checked_at=datetime.utcnow() - timedelta(days=3), available=1)
        fresh = WatchCheckLog(boat_id=boat.id, ship_name='1호', target_date=DATE,
                              checked_at=datetime.utcnow() - timedelta(hours=1), available=2)
        db.session.add_all([old, fresh])
        db.session.commit()

        deleted = purge_old_check_logs()

        assert deleted == 1
        remaining = WatchCheckLog.query.all()
        assert len(remaining) == 1 and remaining[0].id == fresh.id


def test_past_watch_is_purged_at_korean_midnight_even_though_server_is_still_utc_yesterday(app, monkeypatch, sent):
    """서버(Render)는 UTC 라서 한국 새벽 06시는 아직 '전날 21시'다. 감시 만료를 서버 로컬 날짜로
    판단하면 하루가 끝난 배 감시가 한국 시간 09시까지 남아 계속 수집된다(실제로 겪음).
    기준은 항상 한국(KST) 날짜여야 한다. 먼 미래로 시계를 고정해 실제 오늘 날짜와 섞이지 않게 한다."""
    import timeutil
    from datetime import datetime
    monkeypatch.setattr(run_scrape, 'create_app', lambda: app)
    with app.app_context():
        boat = add_boat_instance(name='배', url='https://b.example/x',
                                 city='인천', port='남항(인천항)', note='', is_shared=False)
        sub = upsert_subscriber('https://push.example/aaa', 'k', 'a')
        add_watch(sub, boat.id, '1호', '2030-01-01')      # KST 로는 이미 하루가 지난 날짜
        add_watch(sub, boat.id, '2호', '2030-01-02')      # KST 기준 오늘
    monkeypatch.setattr('services.reservation_checker.check_single_boat',
                        lambda *a, **kw: {'entries': [entry('2호', 'full', 0)]})
    # UTC 2030-01-01 21:00 == KST 2030-01-02 06:00
    monkeypatch.setattr(timeutil, '_utcnow', lambda: datetime(2030, 1, 1, 21, 0))

    summary = run_scrape.run(delay=0)

    assert summary['expired_watches'] == 1, 'KST 로 하루 지난 감시는 UTC 로는 아직 전날이어도 지워져야 한다'
    with app.app_context():
        assert [w.ship_name for w in Watch.query.all()] == ['2호']
