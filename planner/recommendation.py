"""기존 구매 엔진 위에 세 가지 명시적인 순위를 연결한다."""
CRITERIA = ('최소가격', '최단거리', '최소 구매처')


def _key(purchase, distance_km, criterion):
    distance = round(distance_km, 9)
    if criterion == CRITERIA[0]:
        primary = purchase.total, distance, purchase.count
    elif criterion == CRITERIA[1]:
        primary = distance, purchase.total, purchase.count
    else:
        primary = purchase.count, purchase.total, distance
    return *primary, purchase.route, purchase.signature


def normal_winners(result):
    """한곳 불가이면 가능한2·3곳 중 최소 구매처를 찾는다. 기존 엔진은 보존한다."""
    return {criterion: min(result.plans, key=lambda plan: _key(plan, plan.distance_km, criterion),
                           default=None) for criterion in CRITERIA}


def journey_winners(result):
    """경로상 추천의 거리 축은 전체 거리가 아닌 원래 여정 대비 추가 거리다."""
    return {criterion: min(result.plans,
                           key=lambda plan: (*_key(plan.purchase, plan.extra_km, criterion), plan.path),
                           default=None) for criterion in CRITERIA}
