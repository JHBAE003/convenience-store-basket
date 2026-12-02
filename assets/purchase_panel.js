// Session-only purchase memo. No network, browser storage, or credentials.
const purchasePanels = new WeakMap();
let purchaseInstanceSequence = 0;

function purchaseElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = String(text);
  return element;
}

function purchaseMoney(value) {
  return new Intl.NumberFormat('ko-KR', {maximumFractionDigits: 0}).format(value) + '원';
}

function purchaseIds(payload) {
  return payload.stores.flatMap(store => store.items.map(item => item.id));
}

function purchaseEmit(state, type, values = {}) {
  if (state.disposed) return;
  const seq = ++state.sequence;
  const event = {event_id: state.client + ':' + seq, client_id: state.client, seq,
    plan_id: state.payload.plan_id, type, ...values};
  event.checked_ids = purchaseIds(state.payload).filter(id => state.checked.has(id));
  if (type === 'select_store') {
    state.selectionIntent = {store_id: values.store_id, event_id: event.event_id, seq,
      base_event: state.serverSelectionEvent, base_revision: state.serverSelectionRevision};
  }
  if (state.selectionIntent) event.selection_intent = {...state.selectionIntent};
  state.pending = event;
  purchaseRefresh(state);
  state.setStateValue('purchase_event', event);
}

function purchaseRefresh(state) {
  let quantity = 0;
  state.payload.stores.forEach(store => {
    const view = state.stores.get(store.id);
    const selected = store.id === state.selected;
    view.details.className = 'basket-purchase-store' + (selected ? ' is-selected' : '');
    view.mapButton.setAttribute('aria-pressed', String(selected));
    let count = 0;
    store.items.forEach(item => {
      const row = state.items.get(item.id);
      const checked = state.checked.has(item.id);
      if (row.input.checked !== checked) row.input.checked = checked;
      row.label.className = 'basket-purchase-item' + (checked ? ' is-checked' : '');
      if (checked) { count++;quantity += item.quantity; }
    });
    view.count.textContent = count + '/' + store.items.length + '항목 완료';
  });
  state.progress.textContent = '완료 ' + state.checked.size + '/' + state.payload.item_count +
    '항목 · ' + quantity + '/' + state.payload.quantity + '개';
  state.clearButton.disabled = state.checked.size === 0;
}

function purchaseBuild(state) {
  const root = state.root;
  root.replaceChildren();
  const top = purchaseElement('div', 'basket-purchase-top');
  const totals = purchaseElement('div', 'basket-purchase-totals');
  totals.appendChild(purchaseElement('strong', '', '구매 계획 ' + purchaseMoney(state.payload.total)));
  state.progress = purchaseElement('p', 'basket-purchase-progress');
  state.progress.setAttribute('aria-live', 'polite');
  totals.appendChild(state.progress);
  top.appendChild(totals);
  state.clearButton = purchaseElement('button', 'basket-purchase-clear', '체크 초기화');
  state.clearButton.type = 'button';
  state.clearButton.onclick = () => {
    state.checked.clear();
    purchaseEmit(state, 'clear');
  };
  top.appendChild(state.clearButton);
  root.appendChild(top);
  root.appendChild(purchaseElement('p', 'basket-purchase-help',
    '구매한 항목을 체크하세요. 매장을 고르면 지도에서도 같은 매장을 확인할 수 있습니다.'));
  state.stores = new Map();state.items = new Map();
  if (!state.payload.stores.length) root.appendChild(purchaseElement('p', '', '표시할 구매 항목이 없습니다.'));
  state.payload.stores.forEach(store => {
    const details = purchaseElement('details', 'basket-purchase-store');
    details.open = true;
    const summary = purchaseElement('summary', 'basket-purchase-store-heading');
    summary.appendChild(purchaseElement('span', 'basket-purchase-store-name', store.visit_order + '. ' + store.name));
    summary.appendChild(purchaseElement('strong', 'basket-purchase-store-total', purchaseMoney(store.total)));
    details.appendChild(summary);
    const body = purchaseElement('div', 'basket-purchase-store-body');
    const tools = purchaseElement('div', 'basket-purchase-store-tools');
    const count = purchaseElement('span', 'basket-purchase-store-count');
    tools.appendChild(count);
    const mapButton = purchaseElement('button', 'basket-purchase-map-button', '지도에서 보기');
    mapButton.type = 'button';
    mapButton.setAttribute('aria-label', store.name + ' 지도에서 보기');
    mapButton.onclick = () => {
      state.selected = store.id;
      details.open = true;
      purchaseEmit(state, 'select_store', {store_id: store.id});
    };
    tools.appendChild(mapButton);body.appendChild(tools);
    const list = purchaseElement('ul', 'basket-purchase-items');
    store.items.forEach(item => {
      const entry = purchaseElement('li', '');
      const label = purchaseElement('label', 'basket-purchase-item');
      const input = purchaseElement('input', 'basket-purchase-checkbox');
      input.type = 'checkbox';
      input.setAttribute('aria-label', item.name + ' ' + item.quantity + '개 구매 완료');
      input.onchange = () => {
        if (input.checked) state.checked.add(item.id); else state.checked.delete(item.id);
        purchaseEmit(state, 'check', {item_id: item.id, checked: input.checked});
      };
      label.appendChild(input);
      const text = purchaseElement('span', 'basket-purchase-item-text');
      text.appendChild(purchaseElement('strong', 'basket-purchase-item-name', item.name));
      if (item.spec) text.appendChild(purchaseElement('span', 'basket-purchase-item-spec', item.spec));
      text.appendChild(purchaseElement('span', 'basket-purchase-item-facts',
        item.quantity + '개 · ' + (item.promotion || '일반 판매')));
      label.appendChild(text);
      label.appendChild(purchaseElement('strong', 'basket-purchase-item-amount', purchaseMoney(item.amount)));
      entry.appendChild(label);list.appendChild(entry);
      state.items.set(item.id, {input, label});
    });
    body.appendChild(list);details.appendChild(body);root.appendChild(details);
    state.stores.set(store.id, {details, count, mapButton});
  });
}

