# CLAUDE.md — AFT (낚시배 자리 알림) 프로젝트 메모리

> 이 파일은 Claude Code가 세션 시작 시 자동으로 읽는 **상시 규칙**이다. 짧게 유지한다.
> 세부 설계·결정 로그는 `PLAN.md`, 실행 이력·다음 후보 작업은 `HANDOFF_PROMPT.md` 참조.

## 현재 상태 (요약)
"당김→밀기" 전환이 **완료돼 운영 중**이다. 감시 등록 → 외부 cron 서비스
(cron-job.org, 30분 간격)가 Render 앱의 `/api/scrape/run`을 직접 트리거 → Render가
실제로 스크래핑 → 스냅샷 비교 → 변화 시 Web Push 발송. GitHub Actions는 더 이상
이 트리거에 관여하지 않는다(`scrape.yml` 삭제됨 — 아래 "핵심 좌표" 참고).
텔레그램은 **채택하지 않았다**(계획엔 있었으나 Web Push만으로 충분해 보류).
UI는 Claude Design 기반으로 3화면(배 목록/예약현황/빈자리 알림)을 새로 이식했다
(`/`, `/status`, `/watches`), 이후 날씨·관리자·오프라인/500 화면까지 옮겨 **옛 디자인은 끝났다**
(2026-12: `base.html`·`register.html`·`edit_boat.html`·`map.html`·`sea_temp_test.html` 삭제).
`/map`과 `/register`·`/edit/<id>`의 GET은 배 목록(`/`)으로 넘기고, 등록·수정은 배 목록 팝업이
같은 주소로 POST한다.

## 불변 규칙 (어기면 되돌린다)
1. **하네스 우선**: 파서/조석 로직을 바꾸기 전에 그 변형의 fixture(실제 응답) + `*.expected.json` 골든을
   먼저 만든다. **fixture 없이 파싱 코드 변경 금지.**
2. **파싱/IO 분리**: 파서는 `parse(html) -> list[Slot]` 순수 함수. 네트워크는 fetcher로 격리.
3. **기존 보존(스트랭글러)**: 기존 라우트/화면/테스트를 깨지 말 것. 새 경로가 동등함을 테스트로 입증한
   뒤에만 교체한다. 모든 화면은 `base_design.html`을 쓴다. 팝업은 여기 있는
   `aftOpenDialog`(Esc·포커스 가두기/복귀)를 거쳐 만들고, 공개 화면 드롭다운은 `_dropdown.html`을 쓴다.
4. **실패 격리**: 배 한 척 실패, 수집 실패, 발송 실패가 전체를 멈추지 않게 → 격리 후 진행.
5. **작게, 초록불에서만**: 단계마다 `pytest` 통과 후 커밋. 실패 상태로 다음 단계 진행 금지.
   서브에이전트에게 위임한 작업도 **완료 보고를 그대로 믿지 말고 직접 diff·pytest·실제
   렌더로 재검증**한 뒤 커밋한다.
6. **시크릿은 코드에 두지 않는다**: KHOA 키(`KHOA_FISHING_API_KEY`)·VAPID·`SCRAPE_TOKEN`·
   `DATABASE_URL`은 전부 Render 환경변수 + GitHub Secrets로만 관리.
7. **계획 개념을 기존 `src/` 구조에 매핑**: 리포를 재구성하지 말 것.
   `src/services/tide/`(KHOA 낚시지수), `src/services/notify/`(Web Push), `src/scheduler/`(수집
   파이프라인), `src/services/watch_service.py`(감시 등록).

> 규칙은 문맥이 아니라 **테스트로 강제**한다. "완료" 보고 전에 항상 `pytest`로 초록불을 확인한다.

## 핵심 좌표 (헷갈리기 쉬운 지점)
- 예약 파서: `src/services/reservation_checker.py`의 `check_single_boat()`. 배 이름이
  "~호"로 안 끝나거나(예: 팀에프원) 마감 시 잔여석에 정원이 남는 버그를 고쳤다
  (`_is_valid_ship_name`, `avail=0` 강제). 여전히 sunsang24/thefishing 두 플랫폼
  패턴만 정식 지원 — 독립 도메인 배(약 28척) 상당수는 fixture 미확보 상태.
