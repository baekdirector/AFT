// Versioned cache name for easy invalidation
// v3: 파비콘/앱 아이콘 교체(밤바다 배 모티프) - manifest.json 이 precache 대상이라
// 버전을 올려야 설치된 PWA 가 새 아이콘/매니페스트를 받는다.
// v4: 홈 화면 앱 아이콘 배지(숫자) 지원 추가 - 새 로직이 실제로 쓰이려면
// 설치된 기기의 서비스워커가 이 파일로 교체돼야 한다.
// v5: 실측 버그 - PRECACHE_URLS에 없는 same-origin GET(예: /admin,
// /admin/data/access, /admin/data/watch)까지 "정적 자원"으로 오분류해
// 캐시 우선으로 서빙하고 있었다. 그 URL을 처음 연 순간의 응답이 캐시에
// 영원히 박혀서, 이후 재방문(같은 브라우저 탭·프로필)해도 항상 그 옛
// 데이터만 보였다 - 시크릿 창은 캐시가 비어있어 매번 최신으로 보였던
// 것뿐이다(사용자가 직접 비교해서 확인함). fetch 핸들러를 다시 짜서
// 이 문제를 근본적으로 막는다.
// v6: v5를 배포한 뒤에도 "서버는 최신인데 화면은 그대로"가 재현됐다 -
// 서버 응답을 직접 확인해 최신 코드임을 검증했으니, 원인은 브라우저가
// 예전 서비스워커를 계속 쓰고 있었던 것이다(브라우저의 자동 업데이트
// 확인 주기가 느긋하다). 버전을 다시 올려 이번 배포가 확실히 새 설치로
// 잡히게 하고, base.html/base_design.html에서 등록 직후+탭 복귀 시
// update()를 명시적으로 불러 다음부터는 반영이 더 빨라지게 했다.
// v7: pushsubscriptionchange 핸들러 추가(실측 버그 - 구독이 조용히
// 회전/무효화돼도 서버에 알릴 방법이 없어 감시가 orphan됐다). 이 핸들러가
// 실제로 등록되려면 설치된 기기의 서비스워커가 이 파일로 교체돼야 한다.
// v8: 개발용 화면 /sea-temp-test 를 없애면서 PRECACHE_URLS 에서도 뺐다. 목록에 404 가
// 하나라도 있으면 addAll 이 통째로 실패해 새 서비스워커가 아예 설치되지 않는다 -
// 화면을 없앨 때는 이 목록도 같이 확인할 것. 오프라인 화면도 새 디자인으로 바뀌었다.
// v9: 배 목록·예약현황 화면을 새로 만들었다. 두 화면이 쓰는 해안 지도(/img/coast.svg)도 미리 받아 둔다.
// v10: 해안 지도 색을 바꾸고 날씨·알림 화면을 새로 만들었다.
// v11: 앱 아이콘을 문어에서 "배 + 초록 체크"로 바꿨다(manifest.json 을 새로 받아야 한다).
const CACHE_VERSION = 'v11';
const PRECACHE = `aft-precache-${CACHE_VERSION}`;
const RUNTIME = `aft-runtime-${CACHE_VERSION}`;

