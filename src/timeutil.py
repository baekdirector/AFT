"""한국(KST) 기준 날짜. 서버(Render)는 UTC 라서 date.today() 를 쓰면 한국 새벽 0~9시에 '어제'가 나온다."""
from datetime import date, datetime, timedelta

KST_OFFSET = timedelta(hours=9)   # 한국은 서머타임이 없어 고정 오프셋으로 충분하다


def _utcnow() -> datetime:
    return datetime.utcnow()


def kst_today(now_utc: datetime | None = None) -> date:
    """지금(또는 now_utc, naive UTC)의 한국 날짜."""
    return ((now_utc or _utcnow()) + KST_OFFSET).date()
