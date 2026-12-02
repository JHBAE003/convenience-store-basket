"""정해진 여정에 구매 방문을 삽입한다. 재고 조회나 외부 요청은 하지 않는다.

구매 배분은 기존 engine.solve가 맡고, 이 모듈은 각 사용 점포 집합의
방문 순서와 필수 지점 사이의 삽입 위치만 함께 최적화한다.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
from math import isfinite

from planner.engine import Plan, _validate, solve


def _nonnegative_finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0


@dataclass(frozen=True)
class JourneyPoint:
    key: str
    label: str
    lat: float
    lng: float

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key or not isinstance(self.label, str):
            raise ValueError('여정 지점의 식별 ID와 이름을 확인해 주세요.')
        if (any(not isinstance(v, (int, float)) or isinstance(v, bool) or not isfinite(v)
                for v in (self.lat, self.lng)) or not -90 <= self.lat <= 90 or not -180 <= self.lng <= 180):
            raise ValueError('여정 지점의 위도·경도 범위를 확인해 주세요.')

    @property
    def coordinate(self):
        return self.lat, self.lng


@dataclass(frozen=True)
class Journey:
    points: tuple[JourneyPoint, ...]
    allowed_gaps: tuple[int, ...]
    max_extra_km: float = .5

    def __post_init__(self):
        object.__setattr__(self, 'points', tuple(self.points))
        object.__setattr__(self, 'allowed_gaps', tuple(self.allowed_gaps))
        # 출발 + 경유지3 + 목적지 + 선택적 복귀. 같은 좌표의 방문 이벤트도 보존한다.
        if not 2 <= len(self.points) <= 6 or any(not isinstance(p, JourneyPoint) for p in self.points):
            raise ValueError('출발·도착과 경유지를 포함해 여정 지점은 2~6개입니다.')
        if len({p.key for p in self.points}) != len(self.points):
            raise ValueError('여정 지점의 식별 ID가 중복됩니다.')
        if (len(set(self.allowed_gaps)) != len(self.allowed_gaps)
                or any(type(gap) is not int or not 0 <= gap < len(self.points)-1 for gap in self.allowed_gaps)):
            raise ValueError('구매 가능한 이동 구간을 확인해 주세요.')
        if not _nonnegative_finite(self.max_extra_km):
            raise ValueError('추가 이동거리 상한은 유효한 0 이상 값이어야 합니다.')


@dataclass(frozen=True)
class JourneyPlan:
    purchase: Plan
    path: tuple[str, ...]
    baseline_km: float
    extra_km: float


@dataclass(frozen=True)
class JourneyResult:
    plans: tuple[JourneyPlan, ...]
    baseline_km: float
    shortages: dict
    reasons: tuple[str, ...]
    combinations_checked: int


def _matrix(distance_matrix, keys):
    if distance_matrix is None:
        raise ValueError('여정 계산에는 보행 경로 거리 자료가 필요합니다.')
    distances = {}
    for a, b, value in distance_matrix:
        if a not in keys or b not in keys:
            raise ValueError('거리 자료의 지점 식별 ID가 여정·매장과 일치하지 않습니다.')
        if (not isinstance(value, (int, float)) or isinstance(value, bool)
                or not value >= 0):
            raise ValueError('경로 거리는 0 이상이어야 합니다. 연결 불가는 무한대로 표시합니다.')
        if a == b and value != 0:
            raise ValueError('같은 지점 사이의 경로 거리는 0이어야 합니다.')
        if (a, b) in distances:
            raise ValueError('경로 거리 자료에 중복이 있습니다.')
        distances[a, b] = float(value)
    return distances


def _insert_route(store_ids, anchors, allowed_gaps, distance):
    """다음 필수 지점으로 전진하거나 현재 구간에서 미방문 점포를 방문하는 DAG DP."""
    shops = tuple(sorted(store_ids))
    complete = (1 << len(shops))-1
    gaps = frozenset(allowed_gaps)

    @lru_cache(maxsize=None)
    def visit(anchor_index, mask, current):
        if anchor_index == len(anchors)-1:
            return (0.0, ()) if mask == complete else (float('inf'), ())
        options = []
        target = anchors[anchor_index+1]
        edge = distance(current, target)
        if isfinite(edge):
            length, tail = visit(anchor_index+1, mask, target)
            if isfinite(length):
                options.append((edge+length, (target,)+tail))
        if anchor_index in gaps:
            for index, shop in enumerate(shops):
                if mask & (1 << index):
                    continue
                edge = distance(current, shop)
                if not isfinite(edge):
                    continue
                length, tail = visit(anchor_index, mask | (1 << index), shop)
                if isfinite(length):
                    options.append((edge+length, (shop,)+tail))
        return min(options, default=(float('inf'), ()))

    length, path = visit(0, 0, anchors[0])
    return length, (anchors[0],)+path if isfinite(length) else ()


def solve_journey(products, stores, offers, cart, settings, journey, distance_matrix):
    """동일한 보행 거리 자료 안에서 완전 구매안과 여정 삽입을 계산한다.

    점포 후보는 입력된 최대24곳이다. 출발지 반경으로 임의 절단하지 않는다.
    빠진 경로는 연결 불가이며 직선 거리로 대체하지 않는다. 한 번의 여정에서
    실제 구매하는 점포를 최대3곳 방문하며 각 점포의 재고를 중복 사용하지 않는다.
    """
    if not isinstance(journey, Journey):
        raise ValueError('확정된 여정 설정이 필요합니다.')
    # 배분을 위한 임시 Settings가 원래 입력의 잘못된 값까지 가리지 않게 한다.
    # 수량·가격 계산과 같은 검증의 소유자는 기존 엔진 한곳으로 유지한다.
    _validate(products, stores, offers, cart, settings)
    store_ids = {store.id for store in stores}
    anchors = tuple(point.key for point in journey.points)
    if store_ids.intersection(anchors) or '@origin' in store_ids:
        raise ValueError('여정과 매장의 식별 ID가 충돌합니다.')
    distances = _matrix(distance_matrix, store_ids | set(anchors))

    def distance(a, b):
        return 0.0 if a == b else distances.get((a, b), float('inf'))

    baseline = sum(distance(a, b) for a, b in zip(anchors, anchors[1:]))
    # 기존 엔진의 정확한 품목별 배분만 재사용한다. 이 가상0거리는 화면이나
    # 최종 순위에 노출되지 않으며, 실제 여정 거리·제약은 아래에서 적용한다.
    # 기존 Settings 검증을 우회하지 않도록 변경하지 않은 값도 엔진에서 확인한다.
    allocation_settings = replace(settings, origin=journey.points[0].coordinate,
                                  radius_km=40075.0, route_limit_km=40075.0,
                                  return_home=False)
    allocation_keys = ('@origin',)+tuple(sorted(store_ids))
    neutral_matrix = tuple((a, b, 0.0) for a in allocation_keys for b in allocation_keys if a != b)
    allocated = solve(products, stores, offers, cart, allocation_settings, neutral_matrix)
    if not cart:
        return JourneyResult((), baseline, {}, ('상품을 한 개 이상 담아 주세요.',), 0)
    if not isfinite(baseline):
        return JourneyResult((), baseline, allocated.shortages,
                             ('필수 지점 사이의 기본 보행 경로를 찾을 수 없습니다.',),
                             allocated.combinations_checked)
    if not journey.allowed_gaps:
        return JourneyResult((), baseline, allocated.shortages,
                             ('구매 가능한 이동 구간을 한 개 이상 선택해 주세요.',),
                             allocated.combinations_checked)

    plans, disconnected, beyond_extra, beyond_total = [], 0, 0, 0
    for purchase in allocated.plans:
        length, path = _insert_route(purchase.route, anchors, journey.allowed_gaps, distance)
        if not isfinite(length):
            disconnected += 1
            continue
        extra = length-baseline
        if extra < -1e-9:
            raise ValueError('구매 경로가 기준 여정보다 짧습니다. 같은 기준의 최단 경로 거리인지 확인해 주세요.')
        extra = max(0.0, extra)  # 부동소수점 합산 오차만0으로 보정
        if extra > journey.max_extra_km+1e-12:
            beyond_extra += 1
            continue
        if length > settings.route_limit_km+1e-12:
            beyond_total += 1
            continue
        ordered_shops = tuple(key for key in path if key in store_ids)
        if set(ordered_shops) != set(purchase.route) or len(ordered_shops) != len(purchase.route):
            raise ValueError('구매 점포와 방문 경로가 일치하지 않습니다.')
        score = purchase.total+extra*settings.distance_weight+(purchase.count-1)*settings.visit_weight
        routed = replace(purchase, route=ordered_shops, distance_km=length, score=score)
        plans.append(JourneyPlan(routed, path, baseline, extra))
    plans.sort(key=lambda plan: (plan.purchase.total, round(plan.extra_km, 9), plan.purchase.count,
                                plan.purchase.route, plan.purchase.signature, plan.path))
    reasons = []
    if not allocated.plans:
        if not any(store.brand in settings.brands for store in stores):
            reasons.append('선택한 브랜드의 비교 가능한 매장이 없습니다.')
        if any(allocated.shortages.values()):
            reasons.append('확인된 판매 자료로 필요한 전체 수량을 충족할 수 없습니다.')
        reasons.extend(text for text in allocated.reasons if '예산' in text)
        if not reasons:
            reasons.append(f'최대 {settings.max_stores}곳 구매로 전체 수량을 충족하는 안이 없습니다.')
    if disconnected:
        reasons.append(f'구매안 {disconnected}개는 선택 구간에 연결 가능한 보행 경로가 없습니다.')
    if beyond_extra:
        reasons.append(f'구매안 {beyond_extra}개가 허용한 추가 이동거리를 초과합니다.')
    if beyond_total:
        reasons.append(f'구매안 {beyond_total}개가 전체 여정 거리 상한을 초과합니다.')
    return JourneyResult(tuple(plans), baseline, allocated.shortages, tuple(reasons),
                         allocated.combinations_checked)
