"""기존 구매계획 후보를 같은 온라인 보행 기준으로 다시 확인한다.

상품·재고 공급자를 호출하지 않는다. 실제 경로 서비스는 호출자가 키가
설정된 경우에만 주입한다. 일부 후보만 확인하면 전체 최적안이라고 표시할
수 없으며, 실패한 경로를 지역 거리 또는 0으로 채우지 않는다.
"""
from dataclasses import dataclass, replace
from math import isfinite

from planner.journey import JourneyPlan
from planner.map_service import RouteError


@dataclass(frozen=True)
class OnlineVerification:
    plans: tuple
    baseline_km: float | None
    legs: dict
    compared_count: int
    total_candidates: int
    failures: tuple[str, ...]
    exact_scope: bool


def _purchase(plan):
    return plan.purchase if isinstance(plan, JourneyPlan) else plan


def _priority(plan, objective):
    purchase = _purchase(plan)
    distance = plan.extra_km if isinstance(plan, JourneyPlan) else purchase.distance_km
    distance = round(distance, 9)
    if objective == 'price':
        order = purchase.total, distance, purchase.count
    elif objective == 'distance':
        order = distance, purchase.total, purchase.count
    else:
        order = purchase.count, purchase.total, distance
    path = plan.path if isinstance(plan, JourneyPlan) else purchase.route
    return (*order, purchase.route, purchase.signature, path)


def _shortlist(plans, limit):
    """세 목적의 대표안부터 포함하고 방문 수별 안·가격순으로 채운다."""
    chosen = []
    seen = set()

    def add(index):
        if index not in seen and len(chosen) < limit:
            chosen.append(index)
            seen.add(index)

    for objective in ('price', 'distance', 'stores'):
        add(min(range(len(plans)), key=lambda i: _priority(plans[i], objective)))
    for count in sorted({_purchase(plan).count for plan in plans}):
        matching = (i for i, plan in enumerate(plans) if _purchase(plan).count == count)
        add(min(matching, key=lambda i: _priority(plans[i], 'price')))
    for index in sorted(range(len(plans)), key=lambda i: _priority(plans[i], 'price')):
        add(index)
        if len(chosen) >= limit:
            break
    return tuple(chosen)


def _valid_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0


def _check_leg(leg, start, end):
    if not _valid_number(leg.distance_km):
        raise RouteError('경로의 거리를 확인할 수 없습니다.')
    if leg.duration_seconds is not None and not _valid_number(leg.duration_seconds):
        raise RouteError('경로의 시간을 확인할 수 없습니다.')
    if not isinstance(leg.points, (list, tuple)) or not leg.points:
        raise RouteError('경로의 좌표를 확인할 수 없습니다.')
    for point in leg.points:
        if (not isinstance(point, (list, tuple)) or len(point) != 2
                or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not isfinite(v) for v in point)
                or not -90 <= point[0] <= 90 or not -180 <= point[1] <= 180):
            raise RouteError('경로의 좌표를 확인할 수 없습니다.')
    if start != end and (leg.distance_km == 0 or len(leg.points) < 2):
        raise RouteError('두 지점의 보행 경로를 확인할 수 없습니다.')


def _valid_journey_path(candidate, journey):
    anchors = tuple(point.key for point in journey.points)
    path = candidate.path
    if not anchors or not path or path[0] != anchors[0] or path[-1] != anchors[-1]:
        return False
    anchor_set = set(anchors)
    if tuple(key for key in path if key in anchor_set) != anchors:
        return False
    stores = []
    gap = 0
    for key in path[1:]:
        if key in anchor_set:
            gap += 1
        else:
            if gap not in journey.allowed_gaps or key in stores:
                return False
            stores.append(key)
    return tuple(stores) == candidate.purchase.route


