"""
수집 -> 스냅샷 비교 -> 알림. Phase D. run_pipeline()이 이 파이프라인의 본체고,
외부 cron 서비스(cron-job.org, 30분 간격)가 `/api/scrape/run`을 호출해 트리거한다
(GitHub Actions는 더 이상 이 트리거에 관여하지 않는다 - PLAN.md D21).

이 파일이 웹 앱과 분리돼 있는 이유:
Render 무료 인스턴스는 15분 무활동 후 잠들고, 잠든 동안에는 아무것도 수집하지
못한다. 그래서 CLI(`run()`)로도 독립 실행 가능하게 분리해뒀다 - 웹이 잠들어
있어도 트리거만 오면(cron-job.org가 `/api/scrape/run`을 호출하는 순간 Render가
깨어난다) 수집과 발송이 이 파일 안에서 끝까지 실행된다.

전 선박을 훑지 않는다. 감시 등록된 (배, 날짜) 만 수집한다. 그래서 한 번 도는
비용이 감시 수에 비례하고, 사람당 5척 상한이 곧 부하 상한이다.

필요한 환경변수:
  DATABASE_URL       웹과 같은 DB (없으면 로컬 SQLite 라 아무 의미가 없다)
  VAPID_*            발송용. 없으면 수집만 하고 발송은 건너뛴다.

사용법:
  python src/scheduler/run_scrape.py
  python src/scheduler/run_scrape.py --dry-run     # 저장/발송 없이 수집만
"""
from __future__ import annotations

import argparse
import datetime
import logging
import os
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # -> src/
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# 'app' 이라는 이름은 루트 app.py 와 겹친다. 루트 쪽에는 create_app 이 없고
# import 하는 것만으로 앱을 하나 만들어버리므로, 패키지 경로로 명시해서 읽는다.
# 모듈 수준에서 잡아야 테스트가 monkeypatch 로 갈아끼울 수 있다.
try:
    from src.app import create_app
except ImportError:                     # 스케줄러를 src/ 안에서 직접 실행할 때
    from app import create_app

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    stream=sys.stdout,
)
logger = logging.getLogger('run_scrape')

#: 배 사이 요청 간격(초). 원본 사이트 배려 + 차단 회피.
DEFAULT_DELAY = float(os.environ.get('SCRAPE_DELAY_SECONDS', '1.0'))


class CollectionFailed(Exception):
    """조회 자체가 실패했다(연결 실패·차단 등).

    예전에는 이 경우 빈 목록을 돌려줬는데, 호출부가 그걸 '성공적으로 수집했고
    변화가 없었다' 로 세어 집계가 거짓말을 했다. 실측(2026-09, Actions):
    6척 중 5척이 연결 실패인데 로그에는 collected=6, failed=0 으로 찍혔다.
    실패를 성공으로 세면 무엇이 망가졌는지 아무도 모른다.
    """


