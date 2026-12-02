"""카카오 도보 계약 어댑터. 상품·재고 공급자와는 연결하지 않는다.

키가 있을 때만 호출자가 명시적으로 생성한다. 고정된 경로 API만 사용하며
응답의 거리와 경로선을 한 객체에 보관한다. 원본 자료 시각은 제공되지 않는다.
"""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from threading import RLock
import time

import requests
from legacy_v211.core.services.distance import haversine_km


WALK_URL = 'https://dapi.kakao.com/v2/routing/walk'


class RouteError(ValueError):
    """사용자에게 전달할 수 있는, 인증정보를 포함하지 않는 경로 오류."""


@dataclass(frozen=True)
class RouteLeg:
    distance_km: float
    duration_seconds: float | None
    points: tuple[tuple[float, float], ...]
    received_at: str
    source: str = '카카오 도보'
    original_at: None = None


def _coordinate(point):
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise RouteError('경로 지점의 좌표를 확인해 주세요.')
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not isfinite(v) for v in point):
        raise RouteError('경로 지점의 좌표를 확인해 주세요.')
    lat, lng = point
    if not -90 <= lat <= 90 or not -180 <= lng <= 180:
        raise RouteError('경로 지점의 좌표 범위를 확인해 주세요.')
    return float(lat), float(lng)


def _nonnegative_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or value < 0:
        raise RouteError('보행 경로의 거리·시간 응답을 해석할 수 없습니다.')
    return float(value)


def parse_kakao_route(payload, received_at=None):
    """문서의 [x,y]를 지도용 (위도,경도)로 변환한다.

    단계/구간 접합점은 좌표 반올림 오차 1e-7도(약 1cm)까지만 동일 지점으로
    정규화한다. 그보다 떨어진 구간은 직선으로 잇지 않고 거절한다. 좌표를
    따른 거리 하한이 표기 거리보다 1%+2m 이상 길어도 불일치로 거절한다.
    """
    if not isinstance(payload, dict) or payload.get('status') != 'OK':
        raise RouteError('연결 가능한 보행 경로를 확인하지 못했습니다.')
    try:
        route = payload['route']
        properties = route['properties']
        distance = _nonnegative_number(properties['totalDistance']) / 1000
        duration = _nonnegative_number(properties['totalTime']) if 'totalTime' in properties else None
        legs = route['legs']
        if not isinstance(legs, list) or not legs:
            raise RouteError('보행 경로 좌표가 제공되지 않았습니다.')
        points = []
        for leg in legs:
            steps = leg['steps']
            if not isinstance(steps, list) or not steps:
                raise RouteError('보행 경로 좌표가 일부 누락됐습니다.')
            for step in steps:
                raw = step['path']['points']
                if not isinstance(raw, list) or not raw:
                    raise RouteError('보행 경로 좌표가 일부 누락됐습니다.')
                step_points=[]
                for xy in raw:
                    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
                        raise RouteError('보행 경로 좌표를 해석할 수 없습니다.')
                    step_points.append(_coordinate((xy[1], xy[0])))
                if points:
                    if any(abs(a-b)>1e-7 for a,b in zip(points[-1],step_points[0])):
                        raise RouteError('보행 경로 구간 사이의 좌표가 연결되지 않습니다.')
                    step_points[0]=points[-1]
                for point in step_points:
                    if not points or point != points[-1]:
                        points.append(point)
                    if len(points) > 50000:
                        raise RouteError('보행 경로 좌표가 처리 범위를 넘었습니다.')
        if len(points) < 2 or distance == 0:
            raise RouteError('보행 경로의 거리와 좌표가 충분하지 않습니다.')
        lower_bound=sum(haversine_km(*a,*b) for a,b in zip(points,points[1:]))
        if lower_bound>distance*1.01+.002:
            raise RouteError('보행 경로의 좌표와 표기 거리가 일치하지 않습니다.')
    except (KeyError, TypeError, IndexError):
        raise RouteError('보행 경로 응답의 필수 정보가 누락됐습니다.') from None
    return RouteLeg(distance, duration, tuple(points),
                    received_at or datetime.now(timezone.utc).isoformat())