function purchaseDispose(state) {
  if (!state || state.disposed) return;
  state.disposed = true;
  state.clearButton.onclick = null;
  state.stores.forEach(view => { view.mapButton.onclick = null; });
  state.items.forEach(view => { view.input.onchange = null; });
  state.root.replaceChildren();
}

export default function (component) {
  const {parentElement, data, setStateValue} = component;
  const root = parentElement.querySelector('.basket-purchase-panel');
  if (!root) return;
  const payload = data?.payload;
  if (!payload || typeof payload.plan_id !== 'string' || !Array.isArray(payload.stores)) {
    const old = purchasePanels.get(parentElement);
    if (old) purchaseDispose(old);
    purchasePanels.delete(parentElement);
    root.textContent = '구매 목록을 불러오지 못했습니다.';
    return;
  }
  let state = purchasePanels.get(parentElement);
  if (state && (state.root !== root || state.payload.plan_id !== payload.plan_id)) {
    purchaseDispose(state);purchasePanels.delete(parentElement);state = null;
  }
  const incoming = data.state?.plan_id === payload.plan_id ? data.state : {};
  const initial = !state;
  if (!state) {
    state = {root, payload, checked: new Set(), selected: '', disposed: false, pending: null,
      client: String(Date.now()) + '-' + (++purchaseInstanceSequence), sequence: 0,
      selectionIntent: null, serverSelectionEvent: '', serverSelectionRevision: 0};
    purchasePanels.set(parentElement, state);
    purchaseBuild(state);
  }
  state.payload = payload;state.setStateValue = setStateValue;
  const ack = state.pending && Array.isArray(incoming.seen_events) && incoming.seen_events.includes(state.pending.event_id);
  const allowed = new Set(purchaseIds(payload));
  if (!state.pending || ack) {
    state.checked = new Set((Array.isArray(incoming.checked) ? incoming.checked : []).filter(id => allowed.has(id)));
  }
  const oldSelected = state.selected;
  const revision = Number.isSafeInteger(incoming.selection_revision) && incoming.selection_revision >= 0 ? incoming.selection_revision : 0;
  if (revision >= state.serverSelectionRevision) {
    state.serverSelectionRevision = revision;
    state.serverSelectionEvent = incoming.selection_event || '';
    const intent = state.selectionIntent;
    if (intent) {
      const applied = incoming.selection_event === intent.event_id ||
        incoming.selection_client === state.client && incoming.selection_seq >= intent.seq;
      const external = incoming.selection_client !== state.client &&
        (incoming.selection_event || '') !== intent.base_event;
      if (applied || external) state.selectionIntent = null;
    }
    if (!state.selectionIntent) {
      state.selected = payload.stores.some(store => store.id === incoming.selected_store) ? incoming.selected_store : '';
    }
  }
  if (state.selectionIntent) state.selected = state.selectionIntent.store_id;
  const selectionEvent = state.selectionIntent?.event_id || state.serverSelectionEvent;
  const openSelected = state.selected && (oldSelected !== state.selected || state.selectionEvent !== selectionEvent);
  state.selectionEvent = selectionEvent;
  if (openSelected) state.stores.get(state.selected).details.open = true;
  if (ack) state.pending = null;
  purchaseRefresh(state);
  if (!initial && openSelected) {
    const details = state.stores.get(state.selected)?.details;
    if (details && typeof details.scrollIntoView === 'function') {
      details.scrollIntoView({block: 'nearest', behavior: 'auto'});
    }
  }
  return () => {
    purchaseDispose(state);
    if (purchasePanels.get(parentElement) === state) purchasePanels.delete(parentElement);
  };
}
