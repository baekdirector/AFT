from flask import Flask, jsonify, render_template, request
import webbrowser
import os
import sys
from datetime import timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from db import db


def _ensure_ip_location_hosting_column(app):
    """db.create_all() 은 없는 테이블만 만들 뿐, 이미 배포된 테이블에 새로
    추가된 컬럼(IpLocation.is_hosting)은 반영하지 않는다. 이 프로젝트는
    Alembic 같은 마이그레이션 도구 없이 가볍게 유지하기로 했으므로(스트랭글러
    원칙 - 리포 재구성 금지), ip_locations 테이블이 이미 있는데 컬럼이
    없을 때만 idempotent 하게 ALTER TABLE 로 보정한다. 새로 컬럼이 생기는
    순간이라 기존 캐시 행은 hosting 여부를 모른 채로 남는데, 그 캐시를
    지워서 다음 /admin 조회 때 자동으로 다시 채워지게 한다(캐시일 뿐이라
    지워도 안전 - 원본 방문 기록인 VisitLog 는 건드리지 않는다)."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'ip_locations' not in inspector.get_table_names():
            return
        existing_columns = {col['name'] for col in inspector.get_columns('ip_locations')}
        if 'is_hosting' in existing_columns:
            return
        with db.engine.begin() as conn:
            conn.execute(text('ALTER TABLE ip_locations ADD COLUMN is_hosting BOOLEAN DEFAULT FALSE'))
            conn.execute(text('DELETE FROM ip_locations'))
        app.logger.info('ip_locations.is_hosting 컬럼을 추가하고 캐시를 비웠다(재조회 예정)')
    except Exception:
        app.logger.exception('ip_locations 스키마 보정 실패')


def _ensure_fishing_trip_prepaid_column(app):
    """fishing_trips.prepaid(선비 입금 여부)는 테이블이 운영에 먼저 만들어진
    뒤에 추가됐다 - 없을 때만 idempotent 하게 ALTER TABLE 로 보정한다."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'fishing_trips' not in inspector.get_table_names():
            return
        if 'prepaid' in {col['name'] for col in inspector.get_columns('fishing_trips')}:
            return
        with db.engine.begin() as conn:
            conn.execute(text('ALTER TABLE fishing_trips ADD COLUMN prepaid BOOLEAN NOT NULL DEFAULT FALSE'))
        app.logger.info('fishing_trips.prepaid 컬럼을 추가했다')
    except Exception:
        app.logger.exception('fishing_trips 스키마 보정 실패')


def _ensure_gear_item_status_column(app):
    """gear_items.status(사용 중/부러짐/분실)도 운영 테이블이 먼저 있어서 나중에
    붙였다 - 위 prepaid 와 같은 방식으로 없을 때만 보정한다."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'gear_items' not in inspector.get_table_names():
            return
        if 'status' in {col['name'] for col in inspector.get_columns('gear_items')}:
            return
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE gear_items ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'active'"))
        app.logger.info('gear_items.status 컬럼을 추가했다')
    except Exception:
        app.logger.exception('gear_items 스키마 보정 실패')


def _ensure_snapshot_shiptime_columns(app):
    """위 _ensure_ip_location_hosting_column 과 같은 이유(Alembic 없이 가볍게
    유지, db.create_all() 은 기존 테이블에 새 컬럼을 안 얹어준다) - snapshots
    테이블은 이미 운영 DB에 실데이터가 차 있어서 shiptime_from/shiptime_to
    (운항시간 파싱 결과) 컬럼을 새로 보태야 한다. is_hosting 때와 달리 이번엔
    nullable 컬럼이라 DEFAULT 도 필요 없고, 기존 행을 지울 필요도 없다 -
    그냥 NULL로 남아있다가 다음 스크래핑 때 자연히 채워진다."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'snapshots' not in inspector.get_table_names():
            return
        existing_columns = {col['name'] for col in inspector.get_columns('snapshots')}
        missing = [c for c in ('shiptime_from', 'shiptime_to') if c not in existing_columns]
        if not missing:
            return
        with db.engine.begin() as conn:
            for col in missing:
                conn.execute(text(f'ALTER TABLE snapshots ADD COLUMN {col} VARCHAR(5)'))
        app.logger.info('snapshots 테이블에 %s 컬럼을 추가했다', missing)
    except Exception:
        app.logger.exception('snapshots 운항시간 컬럼 보정 실패')


