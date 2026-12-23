"""
상태 조회 관련 비즈니스 로직 서비스

status() 라우트에서 복잡한 로직을 분리하여 관심사를 명확히 합니다.
"""
from typing import Dict, List, Tuple, Optional
from forms import get_region_choices
from services.holidays import kr_holidays_around


class StatusPageService:
    """상태 조회 페이지 데이터 준비 서비스"""
    #: 화면에 지역을 늘어놓는 순서(북쪽에서 남쪽으로)
    REGION_ORDER = ['인천', '안산', '화성', '평택', '당진', '서산', '태안', '보령', '군산', '격포', '여수', '고흥']
    
    @staticmethod
    def get_date_params_from_request(request) -> Tuple[Optional[int], Optional[int], Optional[int]]:
        """요청에서 연월일 파라미터 추출 및 정수 변환"""
        y_arg = request.args.get("year")
        m_arg = request.args.get("month")
        d_arg = request.args.get("day")
        
        year, month, day = None, None, None
        
        try:
            if y_arg:
                year = int(y_arg)
        except (TypeError, ValueError):
            year = None
        
        try:
            if m_arg:
                month = int(m_arg)
        except (TypeError, ValueError):
            month = None
        
        try:
            if d_arg:
                day = int(d_arg)
        except (TypeError, ValueError):
            day = None
        
        return year, month, day
    
    @staticmethod
    def get_region_names() -> List[str]:
        """예약현황 화면의 지역 목록을 업무 순서로 반환. preferred_order에
        없는 지역(관리자 콘솔 "항구 정보" 탭에서 나중에 새로 추가된 지역)은
        빠지지 않도록 끝에 이어 붙인다 - 안 그러면 새 지역이 이 화면
        지역칩에서 통째로 안 보이는 채로 남는다."""
        return StatusPageService.region_order({label for value, label in get_region_choices() if value})

    @staticmethod
    def region_order(names) -> List[str]:
        """지역 이름들을 화면 순서(북쪽에서 남쪽으로, 새 지역은 끝)로 세운다.
        배 목록·예약현황·실시간 조회가 모두 이 순서를 쓴다."""
        preferred_order = StatusPageService.REGION_ORDER
        return ([name for name in preferred_order if name in names]
                + sorted(set(names) - set(preferred_order)))
    
    @staticmethod
    def get_selected_regions(request) -> List[str]:
        """요청에서 선택된 지역 목록 추출"""
        selected = request.args.getlist("regions")
        return selected if selected else ['전체']
    
    @staticmethod
    def get_selected_boats(request) -> List[str]:
        """요청에서 선택된 배 목록 추출"""
        return request.args.getlist("boats")
    
    @staticmethod
    def build_render_context(
        form,
        entries: List[Dict],
        year: Optional[int] = None,
        month: Optional[int] = None,
        day: Optional[int] = None,
        region_names: Optional[List[str]] = None,
        selected_regions: Optional[List[str]] = None,
        selected_boats: Optional[List[str]] = None,
        region_counts: Optional[Dict] = None,
        total_registered: int = 0,
        region_boats: Optional[Dict] = None
    ) -> Dict:
        """render_template에 전달할 컨텍스트 구성"""
        return {
            'form': form,
            'entries': entries,
            'year': year or "",
            'month': month or "",
            'day': day or "",
            'region_names': region_names or [],
            'selected_regions': selected_regions or ['전체'],
            'selected_boats': selected_boats or [],
            'region_counts': region_counts or {},
            'total_registered': total_registered,
            'region_boats': region_boats or {},
            # 조회 날짜 달력에 공휴일을 빨간색으로 표시하기 위한 데이터 - 오늘 기준
            # 앞뒤 몇 년치를 매 요청마다 새로 계산해 넘긴다(하드코딩 아님 -
            # services/holidays.py 참고, 연도가 바뀌어도 손댈 필요 없다).
            'kr_holidays': kr_holidays_around(),
        }


class DateValidator:
    """날짜 유효성 검증"""
    
    @staticmethod
    def is_complete(year: Optional[int], month: Optional[int], day: Optional[int]) -> bool:
        """연월일이 모두 입력되었는지 확인"""
        return year is not None and month is not None and day is not None
    
    @staticmethod
    def validate(year: int, month: int, day: int) -> Tuple[bool, str]:
        """날짜 유효성 검증
        
        Returns:
            (is_valid, error_message)
        """
        if not (1 <= month <= 12):
            return False, "월은 1~12 사이여야 합니다."
        if not (1 <= day <= 31):
            return False, "일은 1~31 사이여야 합니다."
        if not (2000 <= year <= 2100):
            return False, "연도는 2000~2100 사이여야 합니다."
        return True, ""