- **수집 트리거는 GitHub Actions가 아니라 외부 cron 서비스(cron-job.org)가 한다**
  (PLAN.md D21). 원래는 GitHub Actions가 `POST /api/scrape/run`을 호출하는
  구조였으나(Actions 러너가 한국 중소 호스팅 다수에 연결이 막히는 문제 때문에
  긁기 자체는 처음부터 Render가 담당 — 이건 안 바뀜), Actions의 `schedule`
  트리거가 실측상 신뢰할 수 없어서(D20) cron-job.org가 30분 간격으로
  `X-Scrape-Token` 헤더를 붙여 이 엔드포인트를 직접 호출하는 방식으로
  바꿨다. `.github/workflows/scrape.yml`은 완전히 삭제됐다 — 수동 실행도
  cron-job.org 대시보드의 실행 버튼을 쓴다. 실제 스크래핑·비교·발송은 여전히
  Render 프로세스 안에서 `scheduler/run_scrape.py`가 수행한다(호출 경로만
  바뀌었을 뿐 실행 위치는 그대로).
- `/status` 라이브 조회(`STATUS_MAX_WORKERS`)는 **4가 최적값**(실측: 24로 올리면
  오히려 느려짐 — 0.1 CPU 인스턴스에서 스레드 경합). 71척 라이브 조회 ≈100초.
  `/api/status/cached`는 저장된 스냅샷을 즉시(≈1초) 돌려준다 — 화면은 캐시 우선
  표시 후 라이브로 배별 교체.
- 조석/낚시지수: `src/services/tide/khoa_fishing.py` — KHOA 바다낚시지수 API
  (`GetFcstFishingApiServicev2`, `gubun=선상`). **오늘부터 +5일만 예보한다**(문서에
  없는 실측 제약). 그 밖 날짜는 오류가 아니라 `available:false`로 응답 — 몇 주 뒤
  예약 날짜 대부분이 이 범위 밖이라는 것을 UI가 담담히 알려야 한다. 이 API는
  N물 숫자가 아니라 소조기/대조기 단위만 준다 — **실제 N물 표시는 이 API와
  무관하게 `src/services/tide/mulddae.py`(음력 계산, 순수 함수)가 담당한다.**
  서해/남해 규칙이 달라서(바다타임 실측 검증, PLAN.md §4b.2) 지역별 lookup
  table 두 개를 쓴다. 예약현황 카드에 표시(`/api/status`, `/api/status/cached`
  의 `mulddae` 필드).
- 감시 상한: `MAX_WATCHES_PER_SUBSCRIBER = 20`(`src/models.py`). 원래 5였고
  "GitHub Actions 무료 분(월 2,000, private repo)"이 근거였는데, 이 리포가
  실제로 public이라 Actions 분 자체는 무제한임을 확인하고 사용자 결정으로
  20으로 올렸다(PLAN.md D16). 더 올리려면 스크래핑 부하(사람수×상한이 매시간
  수집 대상)를 먼저 가늠할 것.
- **Render keep-alive는 GitHub Actions가 아니라 UptimeRobot(외부 무료)이 5분
  간격으로 `/healthz`를 찌른다.** GitHub Actions `schedule`로 10분 간격 핑을
  먼저 시도했는데, 실행 이력을 API로 추적해보니 자동 실행이 1.75~5.5시간
  간격에 그쳐(기대치 10분) 고빈도 폴링엔 못 쓴다고 실측됨(PLAN.md D14→D15).
  `/healthz`는 새벽(00~06 KST)에 503을 주지만 **이걸로는 인스턴스가 잠들지
  않는다** - Render는 15분간 요청이 없어야 재우는데 503도 요청이 도달한
  것이라 타이머가 초기화된다. 실제로 **AFT는 24시간 상시 가동 중**이고(2026-09
  사용량 실측, PLAN.md D22), 새벽 수집도 유지하기로 사용자가 결정했다.