def _ensure_subscriber_device_columns(app):
    """위 두 함수와 같은 이유(Alembic 없이 가볍게 유지) - subscribers 테이블에
    관리자 콘솔 "알림 등록" 탭이 기기별로 묶어 보여줄 ip/device_type/
    user_agent 컬럼과, 구독 endpoint가 조용히 회전해도 같은 기기를 알아보기
    위한 device_id 컬럼을 보탠다. shiptime 때와 같은 이유로 전부 nullable이라
    기존 행을 건드릴 필요가 없다 - 다음 구독 갱신 때 자연히 채워진다."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'subscribers' not in inspector.get_table_names():
            return
        existing_columns = {col['name'] for col in inspector.get_columns('subscribers')}
        missing = [c for c in ('ip', 'device_type', 'user_agent', 'device_id') if c not in existing_columns]
        if not missing:
            return
        col_types = {'ip': 'VARCHAR(64)', 'device_type': 'VARCHAR(16)', 'user_agent': 'VARCHAR(500)',
                    'device_id': 'VARCHAR(64)'}
        with db.engine.begin() as conn:
            for col in missing:
                conn.execute(text(f'ALTER TABLE subscribers ADD COLUMN {col} {col_types[col]}'))
            if 'device_id' in missing:
                conn.execute(text(
                    'CREATE INDEX IF NOT EXISTS ix_subscribers_device_id ON subscribers (device_id)'))
        app.logger.info('subscribers 테이블에 %s 컬럼을 추가했다', missing)
    except Exception:
        app.logger.exception('subscribers 기기정보 컬럼 보정 실패')


def _ensure_notification_reminder_columns(app):
    """위 세 함수와 같은 이유(Alembic 없이 가볍게 유지) - notifications 테이블에
    반복 알림("자리 열림 뒤에도 계속 열려 있으면 30분 간격으로 최대 2번 더
    알린다", 사용자 요청)을 판단하는 데 쓰는 kind/reminder_index 컬럼을
    보탠다. kind 는 nullable(과거 행은 NULL로 남아도 무방 - 반복 알림 판정
    대상에서 그냥 빠질 뿐이다), reminder_index 는 기본값 0이라 기존 행도
    바로 "최초 알림"으로 해석된다."""
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
        if 'notifications' not in inspector.get_table_names():
            return
        existing_columns = {col['name'] for col in inspector.get_columns('notifications')}
        missing = [c for c in ('kind', 'reminder_index') if c not in existing_columns]
        if not missing:
            return
        with db.engine.begin() as conn:
            if 'kind' in missing:
                conn.execute(text('ALTER TABLE notifications ADD COLUMN kind VARCHAR(32)'))
            if 'reminder_index' in missing:
                conn.execute(text(
                    'ALTER TABLE notifications ADD COLUMN reminder_index INTEGER DEFAULT 0 NOT NULL'))
        app.logger.info('notifications 테이블에 %s 컬럼을 추가했다', missing)
    except Exception:
        app.logger.exception('notifications 반복알림 컬럼 보정 실패')


def _database_uri(database_url, sqlite_path):
    """DATABASE_URL(Neon) → SQLAlchemy 주소. 없으면 로컬 SQLite.

    Postgres 는 드라이버를 psycopg2 로 명시한다 - SQLAlchemy 2.1 부터
    'postgresql://' 의 기본 드라이버가 psycopg(3)로 바뀌어, psycopg2 만
    설치된 운영(Render)에서 앱이 아예 뜨지 못했다(2026-09-30 배포 실패)."""
    if not database_url:
        return f'sqlite:///{sqlite_path}'
    for prefix in ('postgres://', 'postgresql://'):
        if database_url.startswith(prefix):
            return 'postgresql+psycopg2://' + database_url[len(prefix):]
    return database_url


def create_app(test_config=None):
    app = Flask(__name__, static_folder='../img', static_url_path='/img')
    os.makedirs(app.instance_path, exist_ok=True)

    sqlite_path = os.path.join(app.instance_path, 'boats.db').replace('\\', '/')
    app.config['SQLALCHEMY_DATABASE_URI'] = _database_uri(os.environ.get('DATABASE_URL'), sqlite_path)
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'change_this_in_production')
    # admin "로그인 유지" 체크 시 세션 쿠키 수명(session.permanent=True 일 때만 적용)
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
    app.config['DEBUG_LOGGING_ENABLED'] = False
    # /api/status 의 배별 동시 조회 스레드 수.
    #
    # 라이브 실측(2026-09, Render 무료 인스턴스 0.1 CPU / 71척):
    #     동시요청   워커24    워커4
    #       1척       6.9s      -
    #       8척      22.5s    10.6s
    #      24척      67.8s      -
    #      71척     122.7s     105s
    # 처리량이 동시성 8 이상에서 약 0.35척/초로 포화되고, 워커 4 일 때의
    # 0.68~0.75척/초보다 오히려 나쁘다. IO 대기가 아니라 0.1 CPU 위에서의
    # 파싱 CPU/GIL 경합이 병목이라, 스레드를 늘리면 손해다. 그래서 4 를 유지한다.
    #
    # 잘림(71척 중 19척만 오던 증상)의 실제 원인은 동시성이 아니라 gunicorn
    # 기본 --timeout 30 이었다. 그건 Procfile / Render Start Command 에서 해결했다.
    #
    # 근본 해결은 이 값을 키우는 게 아니라 Phase B(스냅샷) + D(스케줄러)로
    # 요청 경로에서 라이브 스크래핑을 없애는 것이다. 이건 그때까지의 가교다.
    # 튜닝은 재배포 없이 환경변수로 한다.
    try:
        app.config['STATUS_MAX_WORKERS'] = max(1, int(os.environ.get('STATUS_MAX_WORKERS', 4)))
    except (TypeError, ValueError):
        app.config['STATUS_MAX_WORKERS'] = 4

    if test_config is not None:
        app.config.from_mapping(test_config)

    # Neon 은 유휴 커넥션을 서버 쪽에서 먼저 끊는다(자동 절전/유휴 타임아웃).
    # SQLAlchemy 커넥션 풀은 그 사실을 모른 채 죽은 커넥션을 재사용하려다 500 을
    # 낸다. 실측(2026-09): 오래 방치된 뒤의 첫 GET /status 가 그렇게 죽었다.
    # pool_pre_ping 이 커넥션을 쓰기 전에 가벼운 핑으로 살아있는지 확인하고,
    # 죽었으면 조용히 재연결한다. pool_recycle 은 Neon 이 끊기 전에 앱이 먼저
    # 갱신하게 한다. test_config 가 최종 URI 를 바꿀 수 있으므로, 이 판단은
    # test_config 반영 이후 실제 설정된 URI 를 보고 한다(env var 만 보면 테스트가
    # SQLALCHEMY_DATABASE_URI 를 직접 주는 경우를 놓친다).
    final_uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if final_uri.startswith('postgres'):
        app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
            'pool_pre_ping': True,
            'pool_recycle': 280,
        }

    db.init_app(app)

    from routes.views import views
    from build_info import build_time_kst

    @app.context_processor
    def _inject_build_time():
        return {'build_time': build_time_kst()}

    app.register_blueprint(views, url_prefix='')

    from routes.watch_views import watch_views
    app.register_blueprint(watch_views, url_prefix='')

    from routes.fishing_views import fishing_views
    app.register_blueprint(fishing_views, url_prefix='')

    import models

    from services.visit_logger import log_visit

    @app.before_request
    def _track_visit():
        log_visit()

    @app.errorhandler(404)
    def _friendly_404(exc):
        # 옛 알림 링크나 잘못 친 주소에서 영문 기본 페이지만 보이고 돌아갈 길이
        # 없었다. 스크립트가 부르는 API 는 화면 대신 JSON 으로 답한다.
        if request.path.startswith(('/api/', '/admin/api/')):
            return jsonify({'error': '없는 주소입니다.'}), 404
        return render_template('error404.html'), 404

    @app.errorhandler(500)
    def _friendly_500(exc):
        # 원인 불문 전부 여기로 온다. 알림 링크를 눌렀을 때 Render 의 기본
        # 오류 페이지(설명 없는 영문 텍스트)만 보이는 것보다, 다시 시도하라는
        # 안내와 조회 화면으로 가는 버튼을 주는 편이 낫다. 실제 원인은 로그에
        # 남기되 사용자에게는 스택트레이스를 보여주지 않는다.
        app.logger.error('처리되지 않은 오류: %s', exc, exc_info=exc)
        try:
            return render_template('error500.html'), 500
        except Exception:
            # 템플릿 렌더링 자체가 실패하는 최악의 경우를 위한 마지막 방어선
            return '일시적인 오류입니다. 잠시 후 다시 시도해주세요.', 500

    with app.app_context():
        db.create_all()
        _ensure_ip_location_hosting_column(app)
        _ensure_snapshot_shiptime_columns(app)
        _ensure_subscriber_device_columns(app)
        _ensure_notification_reminder_columns(app)
        _ensure_fishing_trip_prepaid_column(app)
        _ensure_gear_item_status_column(app)
        from db import initialize_shared_boats, initialize_ports, fix_ship_port_typos
        initialize_shared_boats()
        initialize_ports()
        fix_ship_port_typos()

    return app

if __name__ == '__main__':
    app = create_app()
    if os.environ.get('WERKZEUG_RUN_MAIN') == 'true':
        webbrowser.open('http://127.0.0.1:5000')
    app.run(host='127.0.0.1', port=5000, debug=True)