// Core resources to precache (minimal – extend later)
const PRECACHE_URLS = [
  '/',
  '/status',
  '/weather',
  '/offline',
  '/img/coast.svg',
  '/manifest.json'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(PRECACHE).then(cache => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(k => ![PRECACHE, RUNTIME].includes(k)).map(k => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

// Utility: determine if request is a navigation
function isNavigationRequest(request) {
  return request.mode === 'navigate';
}

self.addEventListener('fetch', event => {
  const { request } = event;

  // Skip non-GET
  if (request.method !== 'GET') return;

  // Navigation requests: Network first, fallback to offline page
  if (isNavigationRequest(request)) {
    event.respondWith(
      fetch(request).catch(() => caches.open(PRECACHE).then(c => c.match('/offline')))
    );
    return;
  }

  const url = new URL(request.url);

  // API 응답은 매번 최신이어야 한다(감시 목록/체크 기록/예약현황 등) - 캐시하면
  // "재등록해도 화면이 그대로"인 버그가 난다(폰은 서비스워커가 PC보다 오래
  // 살아있어 캐시가 안 갱신된 채 굳어버린다). 네트워크로만 보낸다.
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) {
    event.respondWith(fetch(request));
    return;
  }

  if (url.origin === self.location.origin) {
    // 캐시 우선은 "오프라인에서도 열리길 바라는 핵심 화면"(PRECACHE_URLS)과
    // 이미지/CSS/JS 같은 진짜 정적 자원에만 쓴다. 그 외 same-origin
    // GET(예: /admin, /admin/data/* - 사람·시점마다
    // 내용이 달라지는 화면과 그 화면이 부르는 비-API fetch)은 네트워크를
    // 먼저 시도하고, 실패(오프라인)했을 때만 예전 캐시로 폴백한다 - "캐시
    // 우선"이 아니라 "네트워크 우선, 실패 시 캐시"라 늘 최신을 보여주면서도
    // 오프라인 대비는 그대로 유지한다.
    const isCoreOfflinePage = PRECACHE_URLS.includes(url.pathname);
    const isStaticAsset = /\.(?:png|jpg|jpeg|gif|svg|ico|webp|css|js|mjs|woff2?|ttf)$/i.test(url.pathname);

    if (isCoreOfflinePage || isStaticAsset) {
      event.respondWith(
        caches.match(request).then(cached => {
          if (cached) return cached;
          return caches.open(RUNTIME).then(cache =>
            fetch(request).then(response => {
              // Only cache successful basic responses
              if (response && response.status === 200 && response.type === 'basic') {
                cache.put(request, response.clone());
              }
              return response;
            })
          );
        })
      );
      return;
    }

    event.respondWith(
      fetch(request).then(response => {
        if (response && response.status === 200 && response.type === 'basic') {
          caches.open(RUNTIME).then(cache => cache.put(request, response.clone()));
        }
        return response;
      }).catch(() => caches.match(request))
    );
    return;
  }

  // Cross-origin (e.g., badatime iframe) – just try network; no cache
  event.respondWith(fetch(request));
});

// ---------------------------------------------------------------------------
// Web Push (Phase C)
// 여기가 없으면 서버가 푸시를 보내도 브라우저가 아무것도 하지 않는다.
// ---------------------------------------------------------------------------

self.addEventListener('push', event => {
  // 페이로드가 없거나 깨져도 알림은 띄운다. 조용히 삼키면 원인을 알 수 없다.
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: '낚시배 알림', body: event.data ? event.data.text() : '' };
  }

  const title = data.title || '낚시배 알림';
  const options = {
    body: data.body || '',
    // 예전엔 icon 과 badge 둘 다 앱 아이덴티티용 큰 "AFT" 정사각 로고를
    // 그대로 썼다 - Windows/Chrome 토스트에서 88px로 커져 본문 폭을 절반
    // 잡아먹었다("푸시 알림 디자인" 스펙 D절). 알림 전용 아이콘(초록 종)과
    // 안드로이드 상태바용 단색 실루엣 배지를 따로 둔다.
    icon: '/img/icons/notify-bell-192.png',
    badge: '/img/icons/badge-anchor-96.png',
    // 같은 배·날짜의 알림이 여러 개 쌓이지 않고 갱신되도록 tag 를 준다
    tag: data.tag || 'aft-notify',
    renotify: true,
    requireInteraction: false,
    data: {
      url: data.url || '/status',
      boatId: data.boatId ?? null,
      shipName: data.shipName || null,
      targetDate: data.targetDate || null,
    },
  };
  // 실제 감시 전환 알림만 액션 버튼을 준다(테스트 알림은 실제 배/URL이 없어 생략).
  if (Array.isArray(data.actions) && data.actions.length) options.actions = data.actions;

  event.waitUntil(
    self.registration.showNotification(title, options).then(updateAppBadge)
  );
});

// 홈 화면 아이콘 배지 - 설치된 PWA 아이콘 우상단에 숫자로 "쌓인 알림 수"를
// 보여준다(사용자 요구). 별도 카운터를 직접 관리하지 않고 지금 화면에
// 떠 있는(아직 클릭/스와이프로 안 지워진) 알림 개수를 그대로 쓴다 -
// getNotifications()가 실제 트레이 상태를 물어보는 것이라 카운터가 따로
// 어긋날 일이 없다. Badging API(setAppBadge/clearAppBadge)는 모든
// 브라우저가 지원하지 않으므로(iOS는 16.4+ 홈 화면 설치 앱만, 데스크톱
// Safari는 아직 없음) 기능 감지 후 실패해도 조용히 넘어간다 - 알림 표시
// 자체는 배지 지원 여부와 무관하게 항상 동작해야 한다.
async function updateAppBadge() {
  if (!('setAppBadge' in navigator)) return;
  try {
    const notifications = await self.registration.getNotifications();
    if (notifications.length > 0) {
      await navigator.setAppBadge(notifications.length);
    } else {
      await navigator.clearAppBadge();
    }
  } catch (e) {
    // 배지 갱신 실패는 무시한다 - 알림 자체엔 영향 없다.
  }
}

self.addEventListener('notificationclick', event => {
  const info = event.notification.data || {};
  const action = event.action;   // '' = 본문 클릭, 그 외 = 액션 버튼
  event.notification.close();
  event.waitUntil(updateAppBadge());

  if (action === 'mute') {
    event.waitUntil(muteFromNotification(info));
    return;
  }

  const target = info.url || '/status';

  // 이미 열려 있는 탭이 있으면 그 탭을 쓴다. 누를 때마다 새 창이 뜨면 성가시다.
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(windowClients => {
      for (const client of windowClients) {
        if (client.url === target && 'focus' in client) return client.focus();
      }
      if (clients.openWindow) return clients.openWindow(target);
    })
  );
});