def verify_online(plans, coordinates, settings, client, journey=None, max_candidates=12):
    """거리만 다시 계산하며 상품 배분·수량·행사·가격은 그대로 보존한다.

    compared_count는 전체 경로를 정상 측정한 후보 수다. 측정 후 거리 상한을
    넘어 제외한 안도 포함한다. exact_scope는 모든 입력 후보를 측정했는지이며
    실제 세상의 모든 점포·경로에 대한 최적성이나 재고 신뢰도를 뜻하지 않는다.
    실패 메시지에는 외부 예외 본문·인증정보·응답 원문을 넣지 않는다.
    """
    if type(max_candidates) is not int or max_candidates < 1:
        raise ValueError('온라인 비교 후보 수는 1 이상의 정수로 설정해 주세요.')
    plans = tuple(plans)
    if not plans:
        return OnlineVerification((), None, {}, 0, 0, (), True)
    if any(isinstance(plan, JourneyPlan) != (journey is not None) for plan in plans):
        raise ValueError('구매계획과 여정 설정의 종류가 일치하지 않습니다.')
    verified = []
    legs = {}
    coordinate_legs = {}
    failures = []
    compared = 0
    baseline = None

    def measure(a, b):
        key = a, b
        if key in legs:
            return legs[key]
        try:
            start, end = tuple(coordinates[a]), tuple(coordinates[b])
            coordinate_key = start, end
            if coordinate_key in coordinate_legs:
                leg = coordinate_legs[coordinate_key]
            else:
                leg = client.route(start, end)
                _check_leg(leg, start, end)
                coordinate_legs[coordinate_key] = leg
        except Exception:
            # 이 경계는 외부 클라이언트의 예외도 받는다. 원문은 키/헤더를
            # 포함할 수 있어 정해진 메시지로만 실패를 전파한다.
            raise RouteError('보행 경로를 확인하지 못했습니다.') from None
        legs[key] = leg
        return leg

    if journey is not None:
        anchors = tuple(point.key for point in journey.points)
        try:
            baseline = sum(measure(a, b).distance_km for a, b in zip(anchors, anchors[1:]))
        except RouteError:
            return OnlineVerification((), None, legs, 0, len(plans),
                                      ('원래 여정의 보행 경로를 확인하지 못해 같은 기준으로 비교할 수 없습니다.',), False)

    for index in _shortlist(plans, max_candidates):
        original = plans[index]
        purchase = _purchase(original)
        if journey is not None and not _valid_journey_path(original, journey):
            failures.append(f'후보 {index + 1}의 경유지 순서·구매 구간을 확인할 수 없어 제외했습니다.')
            continue
        order = (original.path if journey is not None else
                 ('@origin',) + purchase.route + (('@origin',) if settings.return_home else ()))
        try:
            distance = sum(measure(a, b).distance_km for a, b in zip(order, order[1:]))
        except RouteError:
            failures.append(f'후보 {index + 1}의 전체 보행 경로를 확인하지 못해 제외했습니다.')
            continue
        extra = distance - baseline if baseline is not None else distance
        if extra < -1e-9:
            failures.append(f'후보 {index + 1}은 기준 경로와 거리 조건이 맞지 않아 제외했습니다.')
            continue
        extra = max(0.0, extra)
        compared += 1
        if distance > settings.route_limit_km + 1e-9:
            failures.append(f'후보 {index + 1}은 전체 이동거리 상한을 넘어 제외했습니다.')
            continue
        if journey is not None and extra > journey.max_extra_km + 1e-9:
            failures.append(f'후보 {index + 1}은 추가 이동거리 한도를 넘어 제외했습니다.')
            continue
        score = purchase.total + extra * settings.distance_weight + (purchase.count - 1) * settings.visit_weight
        updated = replace(purchase, distance_km=distance, score=score)
        verified.append(replace(original, purchase=updated, baseline_km=baseline, extra_km=extra)
                        if journey is not None else updated)
    return OnlineVerification(tuple(verified), baseline, legs, compared, len(plans),
                              tuple(failures), compared == len(plans))