- **⚠️ Render 워크스페이스에 무료 웹 서비스를 절대 추가하지 않는다(PLAN.md D22,
  사용자 지시).** 무료 한도는 워크스페이스 전체 월 750시간인데 AFT 하나가 이미
  30일 달 720h / 31일 달 744h를 쓴다(여유 6h). 서비스가 하나라도 늘면(다른 앱,
  프리뷰 환경, 별도 워커·API 서버, 스테이징 등) 시간이 합산돼 그 달 중순에
  한도를 넘고, **그 달 남은 기간 AFT 전체가 정지**된다. 그래서 어떤 기획이든
  별도 Render 서비스가 필요해 보이면 **착수 전에 이 위험을 사용자에게 먼저
  알리고 진행하지 않는다** - 대안은 (1) 기존 AFT 앱 안에 라우트/블루프린트로
  넣기, (2) Render 밖 호스팅(Firebase Hosting 등), (3) 유료 인스턴스 전환 상의.
- **GitHub Actions `schedule` cron은 "매시간 1회는 안정적"이라던 예전 결론이
  실측으로 뒤집혀서 폐기됐다(PLAN.md D20→D21).** `scrape.yml`을 매시 정각으로
  걸어놨을 때 실제 실행 간격이 2시간50분~8시간33분으로 들쭉날쭉했고, cron을
  5분 간격으로 바꿔도 19분 동안 새 스케줄 실행이 한 번도 안 돌 만큼 GitHub
  Actions가 워크플로 파일의 cron 변경 자체를 반영하는 데도 크게 지연됨을
  확인했다. 이 실측 진단 과정에서 파이프라인/체크 기록 로그 자체의 정확성은
  검증됐다 - 문제는 "기록이 안 된다"가 아니라 "생각보다 뜸하게 기록된다"였다.
  결국 트리거를 cron-job.org로 완전히 옮기고 `scrape.yml` 자체를 삭제했다
  (D21, 위 "수집 트리거" 항목 참고). 배포 확인·버그 재현처럼 즉시 결과가
  필요한 수동 실행은 이제 cron-job.org 대시보드의 실행 버튼을 쓴다.
- **알림 켜기/끄기 토글**: 끄는 것은 `/watches`에서만 한다. 켜는 것은 `/watches`의 버튼이나
  예약현황 배 상세의 "자리 나면 알림 받기"(처음이면 켜기부터 이어서 한다)로 한다.
  끄면 `PushSubscription.unsubscribe()`(브라우저) + `POST
  /api/push/unsubscribe`(`deactivate_all_watches`)로 활성 감시를 전부
  끈다(사용자 결정 - 하드 삭제 아님, remove_watch와 같은 이유).
- **배 목록(`/`)과 예약현황(`/status`)은 모바일 우선으로 새로 만들었다(2026-12, 사용자 승인 시안).**
  첫 화면은 등록된 배 목록이고 자리는 나오지 않는다. 자리는 예약현황에서 날짜와 지역을
  고르고 조회를 눌렀을 때만 각 예약 사이트에 물어본다(주소로 다시 열면 저장된 값을
  "N분 전에 저장된 값"으로만 보여준다).
  - 공개 화면 4개가 같이 쓰는 모양·시트·해안 지도·달력·어종 색·물때 계산은 `_ui_kit.html`(전역 `UI`)에
    있다. 하루 날씨 보기는 `_tide.html`(전역 `Tide`, 날씨 화면과 예약현황의 "이날 날씨"), 푸시 구독은
    `_push.html`(전역 `Push`, 예약현황과 알림 화면)에 한 벌만 둔다.
  - 어종은 예약 사이트가 적은 글에서 `UI.SPECIES` 로 찾아 어종마다 정해 둔 색으로 보여준다. 새 어종은
    거기에만 더한다. 모르는 글은 회색으로 그대로 보여준다.
    물때는 서버 `services/tide/mulddae.py`와 같은 규칙이고 `tests/test_new_screens.py`가 맞춰 본다.
  - 색은 `base_design.html`의 `:root` 한 곳에만 둔다. 파랑은 누르는 것과 자리 수, 빨강은
    3자리 이하와 휴일·오류에만 쓴다. 남해는 청록(`--teal`)으로 서해와 구분한다.
    그라데이션은 화면마다 하나뿐인 요약 띠(`--grad`)에만 쓴다. 장식 이모지, 13px 미만 글자는 쓰지 않는다.
  - 지도는 `img/coast.svg`(Natural Earth 해안선, 퍼블릭 도메인)다. 지도에 자리가 없는 새
    지역은 지도 아래 칩으로 나온다. 새 지역을 지도에 올리려면 `_ui_kit.html`의 좌표에 더한다.
  - 예약현황 결과는 배마다 자리가 정해져 있고 답이 오면 그 줄만 바뀐다. 순서는
    `StatusPageService.region_order`(북→남) + 이름순이며 `/api/status`도 같은 순서로 묻는다.
    상태를 못 읽은 배는 "마감"이 아니라 "확인 불가", 답을 못 받은 배는 "다시 확인"으로 남긴다.
  - 알림을 걸고 끄는 버튼은 배 상세 시트 안에 있다. 전체 목록·시험 발송·알림 끄기는 `/watches`.