def collect_one(boat, target_date: str, dry_run: bool):
    """배 한 척, 날짜 하나를 수집하고 (전환 목록, 관측 목록)을 돌려준다.

    관측 목록까지 같이 돌려주는 이유: run_pipeline() 이 "이번 회차에 새
    전환은 없었지만 지금도 자리가 열려 있는" 감시 대상을 찾아 반복 알림
    (dispatch_reminders)을 보내려면 전환뿐 아니라 현재 상태 전체가 필요하다.

    실패는 격리한다. 한 척이 터져도 나머지 수집은 계속돼야 한다.
    """
    from db import db
    from models import Boat  # noqa: F401  (관계 로딩용)
    from services.reservation_checker import check_single_boat
    from services.snapshot import entries_to_observations
    from services.snapshot_repository import apply_observations, record_check_log

    year, month, day = (int(part) for part in target_date.split('-'))
    info = check_single_boat(boat.url, year, month, day, known_ship_name=boat.name)
    entries = info.get('entries') or []

    if info.get('error'):
        # 조회 자체가 실패했다. 관측을 만들지 않는다 - 빈 관측을 저장하면
        # 마지막으로 알던 상태를 지우거나 가짜 전환을 만들어낸다.
        logger.warning('  수집 실패 %s %s: %s', boat.name, target_date, info['error'])
        try:
            record_check_log(boat.id, target_date, observations=None)
        except Exception:
            # 체크 기록 로그는 부가 정보다. 이게 실패했다고 실제 실패 처리
            # (CollectionFailed)까지 막으면 안 된다. rollback을 꼭 같이 해야
            # 한다 - 안 하면 이 배의 실패가 세션을 오염시켜 다음 배들의
            # DB 작업까지 연쇄로 조용히 실패한다(services/notify/dispatcher.py
            # dispatch_all에서 실제로 겪은 것과 같은 종류의 버그).
            db.session.rollback()
            logger.exception('  체크 기록 로그 저장 실패(실패 케이스) %s %s', boat.name, target_date)
        raise CollectionFailed(str(info['error']))

    # check_single_boat() 의 entries 는 배별 source_url 을 담지 않는다
    # (result 최상위의 used_url/source_url 만 있다). /api/status 의 라이브
    # 조회 경로(routes/views.py process_boat)는 이걸 채워 넣어 알림 URL이
    # 늘 실제 배 페이지였지만, 스케줄러는 raw entries 를 그대로 넘겨서
    # source_url 이 항상 빈 문자열이었다. 그 결과 자리남 알림을 눌러도
    # 조회 화면(/status)으로만 갔다. 여기서 같은 보정을 해준다.
    page_url = info.get('used_url') or info.get('source_url') or boat.url
    for entry in entries:
        entry.setdefault('source_url', page_url)

    observations = entries_to_observations(boat.id, target_date, entries)
    if dry_run:
        logger.info('  [dry-run] %s %s: 관측 %d건', boat.name, target_date, len(observations))
        return [], observations

    transitions = apply_observations(boat.id, target_date, observations)
    try:
        record_check_log(boat.id, target_date, observations, transitions)
    except Exception:
        # 체크 기록 로그는 부가 정보다. 이게 실패했다고 이미 성공한 수집·
        # 스냅샷 저장까지 실패로 되돌리면 안 된다. apply_observations는
        # 이미 커밋됐으니 여기서 rollback해도 그 결과는 안 지워진다 - 이
        # 예외로 오염된 세션만 걷어낸다(위 record_check_log 실패 케이스와
        # 같은 이유).
        db.session.rollback()
        logger.exception('  체크 기록 로그 저장 실패 %s %s', boat.name, target_date)
    return transitions, observations