// 알림을 클릭하지 않고 스와이프 등으로 그냥 지운 경우 - 지원하는 브라우저
// (주로 데스크톱 Chrome)에서만 온다. 지원 안 하는 곳은 notificationclick이나
// 다음 push 때 어차피 다시 맞춰진다.
self.addEventListener('notificationclose', event => {
  event.waitUntil(updateAppBadge());
});

// 알림의 "알림 끄기" 버튼 - 이 배 하나(그 알림이 가리키는 boat/ship/date)의
// 감시만 해제한다. 이 서비스워커가 곧 그 구독자이므로 자기 구독 endpoint 를
// 다시 물어봐서(이미 로그인/토큰 없이 endpoint 자체가 신원이다) DELETE
// /api/watches 를 그대로 호출한다 - 새 API를 만들지 않는다.
async function muteFromNotification(info) {
  if (!info.boatId || !info.shipName || !info.targetDate) return;
  try {
    const sub = await self.registration.pushManager.getSubscription();
    if (!sub) return;
    await fetch('/api/watches', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        endpoint: sub.endpoint,
        boat_id: info.boatId,
        ship_name: info.shipName,
        target_date: info.targetDate,
      }),
    });
  } catch (e) {
    // 조용히 실패 - 이 배는 /watches 화면에서 직접 끌 수 있다.
  }
}

// ---------------------------------------------------------------------------
// 구독 회전(pushsubscriptionchange) - 실측 버그 수정
//
// 브라우저는 알림 권한 재설정, 앱 데이터 초기화, 푸시 서비스(FCM 등) 쪽
// 토큰 만료 같은 이유로 서버 모르게 조용히 기존 구독을 무효화할 수 있다.
// 이 핸들러가 없으면 그 사실을 서버에 전혀 알릴 방법이 없다 - 사용자가
// 페이지를 다시 열어야 비로소 getSubscription()이 null을 돌려줘서 "알림
// 꺼짐"으로 보이는데, 그 사이 서버는 예전 구독을 여전히 활성으로 알고
// 있어 관리자 콘솔엔 감시가 그대로 남아있는 것처럼 보였다(실측: 어드민엔
// 17건이 활성인데 정작 그 기기 화면은 "웹 푸시 알림 꺼짐" + 감시 없음).
//
// 이 이벤트는 페이지가 안 열려 있어도 서비스워커가 살아있는 동안 발생할 수
// 있어서, 여기서 곧바로 재구독하고 서버에 새 endpoint를 알려야 한다.
self.addEventListener('pushsubscriptionchange', event => {
  event.waitUntil(handlePushSubscriptionChange(event));
});

// status.html/watches.html의 같은 이름 함수와 동일한 IndexedDB 스키마를
// 공유한다(페이지 스크립트가 최초 구독 시 이미 만들어뒀을 device_id를
// 여기서는 새로 만들지 않고 읽기만 한다 - 이 기기에서 한 번도 페이지를
// 연 적이 없다면 device_id가 없어 마이그레이션 자체가 불가능하다).
function aftIdbOpen() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('aft-device', 1);
    req.onupgradeneeded = () => req.result.createObjectStore('kv');
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function aftGetDeviceId() {
  try {
    const db = await aftIdbOpen();
    return await new Promise(resolve => {
      const req = db.transaction('kv', 'readonly').objectStore('kv').get('device_id');
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => resolve(null);
    });
  } catch (e) {
    return null;
  }
}

function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - base64String.length % 4) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
}

async function handlePushSubscriptionChange(event) {
  try {
    const deviceId = await aftGetDeviceId();
    if (!deviceId) return;   // 이 기기에서 페이지를 연 적이 없다 - 알아볼 방법이 없다.

    let newSub = event.newSubscription;
    if (!newSub) {
      // 브라우저가 자동으로 재구독해주지 않았다면 직접 한다. 예전 구독의
      // applicationServerKey를 재사용하는 대신 서버에서 다시 받는다 - 항상
      // 최신 VAPID 공개키를 쓰게 되고, oldSubscription.options 지원 여부에
      // 기대지 않아도 된다.
      const info = await (await fetch('/api/push/public-key')).json();
      if (!info.configured) return;
      newSub = await self.registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(info.public_key)
      });
    }

    await fetch('/api/push/subscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...newSub.toJSON(), device_id: deviceId })
    });
  } catch (e) {
    // 조용히 실패해도 어쩔 수 없다 - 다음에 사용자가 페이지를 직접 열면
    // 그때 다시 시도할 기회가 있다(단, endpoint가 이미 완전히 죽어버렸다면
    // 그마저도 늦을 수 있다 - 알려진 한계).
  }
}