- **공개 화면의 이동 메뉴는 `_site_nav.html` 한 곳에 있다**(상단 헤더 `_site_header.html`과 하단
  탭바, 배 목록·예약현황·날씨·알림 4칸). 탭바는 768px 이하에서만, 상단 헤더는 그보다 넓을 때만
  보인다. 화면 아래에 붙는 요소는 `--aft-bottom-bar`를 더해 탭바 위에 띄운다.
- 배포 시각(`build_time`)은 배 목록 제목 아래와 관리자 메뉴 맨 아래에 있다. 최신 배포인지
  확인하는 데 쓰므로 첫 화면에서 빼지 않는다(사용자 요청).
- **체크 기록 로그**(`/watches`)는 `WatchCheckLog`(`src/models.py`) 이력
  테이블로 동작한다 - Snapshot 은 최신 1건만 들고 있어 과거 확인을 복원 못 해서
  따로 뒀다. `run_scrape.collect_one()`이 감시 중인 ship만 골라 기록하고(같은
  배 페이지의 감시 안 하는 다른 선박은 안 남김), `run_pipeline()`이 매 실행마다
  2일 초과분을 정리한다(`purge_old_check_logs`, 별도 cron 불필요). 조회는
  `GET /api/watches/history`.
- 새 UI 디자인 원본(Claude Design export)은 리포 밖 스크래치패드에 있다 — 재이식이
  필요하면 사용자에게 다시 export를 요청해야 한다(리포에 커밋된 원본 없음).
- 이 환경(Windows Git-Bash)에서 `lsof`가 포트 점유 프로세스를 못 찾는다. 로컬 서버
  재기동 전엔 `ps aux | grep python`으로 PID를 직접 찾아 `kill -9`할 것 — 안 그러면
  옛 프로세스가 계속 응답해서 "확인했는데 반영이 안 됐다"는 착각을 하게 된다(실제로
  겪음).
- 로컬 서버가 `debug=False`(기본값)로 뜨면 Flask/Jinja의 `TEMPLATES_AUTO_RELOAD`가
  꺼져 있어, `.html` 템플릿을 고쳐도 **서버를 껐다 켜지 않으면 컴파일 캐시가 그대로
  쓰인다** — 파일은 바뀌었는데 브라우저/Playwright 결과는 예전 그대로 나와서 "고쳤는데
  왜 반영이 안 되지"라는 혼란을 겪었다(실제로 겪음, 몇 차례의 프런트 버그 재현·검증이
  이걸 몰라서 잘못된 결론을 낼 뻔했다). **status.html 등 템플릿을 수정한 뒤 로컬에서
  다시 확인할 때는 매번 서버를 재시작**할 것 — `curl`로 응답 본문에 방금 넣은 새
  클래스명/변수명이 실제로 포함되는지 먼저 확인하고 나서 Playwright 등으로 검증하면
  안전하다.