class KakaoWalkingClient:
    """한 계산 묶음 안에서 방향별 구간을 재사용하는 제한된 클라이언트.

    오류는 저장하지 않고 추가 호출 예산을 소비한다. 응답 캐시는 클라이언트
    인스턴스 안의 짧은 재사용 TTL을 가진 메모리 캐시이며 디스크에 저장하지
    않는다. TTL은 타이머 삭제 보장이 아니다. 다음 요청에서 만료 항목을
    정리하며, 호출자는 계산 종료/해제 시 clear_cache 또는 인스턴스 폐기를 한다.
    """
    def __init__(self, rest_key, session=None, max_calls=30, cache_ttl=30):
        if (not isinstance(rest_key, str) or not rest_key.strip() or len(rest_key) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in rest_key)):
            raise RouteError('카카오 도보 경로용 REST 키 설정이 필요합니다.')
        if type(max_calls) is not int or not 1 <= max_calls <= 1000:
            raise RouteError('경로 조회 예산은 1~1,000회로 설정해 주세요.')
        if not isinstance(cache_ttl, (int, float)) or isinstance(cache_ttl, bool) or not isfinite(cache_ttl) or not 0 <= cache_ttl <= 300:
            raise RouteError('경로 메모리 재사용 시간 설정을 확인해 주세요.')
        self._key = rest_key.strip()
        self._session = session if session is not None else requests.Session()
        self.max_calls = max_calls
        self.cache_ttl = float(cache_ttl)
        self.calls = 0
        self._cache = OrderedDict()
        self._lock = RLock()

    def __repr__(self):
        return f'KakaoWalkingClient(calls={self.calls}, max_calls={self.max_calls})'

    def clear_cache(self):
        with self._lock:
            self._cache.clear()

    def route(self, start, end):
        start, end = _coordinate(start), _coordinate(end)
        if start == end:
            return RouteLeg(0.0, 0.0, (start,), datetime.now(timezone.utc).isoformat(), source='동일 좌표 계산')
        key = (start, end)
        # 같은 인스턴스의 동시 구간 요청도 한 번만 수행한다.
        with self._lock:
            now=time.monotonic()
            for expired in [item for item,(stored,_) in self._cache.items() if now-stored>=self.cache_ttl]:
                del self._cache[expired]
            cached = self._cache.get(key)
            if cached and time.monotonic() - cached[0] < self.cache_ttl:
                self._cache.move_to_end(key)
                return cached[1]
            if cached:
                del self._cache[key]
            if self.calls >= self.max_calls:
                raise RouteError('이번 계산의 보행 경로 조회 한도에 도달했습니다. 확인 범위를 줄이거나 다시 시도해 주세요.')
            self.calls += 1
            try:
                response = self._session.get(
                    WALK_URL,
                    params={'start_x': str(start[1]), 'start_y': str(start[0]),
                            'end_x': str(end[1]), 'end_y': str(end[0]),
                            'route_mode': 'SHORTEST', 'input_coord': 'WGS84', 'output_coord': 'WGS84'},
                    headers={'Authorization': 'KakaoAK ' + self._key,
                             'Accept': 'application/json', 'User-Agent': 'ConvenienceBasket/4.0.0'},
                    timeout=(3.05, 8), allow_redirects=False,
                )
            except requests.RequestException:
                raise RouteError('보행 경로 서비스에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.') from None
            if response.status_code != 200:
                raise RouteError('보행 경로 서비스가 요청을 완료하지 못했습니다. 키·사용량·서비스 상태를 확인해 주세요.')
            content_type = response.headers.get('content-type', '')
            if 'application/json' not in content_type.lower():
                raise RouteError('보행 경로 서비스가 해석할 수 없는 응답을 반환했습니다.')
            if hasattr(response, 'content') and len(response.content) > 2 * 1024 * 1024:
                raise RouteError('보행 경로 응답이 처리 범위를 넘었습니다.')
            try:
                payload = response.json()
            except (ValueError, TypeError):
                raise RouteError('보행 경로 응답을 해석할 수 없습니다.') from None
            result = parse_kakao_route(payload)
            self._cache[key] = (time.monotonic(), result)
            if len(self._cache) > 128:
                self._cache.popitem(last=False)
            return result