def run_pipeline(dry_run: bool = False, delay: float = DEFAULT_DELAY) -> dict:
    """수집 -> 스냅샷 비교 -> 알림. 이미 앱 컨텍스트 안에서 호출해야 한다.

    CLI(run)와 웹 엔드포인트(/api/scrape/run)가 이 함수를 공유한다.

    엔드포인트가 필요한 이유: GitHub Actions 러너에서는 한국 중소 호스팅 상당수에
    TCP 연결이 되지 않는다. 실측(2026-09) 감시 6척 중 5척이 connect timeout 이고,
    타임아웃을 20초로 늘려도 같았다. SYN 에 응답이 없다는 뜻이라 방화벽에서
    드롭되는 것이다. 같은 배들이 Render 에서는 6/6 이 8.9초에 붙는다.
    그래서 긁는 일은 Render 가 하고 Actions 는 방아쇠만 당긴다.
    """
    from db import db
    from models import Boat
    from services.notify import webpush
    from services.notify.dispatcher import dispatch_all, dispatch_reminders
    from services.snapshot_repository import purge_old_check_logs, purge_old_visit_logs
    from services.watch_service import active_watch_targets, purge_past_watches

    summary = {'targets': 0, 'collected': 0, 'failed': 0,
               'transitions': 0, 'sent': 0, 'reminders_sent': 0, 'expired_watches': 0,
               'purged_check_logs': 0, 'purged_visit_logs': 0}

    from timeutil import kst_today
    today = kst_today().isoformat()   # 서버는 UTC - 감시 날짜는 한국 날짜 기준이다
    summary['expired_watches'] = purge_past_watches(today)
    if summary['expired_watches']:
        logger.info('지난 날짜 감시 %d건을 지웠다', summary['expired_watches'])

    try:
        summary['purged_check_logs'] = purge_old_check_logs()
        if summary['purged_check_logs']:
            logger.info('체크 기록 로그 %d건 정리(2일 초과)', summary['purged_check_logs'])
    except Exception:
        # 정리 실패가 수집·알림을 막으면 안 된다. 다음 실행에서 다시 시도된다.
        # rollback을 안 하면 이 실패 하나가 세션을 오염시켜 이 실행의 모든
        # 배 수집·알림까지 연쇄로 조용히 실패한다 - 이 함수 맨 앞에서 나는
        # 예외라 그 피해 범위가 가장 크다.
        db.session.rollback()
        logger.exception('체크 기록 로그 정리 실패')

    try:
        summary['purged_visit_logs'] = purge_old_visit_logs()
        if summary['purged_visit_logs']:
            logger.info('접속 이력 %d건 정리(90일 초과)', summary['purged_visit_logs'])
    except Exception:
        db.session.rollback()
        logger.exception('접속 이력 정리 실패')

    targets = active_watch_targets()
    summary['targets'] = len(targets)

    if not targets:
        logger.info('감시 등록된 대상이 없다. 할 일 없음.')
        return summary

    if not webpush.is_configured():
        logger.warning('VAPID 미설정 - 수집은 하되 발송은 건너뛴다.')

    logger.info('수집 대상 %d건 (감시 등록된 배·날짜만)', len(targets))

    all_transitions = []
    all_observations = []
    boat_names = {}

    # 대상 배를 한 번에 조회한다 - targets 만큼 Boat.query.get()을 반복하면
    # 감시 상한(사람당 20 x 사람 수)이 커질수록 왕복이 그만큼 늘어난다.
    boats_by_id = {
        b.id: b for b in
        Boat.query.filter(Boat.id.in_({boat_id for boat_id, _ in targets})).all()
    }

    for index, (boat_id, target_date) in enumerate(targets, 1):
        boat = boats_by_id.get(boat_id)
        if boat is None:
            logger.warning('[%d/%d] 배 %s 가 사라졌다 - 건너뛴다',
                           index, len(targets), boat_id)
            continue
        boat_names[boat_id] = boat.name

        logger.info('[%d/%d] %s %s', index, len(targets), boat.name, target_date)
        try:
            transitions, observations = collect_one(boat, target_date, dry_run)
            summary['collected'] += 1
        except CollectionFailed:
            # 이미 위에서 이유를 로그에 남겼다. 스택트레이스는 소음이다.
            # CollectionFailed를 던지기 전에 collect_one이 이미 rollback
            # 했으므로(그 함수 안 except 블록 참고) 여기서 또 할 필요는 없다.
            summary['failed'] += 1
            continue
        except Exception as exc:   # 실패 격리
            # collect_one 안에서 예상 못 한 예외가 났을 수 있다 - 세션이
            # 오염된 채로 다음 배로 넘어가면 그 배부터는 apply_observations/
            # record_check_log가 전부 조용히 실패한다(dispatcher.dispatch_all
            # 에서 실제로 겪은 것과 같은 버그 패턴).
            db.session.rollback()
            summary['failed'] += 1
            logger.exception('  예외 %s %s: %s', boat.name, target_date, exc)
            continue

        for transition in transitions:
            logger.info('  변화 감지: %s %s -> %s',
                        transition.ship_name,
                        transition.previous_status, transition.current_status)
        all_transitions.extend(transitions)
        all_observations.extend(observations)

        if index < len(targets) and delay > 0:
            time.sleep(delay)

    if dry_run:
        logger.info('[dry-run] 발송 생략')
        return summary

    if all_transitions:
        result = dispatch_all(all_transitions, boat_names)
        summary['transitions'] = result['transitions']
        summary['sent'] = result['sent']
        logger.info('발송 결과: %s', result)
    else:
        logger.info('알릴 변화 없음')

    # 이번 회차에 새로 전환된 (배,날짜,선박)은 방금 위에서 최초 알림을
    # 받았으니 반복 알림 대상에서 뺀다 - 안 그러면 같은 회차에 최초 알림과
    # 반복 알림이 동시에 나간다.
    transitioned_keys = {(t.boat_id, t.target_date, t.ship_name) for t in all_transitions}
    still_open = [obs for obs in all_observations if obs.key not in transitioned_keys]
    if still_open:
        reminder_result = dispatch_reminders(still_open, boat_names)
        summary['reminders_sent'] = reminder_result['sent']
        if reminder_result['sent']:
            logger.info('반복 알림 결과: %s', reminder_result)

    return summary