- **SQLite 로컬 DB 경로가 앱을 어떻게 import 했는지에 따라 갈린다** - `wsgi.py`는
  `from src.app import create_app`로 앱을 패키지 하위 모듈(`src.app`)로 불러오는데,
  Flask의 `auto_find_instance_path()`가 이걸 패키지로 인식해서 `instance_path`를
  `<repo root>/instance`(리포 루트)로 잡는다. 반면 디버그용으로 흔히 쓰는
  `sys.path.insert(0,'src'); import app; create_app()` 방식은 `app.py`를 최상위
  단일 모듈로 불러오는 것이라 `instance_path`가 `src/instance`(한 단계 더 안쪽)로
  달라진다 - **실제 운영/로컬 서버(`flask run`, wsgi.py)는 항상 `<repo
  root>/instance/boats.db`를 쓰지만, 즉석 디버그 스크립트를 `import app`처럼
  짜면 완전히 다른 `src/instance/boats.db`(존재한다면 과거 세션이 남긴 것)를
  보게 된다.** 실제로 겪음: 등록이 성공했는데 방금 만든 행이 DB에 없어보여서
  한참 헤맸다 - 원인은 회귀가 아니라 디버그 스크립트가 엉뚱한 sqlite 파일을 읽고
  있었던 것. **DB를 직접 열어 확인하는 즉석 스크립트를 짤 때는 반드시
  `from src.app import create_app`로 앱을 불러와서(= wsgi.py와 동일한 import
  경로) `app.config['SQLALCHEMY_DATABASE_URI']`가 실제 서버와 같은 경로를
  가리키는지 먼저 확인할 것.**

## 응답 언어 (사용자 지시, 최우선 기본 규칙)
- **모든 답변은 반드시 한글로 한다.** 설명·진행 상황 한 줄·질문·요약·설계 제안·작업 결과 보고까지
  사용자에게 보이는 모든 텍스트가 대상이다. 코드·명령어·파일 경로·고유 명칭만 원문 그대로 둔다.
- 긴 작업 중간이나 문맥 요약(compaction) 직후에 영어로 답했다가 여러 번 지적받았다 — 특히
  도구 호출 사이의 짧은 진행 문장과 긴 보고서를 쓸 때 영어로 미끄러지지 않도록 매번 확인한다.

## 화면 기본 규칙 (사용자 지시, 모든 화면에 적용)
- **드롭다운**: 브라우저 기본 드롭다운(`<select>` 포함 - 펼치면 OS 목록이 뜬다)을 쓰지 않고
  화면 look & feel에 맞춘 커스텀 드롭다운(버튼 + 팝오버 목록)을 쓴다.
- **달력**: 브라우저 기본 date 입력 대신 기존 달력 컴포넌트(`date-btn` + `cal-popover`,
  예약현황·날씨 화면)를 재사용한다.
- **서버 대기**: 백엔드 조회·저장을 기다리는 동안에는 반드시 스피너를 보여 준다
  (목록 로딩 영역 / 버튼 안 스피너 / 검색 목록 안 스피너).
- 알림·확인·입력 팝업은 브라우저 기본 다이얼로그 대신 `showToast`/`showConfirm`/`showPrompt`.

## 명령어
- 테스트: `pytest`
- 로컬 서버: `FLASK_APP=wsgi.py PYTHONPATH=src python -m flask run` (`python app.py`는
  `create_app()`만 만들고 `.run()`을 안 불러서 서버가 안 뜬다 — 알려진 함정)
- 의존성: `pip install -r requirements.txt`

## 작업 프로토콜
1. 코드 전에 갭 분석/계획을 제시하고 승인받는다. 큰 변경(다중 파일, 아키텍처 판단)은
   플랜 모드로 먼저 정리한다.
