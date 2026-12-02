"""F020: 계산 결과를 바꾸지 않고 화면·CSV에 필요한 값만 만드는 순수 함수."""


def short_name(name):
    """화면에서만 시연 접두사를 줄이고 원래 상품명은 보존한다."""
    return name.removeprefix('[가상] ')


def item_spec(spec, pid):
    """기존 TEST 카드의 규격 요약만 적용하고 다른 규격은 그대로 보여 준다."""
    parts = spec.split(' · ')
    return ' · '.join((parts[0], parts[-1])) if pid and pid.startswith('TEST-P') and len(parts) == 3 else spec


def describe(plan, store_byid):
    """매장 사전을 명시적으로 받아 현재 구매안의 방문 순서만 표시한다."""
    return ' → '.join(store_byid[key].name for key in plan.route)


def purchase_rows(plan, store_byid, product_byid):
    """행사 적용 결제액을 다시 계산하지 않고 계산 결과 그대로 표로 옮긴다."""
    return [{'매장': store_byid[line.store_id].name, '상품': product_byid[line.product_id].name,
             '규격': product_byid[line.product_id].spec, '받을 수량': line.quantity,
             '단가 (원)': line.unit_price, '적용 행사': line.promotion or '일반 판매',
             '결제액 (원)': line.amount, '근거': line.note} for line in plan.lines]


def grouped_purchase_rows(rows, plan_lines):
    """한 번 만든 표를 매장 ID별로 묶어 매장마다 같은 변환을 반복하지 않는다."""
    grouped = {}
    for row, line in zip(rows, plan_lines):
        grouped.setdefault(line.store_id, []).append(row)
    return grouped


def linked_candidate_products(links):
    """기존 첫 일치 검색과 같은 순서로 후보 ID와 장바구니 상품을 연결한다."""
    linked = {}
    for product_id, candidates in links.items():
        for candidate in candidates:
            linked.setdefault(candidate.id, product_id)
    return linked