def run(dry_run: bool = False, delay: float = DEFAULT_DELAY) -> dict:
    """CLI 진입점용. 앱을 만들고 컨텍스트 안에서 파이프라인을 돌린다."""
    app = create_app()
    with app.app_context():
        return run_pipeline(dry_run=dry_run, delay=delay)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run', action='store_true',
                    help='저장도 발송도 하지 않고 수집만 해본다')
    ap.add_argument('--delay', type=float, default=DEFAULT_DELAY,
                    help='배 사이 요청 간격(초)')
    ap.add_argument('--allow-local-db', action='store_true',
                    help='DATABASE_URL 없이(로컬 SQLite) 실행을 허용한다. 개발용.')
    args = ap.parse_args()

    # DATABASE_URL 이 없으면 create_app() 이 로컬 SQLite 로 떨어진다. 그 DB 에는
    # 감시가 하나도 없으므로 '할 일 없음' 으로 조용히 끝나고 종료코드 0을 낸다.
    # CI 에서는 초록불로 보이는데 실제로는 아무 일도 안 한 것이다. 이런 실패가
    # 가장 나쁘다 - 알림이 안 오는데 아무도 이유를 모른다. 그래서 크게 실패한다.
    if not os.environ.get('DATABASE_URL') and not args.allow_local_db:
        logger.error(
            'DATABASE_URL 이 설정되지 않았다. 이대로 돌면 웹과 다른 로컬 SQLite 를 '
            '보게 되어 감시 대상을 하나도 찾지 못하고, 아무 일도 하지 않은 채 '
            '성공한 것처럼 끝난다.')
        logger.error(
            'Render 라면 환경변수 탭에 DATABASE_URL 이 등록돼 있는지 확인한다 '
            '(수집 트리거는 cron-job.org 가 /api/scrape/run 을 호출하는 것이라, '
            '이 CLI 를 직접 돌리는 경우는 로컬 디버깅뿐이다).')
        logger.error('개발 중 로컬 DB 로 돌려보려면 --allow-local-db 를 준다.')
        return 2

    started = time.monotonic()
    summary = run(dry_run=args.dry_run, delay=args.delay)
    elapsed = time.monotonic() - started
    logger.info('완료 (%.1f초) %s', elapsed, summary)

    # 감시가 있는데 하나도 수집하지 못했다면 그것도 실패다. 조용히 넘어가면
    # 매시간 초록불을 내면서 알림은 영영 오지 않는다.
    if summary['targets'] and summary['collected'] == 0:
        logger.error('감시 대상 %d건이 있는데 하나도 수집하지 못했다.', summary['targets'])
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