2. 작게 커밋, 각 단계 `pytest` 초록불에서만 다음으로.
3. 파괴적 변경(DB 초기화, 강제 push, 시크릿 재발급 등) 전에는 질문한다.
4. **모델 사용 정책(토큰 최적화)**: 정보가 많거나 설계 판단이 필요한 **계획 단계**(갭 분석,
   여러 화면/파일에 걸친 아키텍처 설계, 트레이드오프 검토)는 Opus 5 등 상위 모델을 쓴다.
   설계가 이미 정해진 뒤의 **코딩/구현 단계**(정해진 계획을 따라 파일을 고치고, 테스트를
   쓰고, 반복적인 이식 작업을 하는 것)는 Sonnet 5을 최대한 활용한다. 서브에이전트에게
   위임했다면 결과를 상위 모델이 직접 diff·테스트로 재검증한 뒤 커밋한다.
5. **토큰 사용은 항상 최적화 대상이다(사용자가 두 차례 명시적으로 강조 — 특정
   작업 한 번이 아니라 이 프로젝트에서 일하는 내내 지켜야 하는 기본 태도)**.
   가장 먼저 손댈 지점은 검증/테스트 실행 비용이다. 회귀 테스트 자체는 계속
   철저히 한다("초록불에서만" 원칙은 안 바뀐다) — 아끼는 대상은 테스트가
   아니라 **테스트를 도는 방식과 시각 검증 빈도**다.
   - `pytest` 전체 스위트는 **커밋 직전 딱 1번**만 돈다. 그 전 반복 작업 중에는
     건드린 영역의 테스트 파일만 타겟으로 돌린다(예: `pytest tests/test_admin_port_management.py -q`).
     전체 스위트를 여러 번 돌려서 나오는 동일한 통과 결과를 반복 확인하지 않는다.
   - **admin 전용 변경**(admin 화면·LNB 레이아웃·낚시 기록 `fishing_*`)은 커밋·배포
     전에도 admin/낚시 기록 테스트(`tests/test_admin_*.py`, `tests/test_fishing_*.py`)만
     돌린다(사용자 지시 - 전체 스위트 대부분이 예약 시스템 테스트라 시간 낭비). 공용 부분
     (`src/app.py`, 기존 모델, `base*.html`, 의존성·설정, 예약/스크래핑/알림 코드)을
     건드렸거나 양쪽에 걸친 변경을 배포할 때만 전체 스위트를 1회 돌린다.
   - **Playwright 등 브라우저 서브에이전트 시각 검증은 세션당/기능 묶음당 되도록
     1회로 모아서** 요청한다 — 작은 수정 하나 고칠 때마다 새 에이전트를 또 띄우지
     않는다. 정말 재검증이 필요하면(예: 방금 고친 버그 하나만 확인) 새 에이전트를
     새로 만들지 말고 **직전 에이전트를 `SendMessage`로 이어서** 쓰거나, 그것도
     과하면 `curl`/`getComputedStyle` 같은 가벼운 확인으로 대체할 수 있는지 먼저
     따져본다 — 브라우저 왕복 없이 API 응답이나 HTML 마커만으로 확인 가능한
     것(예: 새 필드가 응답에 들어있는지)은 Playwright를 쓰지 않는다.
   - **백그라운드로 돌린 Bash/Agent 작업은 완료되면 자동으로 알림이 온다 -
     그걸 기다리려고 `ScheduleWakeup`으로 짧은 간격 재기상을 걸지 않는다**(도구
     설명에도 명시돼 있지만 이번 세션에 반복 위반했다 - 매 재기상마다 컨텍스트가
     다시 채워지며 그 자체가 비용이다). 정말 기다릴 게 없으면 그냥 턴을 끝내고
     알림이 올 때까지 기다린다.

## 사람이 제공 (환경변수 — Render)
`DATABASE_URL`(Neon Postgres) · `VAPID_PUBLIC_KEY`/`VAPID_PRIVATE_KEY`/`VAPID_SUBJECT` ·
`KHOA_FISHING_API_KEY` · `SCRAPE_TOKEN`(Render 환경변수. cron-job.org 쪽 cronjob의
`X-Scrape-Token` 헤더에도 같은 값을 사용자가 직접 입력해뒀다 — GitHub Secrets엔
더 이상 필요 없다, D21).
