// Inline Streamlit CCv2 renderer. Provider SDKs are fixed, version-pinned URLs.
const instances = new WeakMap();
let leafletPromise = null;
let kakaoPromise = null;
let kakaoKey = null;
let selectionSequence = 0;
const cssPromises = new WeakMap();

function loadScript(src, onLoaded, integrity) {
  return new Promise((resolve,reject) => {
    const script = document.createElement('script');
    let settled = false;
    const finish = (error,value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      script.onload = script.onerror = null;
      if (error) { script.remove();reject(new Error('지도 SDK를 불러오지 못했습니다.')); }
      else resolve(value);
    };
    const timer = setTimeout(() => finish(true),12000);
    script.src = src;
    if (integrity) { script.integrity = integrity;script.crossOrigin = 'anonymous'; }
    script.onload = () => {
      try { onLoaded(value => finish(false,value),() => finish(true)); }
      catch (_) { finish(true); }
    };
    script.onerror = () => finish(true);
    try { document.head.appendChild(script); }
    catch (_) { finish(true); }
  });
}

function loadLeaflet() {
  if (window.L && window.L.version === '1.9.4') return Promise.resolve(window.L);
  if (!leafletPromise) {
    const attempt = loadScript('https://unpkg.com/leaflet@1.9.4/dist/leaflet.js', (resolve,reject) => {
      if (window.L && window.L.version === '1.9.4') resolve(window.L);
      else reject();
    },'sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=').catch(error => {
      if (leafletPromise === attempt) leafletPromise = null;
      throw error;
    });
    leafletPromise = attempt;
  }
  return leafletPromise;
}

function loadLeafletCss(parentElement) {
  const existing = parentElement.querySelector('link[data-basket-leaflet]');
  if (existing && existing.dataset.loaded === 'true') return Promise.resolve();
  if (cssPromises.has(parentElement)) return cssPromises.get(parentElement);
  const attempt = new Promise((resolve, reject) => {
    const link = document.createElement('link');
    let settled = false;
    const finish = error => {
      if (settled) return;
      settled = true;clearTimeout(timer);link.onload = link.onerror = null;
      if (error) { link.remove();reject(new Error('CSS')); }
      else { link.dataset.loaded = 'true';resolve(); }
    };
    const timer = setTimeout(() => finish(true),12000);
    link.rel = 'stylesheet';
    link.dataset.basketLeaflet = 'true';
    link.href = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';
    link.integrity = 'sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=';
    link.crossOrigin = 'anonymous';
    link.onload = () => finish(false);
    link.onerror = () => finish(true);
    try { parentElement.appendChild(link); }
    catch (_) { finish(true); }
  }).catch(error => { cssPromises.delete(parentElement);throw error; });
  cssPromises.set(parentElement,attempt);
  return attempt;
}

function loadKakao(key) {
  if (kakaoKey && kakaoKey !== key) return Promise.reject(new Error('KEY_CHANGED'));
  if (!kakaoPromise) {
    kakaoKey = key;
    const attempt = loadScript('https://dapi.kakao.com/v2/maps/sdk.js?autoload=false&libraries=services&appkey=' + encodeURIComponent(key), (resolve,reject) => {
      if (!window.kakao || !window.kakao.maps || typeof window.kakao.maps.load !== 'function') { reject();return; }
      window.kakao.maps.load(() => {
        if (typeof window.kakao.maps.Map === 'function') resolve(window.kakao.maps);
        else reject();
      });
    }).catch(error => {
      if (kakaoPromise === attempt) { kakaoPromise = null;kakaoKey = null; }
      throw error;
    });
    kakaoPromise = attempt;
  }
  return kakaoPromise;
}

function coordinate(lat, lng) {
  return typeof lat === 'number' && Number.isFinite(lat) && Math.abs(lat) <= 90 &&
    typeof lng === 'number' && Number.isFinite(lng) && Math.abs(lng) <= 180;
}

function emitSelection(state, lat, lng) {
  if (state.disposed || !state.data.selectable || !state.selectionReady || !coordinate(lat, lng)) return;
  if (state.data.active_target) {
    movePoint(state,state.data.active_target,lat,lng,state.data.revision || '');
    return;
  }
  state.setStateValue('selected_point', {lat, lng, selection_id: String(Date.now()) + '-' + (++selectionSequence)});
}

function movePoint(state, key, lat, lng, revision) {
  const point = state.data.points.find(point => point.key === key);
  if (state.disposed || !state.selectionReady || !state.data.selectable || !point ||
      revision !== (state.data.revision || '') || !(state.data.editable_keys || []).includes(key) ||
      point.kind === 'store' || point.kind === 'comparison_store' || !coordinate(lat,lng)) return;
  state.pendingMove = {key,lat,lng};
  state.setStateValue('map_event',{event_id:String(Date.now()) + '-' + (++selectionSequence),
    revision,type:'move',key,lat,lng});
}

function selectStore(state, key, revision) {
  const point = state.data.points.find(point => point.key === key && point.kind === 'store');
  if (state.disposed || !state.map || !point || revision !== (state.data.revision || '')) return;
  const changed = state.localSelected !== key;
  state.localSelected = key;
  paintSelection(state);
  if (changed) state.setStateValue('map_event',{event_id:String(Date.now()) + '-' + (++selectionSequence),
    revision,type:'select_store',key,lat:point.lat,lng:point.lng});
}

function uniquePoints(data) {
  const values = new Map();
  data.points.filter(point => coordinate(point.lat,point.lng)).forEach(point => {
    if (!values.has(point.key)) values.set(point.key,{...point,visits:1});
    else values.get(point.key).visits++;
  });
  return [...values.values()];
}

function purchaseContent(state, point) {
  const content = document.createElement('div');
  const heading = document.createElement('strong');
  heading.textContent = point.label;
  content.appendChild(heading);
  const summary = (state.data.store_summaries || {})[point.key];
  if (summary) {
    const total = document.createElement('p');
    total.textContent = '구매 예정 ' + summary.total.toLocaleString('ko-KR') + '원';
    content.appendChild(total);
    const list = document.createElement('ul');
    summary.items.forEach(item => {
      const row = document.createElement('li');
      row.textContent = item.name + ' · ' + item.quantity + '개 · ' + item.amount.toLocaleString('ko-KR') + '원';
      list.appendChild(row);
    });
    content.appendChild(list);
  }
  return content;
}

function paintSelection(state) {
  (state.markerViews || []).forEach(view => {
    const node = view.marker && typeof view.marker.getElement === 'function' ? view.marker.getElement() : view.node;
    if (!node) return;
    const selected = view.point.key === state.localSelected && view.point.kind === 'store';
    if (node.classList) node.classList.toggle('is-selected',selected);
    else if (view.node) node.className = view.baseClass + (selected ? ' is-selected' : '');
    if (view.point.kind === 'store') {
      node.setAttribute('aria-label',view.point.label + ' 구매 목록 보기');
      node.setAttribute('aria-pressed',String(selected));
    }
  });
  if (state.detailElement) {
    state.detailElement.replaceChildren();
    const point = state.data.points.find(point => point.key === state.localSelected && point.kind === 'store');
    if (point) state.detailElement.appendChild(purchaseContent(state,point));
  }
  if (state.tools) state.tools.refresh();
}

function clearOverlays(state) {
  state.overlayGeneration = (state.overlayGeneration || 0) + 1;
  (state.overlayCleanups || []).forEach(cleanup => cleanup());
  state.overlayCleanups = [];
  state.markerViews = [];
  if (state.provider === 'openstreetmap') {
    if (state.overlays && typeof state.overlays.clearLayers === 'function') state.overlays.clearLayers();
  }
  else {state.overlays.forEach(overlay => overlay.setMap(null));state.overlays = [];}
}

function pathStyle(path) {
  const baseline = path.kind === 'baseline', comparison = path.kind === 'comparison', approach = path.kind === 'approach';
  return {color:baseline ? '#64748b' : comparison ? '#9a5b00' : '#2457d6',
    weight:baseline ? 5 : comparison ? 5 : approach ? 3 : 6,
    opacity:baseline ? .62 : comparison ? .85 : .92,
    dash:baseline ? '6 7' : comparison ? '11 6' : approach ? '3 7' : null};
}

function status(state, code, text) {
  state.statusCode = code;
  state.statusText = text;
  state.statusElement.replaceChildren();
  const message = document.createElement('span');
  message.textContent = text;
  state.statusElement.appendChild(message);
  if (state.data.selectable && state.map) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = '지도 중심 선택';
    button.className = 'basket-map-action';
    button.disabled = !state.selectionReady;
    button.onclick = () => {
      const center = state.map.getCenter();
      emitSelection(state, state.provider === 'kakao' ? center.getLat() : center.lat,
                           state.provider === 'kakao' ? center.getLng() : center.lng);
    };
    state.statusElement.appendChild(button);
  }
  if (state.failed) {
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = '지도 다시 불러오기';
    retry.className = 'basket-map-action';
    retry.onclick = () => {
      clearMap(state);
      state.failed = false;
      initialize(state);
    };
    state.statusElement.appendChild(retry);
  }
  if (state.lastEmittedStatus !== code) {
    state.lastEmittedStatus = code;
    state.setStateValue('map_status', code);
  }
  if (state.tools) state.tools.refresh();
}

function allCoordinates(data) {
  const values = data.points.map(p => [p.lat, p.lng]);
  data.paths.forEach(path => path.points.forEach(point => values.push(point)));
  return values.filter(point => coordinate(point[0], point[1]));
}

function refresh(state) {
  const data = state.data;
  if (state.revision !== (data.revision || '') || state.receivedSelected !== (data.selected_key || '')) {
    state.localSelected = data.selected_key || '';
    state.receivedSelected = data.selected_key || '';
  }
  state.revision = data.revision || '';
  const signature = JSON.stringify([data.points,data.paths,data.editable_keys,data.active_target,data.revision,data.store_summaries]);
  if (!state.map) return;
  if (state.signature === signature) {paintSelection(state);return;}
  const points = uniquePoints(data);
  const boundsPoints = allCoordinates(data);
  const geometry = JSON.stringify([data.points.map(p=>[p.key,p.lat,p.lng,p.kind]),data.paths]);
  const acknowledgedMove = state.pendingMove && points.some(point => point.key === state.pendingMove.key &&
    Math.abs(point.lat-state.pendingMove.lat)<1e-7 && Math.abs(point.lng-state.pendingMove.lng)<1e-7);
  const fit = state.geometrySignature !== geometry && !acknowledgedMove;
  const revision = data.revision || '';
  clearOverlays(state);
  const overlayGeneration = state.overlayGeneration;
  const currentOverlay = () => !state.disposed && state.map && state.overlayGeneration === overlayGeneration;
  if (state.provider === 'openstreetmap') {
    const L = window.L;
    data.paths.forEach(path => {
      const coordinates = path.points.filter(p => coordinate(p[0], p[1]));
      if (coordinates.length < 2) return;
      const style = pathStyle(path);
      L.polyline(coordinates,{color:style.color,weight:style.weight,opacity:style.opacity,
        dashArray:style.dash,lineCap:'round'}).addTo(state.overlays);
    });
    let storeIndex = 0, anchorIndex = 0, comparisonIndex = 0;
    points.forEach(point => {
      const store = point.kind === 'store';
      const comparison = point.kind === 'comparison_store';
      const editable = data.selectable && !store && !comparison && (data.editable_keys || []).includes(point.key);
      const index = store ? String(++storeIndex) : comparison ? '비'+(++comparisonIndex) :
        ++anchorIndex === 1 ? (point.visits > 1 ? '출·복귀' : '출') : point.kind === 'destination' ? '도' : '경'+(anchorIndex-1);
      // Only generated numbers/single characters enter icon HTML; user labels use textContent.
      const icon = L.divIcon({className:'basket-map-dot ' + (store ? 'store' : comparison ? 'comparison' : 'anchor') +
          (point.kind === 'destination' ? ' destination' : '') + (point.key === data.active_target ? ' is-editing' : ''),
        html: '<span>' + index + '</span>', iconSize: [44,44], iconAnchor: [22,22]});
      const marker = L.marker([point.lat,point.lng],{icon,title:point.label,keyboard:true,
        draggable:Boolean(editable),bubblingMouseEvents:false,zIndexOffset:point.key === data.active_target ? 1200 : store ? 600 : 0})
        .bindPopup(purchaseContent(state,point)).addTo(state.overlays);
      state.markerViews.push({point,marker});
      const node = typeof marker.getElement === 'function' ? marker.getElement() : null;
      if (store && node) {
        node.setAttribute('role','button');
        node.onkeydown = event => {
          if (!currentOverlay()) return;
          if (event.key !== ' ') return;
          event.preventDefault();event.stopPropagation();
          selectStore(state,point.key,revision);
          if(typeof marker.openPopup==='function')marker.openPopup();
        };
        state.overlayCleanups.push(()=>{node.onkeydown=null;});
      }
      if (typeof marker.on === 'function') {
        if (store) {
          const click = () => {if (currentOverlay()) selectStore(state,point.key,revision);};
          marker.on('click',click);
          state.overlayCleanups.push(()=>{if(typeof marker.off==='function')marker.off('click',click);});
        }
        if (editable) {
          const drag = () => {if (!currentOverlay()) return;const coordinate=marker.getLatLng();movePoint(state,point.key,coordinate.lat,coordinate.lng,revision);};
          marker.on('dragend',drag);
          state.overlayCleanups.push(()=>{if(typeof marker.off==='function')marker.off('dragend',drag);});
        }
      }
    });
    if (fit && boundsPoints.length) state.map.fitBounds(L.latLngBounds(boundsPoints),{padding:[25,25],maxZoom:17,animate:false});
    else if (fit) state.map.setView([37.4812,126.9527],16);
    state.map.invalidateSize({pan:false});
  } else {
    const maps = window.kakao.maps;
    data.paths.forEach(path => {
      const coordinates = path.points.filter(p => coordinate(p[0],p[1])).map(p => new maps.LatLng(p[0],p[1]));
      if (coordinates.length < 2) return;
      const style = pathStyle(path);
      const line = new maps.Polyline({map:state.map,path:coordinates,
        strokeColor:style.color,strokeWeight:style.weight,strokeOpacity:style.opacity,strokeStyle:style.dash ? 'dash' : 'solid'});
      state.overlays.push(line);
    });
    let storeIndex = 0, anchorIndex = 0, comparisonIndex = 0;
    points.forEach(point => {
      const store = point.kind === 'store';
      const comparison = point.kind === 'comparison_store';
      const editable = data.selectable && !store && !comparison && (data.editable_keys || []).includes(point.key);
      const label = document.createElement(store ? 'button' : 'span');
      label.className = 'basket-map-kakao-label ' + (store ? 'store' : comparison ? 'comparison' : 'anchor') +
        (editable ? ' editable-label' : '') + (point.key === data.active_target ? ' is-editing' : '');
      label.textContent = store ? String(++storeIndex) : comparison ? '비'+(++comparisonIndex) :
        ++anchorIndex === 1 ? (point.visits > 1 ? '출·복귀' : '출') : point.kind === 'destination' ? '도' : '경'+(anchorIndex-1);
      label.title = point.label;
      label.setAttribute('aria-label',point.label);
      if (store) {
        label.type = 'button';
        label.onclick = event => {
          if (!currentOverlay()) return;
          if(event && event.stopPropagation)event.stopPropagation();
          if(typeof maps.event.preventMap==='function')maps.event.preventMap();
          selectStore(state,point.key,revision);
        };
        state.overlayCleanups.push(()=>{label.onclick=null;});
      }
      const overlay = new maps.CustomOverlay({map:state.map,position:new maps.LatLng(point.lat,point.lng),content:label,yAnchor:.5});
      state.overlays.push(overlay);
      state.markerViews.push({point,node:label,baseClass:label.className});
      if (editable) {
        const marker = new maps.Marker({map:state.map,position:new maps.LatLng(point.lat,point.lng),title:point.label,draggable:true,clickable:true});
        marker.setDraggable(true);
        const start = () => {
          if (currentOverlay() && revision === (state.data.revision || '')) overlay.setMap(null);
        };
        const end = () => {
          if (!currentOverlay() || revision !== (state.data.revision || '')) return;
          const position = marker.getPosition();
          overlay.setPosition(position);overlay.setMap(state.map);
          movePoint(state,point.key,position.getLat(),position.getLng(),revision);
        };
        maps.event.addListener(marker,'dragstart',start);
        maps.event.addListener(marker,'dragend',end);
        state.overlayCleanups.push(()=>{maps.event.removeListener(marker,'dragstart',start);maps.event.removeListener(marker,'dragend',end);});
        state.overlays.push(marker);
      }
    });
    if (fit && boundsPoints.length) {
      const bounds = new maps.LatLngBounds();
      boundsPoints.forEach(p => bounds.extend(new maps.LatLng(p[0],p[1])));
      state.map.setBounds(bounds,30,30,30,30);
      if (boundsPoints.length === 1) state.map.setLevel(3);
    }
    state.map.relayout();
  }
  state.signature = signature;
  state.geometrySignature = geometry;
  if (acknowledgedMove) state.pendingMove = null;
  paintSelection(state);
}

function clearMap(state) {
  state.generation = (state.generation || 0) + 1;
  if (state.tools) {state.tools.dispose();state.tools = null;}
  clearTimeout(state.tileTimer);
  if (state.resize) state.resize.disconnect();
  state.resize = null;
  if (state.map) {
    if (state.provider === 'openstreetmap') {
      if (state.tiles) state.tiles.off();
      clearOverlays(state);
      state.map.remove();
    }
    else {
      if (state.clickHandler) window.kakao.maps.event.removeListener(state.map,'click',state.clickHandler);
      if (state.tilesHandler) window.kakao.maps.event.removeListener(state.map,'tilesloaded',state.tilesHandler);
      clearOverlays(state);
    }
  }
  state.map = null;
  state.tiles = null;
  state.overlays = [];
  state.signature = null;
  state.geometrySignature = null;
  state.selectionReady = false;
  state.canvas.replaceChildren();
}

function dispose(state) {
  state.disposed = true;
  clearMap(state);
}

function tileOutcome(state, completed) {
  const stats = state.tileStats;
  if (!stats || state.disposed || !state.map) return;
  if (completed) clearTimeout(state.tileTimer);
  if (stats.success > 0 && completed && stats.errors === 0) {
    state.failed = false;state.selectionReady = true;
    status(state,'ready:openstreetmap','OpenStreetMap 상세 지도 · 경로선은 선택한 경로 계산 자료입니다.');
  } else if (stats.success > 0) {
    state.failed = true;state.selectionReady = true;
    status(state,'partial:openstreetmap','상세 지도 일부만 확인했습니다. 나머지를 다시 불러올 수 있습니다.');
  } else if (completed || stats.errors > 0) {
    state.failed = true;state.selectionReady = false;
    status(state,'error:openstreetmap','상세 지도 타일을 불러오지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.');
  }
}

function startTileWait(state, generation) {
  clearTimeout(state.tileTimer);
  state.tileTimer = setTimeout(() => {
    if (state.disposed || state.generation !== generation) return;
    if (state.provider === 'openstreetmap') tileOutcome(state,false);
    else {
      state.failed = true;state.selectionReady = false;
      status(state,'error:kakao','상세 지도 타일을 불러오지 못했습니다. 인터넷 연결과 지도 설정을 확인해 주세요.');
    }
    // No completed tile events at all is also a recoverable failure.
    if (state.provider === 'openstreetmap' && !state.tileStats.success && !state.tileStats.errors) {
      state.failed = true;state.selectionReady = false;
      status(state,'error:openstreetmap','상세 지도 타일을 불러오지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.');
    }
  },12000);
}

function initialize(state) {
  if (state.loading || state.disposed) return;
  const generation = (state.generation || 0) + 1;
  state.generation = generation;
  state.loading = true;
  state.selectionReady = false;
  status(state,'loading:' + state.provider,'상세 지도를 불러오고 있습니다.');
  const loader = state.provider === 'kakao' ? loadKakao(state.data.js_key) :
    Promise.all([loadLeaflet(),loadLeafletCss(state.parentElement)]).then(values => values[0]);
  loader.then(sdk => {
    if (state.disposed || state.generation !== generation) return;
    state.loading = false;
    const initial = state.data.points[0] || {lat:37.4812,lng:126.9527};
    // Each initialization gets its own SDK-owned node. Retrying can never
    // initialize an already-used Leaflet/Kakao container.
    const host = document.createElement('div');
    host.style.width = '100%';host.style.height = '100%';
    state.canvas.appendChild(host);
    if (state.provider === 'openstreetmap') {
      state.map = sdk.map(host,{scrollWheelZoom:false,zoomControl:true,keyboard:true,preferCanvas:true})
        .setView([initial.lat,initial.lng],16);
      state.tileStats = {success:0,errors:0,requested:0};
      const active = () => !state.disposed && state.generation === generation;
      const tiles = sdk.tileLayer(state.data.tile_url,{maxZoom:19,updateWhenIdle:true,
        keepBuffer:1,detectRetina:false,referrerPolicy:'strict-origin-when-cross-origin',
        attribution:'&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors'});
      tiles.on('loading',() => {
        if (!active()) return;
        state.tileStats = {success:0,errors:0,requested:0};
        status(state,'loading:openstreetmap','상세 지도 타일을 불러오고 있습니다.');
        startTileWait(state,generation);
      });
      tiles.on('tileloadstart',() => { if(active())state.tileStats.requested++; });
      tiles.on('tileload',() => { if(active())state.tileStats.success++; });
      tiles.on('tileerror',() => { if(active())state.tileStats.errors++; });
      tiles.on('load',() => { if(active())tileOutcome(state,true); });
      state.tiles = tiles;
      startTileWait(state,generation);
      tiles.addTo(state.map);
      state.overlays = sdk.layerGroup().addTo(state.map);
      state.clickHandler = event => emitSelection(state,event.latlng.lat,event.latlng.lng);
      state.map.on('click',state.clickHandler);
    } else {
      state.map = new sdk.Map(host,{center:new sdk.LatLng(initial.lat,initial.lng),level:3});
      state.overlays = [];
      state.map.addControl(new sdk.ZoomControl(),sdk.ControlPosition.RIGHT);
      state.clickHandler = event => emitSelection(state,event.latLng.getLat(),event.latLng.getLng());
      sdk.event.addListener(state.map,'click',state.clickHandler);
      state.tilesHandler = () => {
        if (state.disposed || state.generation !== generation) return;
        clearTimeout(state.tileTimer);
        state.failed = false;state.selectionReady = true;
        status(state,'ready:kakao','카카오 상세 지도 · 경로선은 선택한 경로 계산 자료입니다.');
      };
      sdk.event.addListener(state.map,'tilesloaded',state.tilesHandler);
      startTileWait(state,generation);
    }
    state.resize = new ResizeObserver(() => {
      if (state.disposed || !state.map) return;
      if (state.provider === 'openstreetmap') state.map.invalidateSize({pan:false});
      else state.map.relayout();
    });
    state.resize.observe(state.canvas);
    if (state.provider === 'kakao' && typeof createKakaoTools === 'function') state.tools = createKakaoTools(state);
    refresh(state);
  }).catch(() => {
    if (state.disposed || state.generation !== generation) return;
    state.loading = false;
    clearMap(state);
    state.failed = true;
    status(state,'error:' + state.provider,'상세 지도를 불러오지 못했습니다. 인터넷 연결과 지도 설정을 확인해 주세요.');
  });
}

export default function (component) {
  const {data,parentElement,setStateValue} = component;
  const canvas = parentElement.querySelector('.basket-map-canvas');
  const statusElement = parentElement.querySelector('.basket-map-status');
  const detailElement = parentElement.querySelector('.basket-map-detail');
  if (!canvas || !statusElement) return;
  const providerKey = data.provider + ':' + data.js_key + ':' + data.tile_url;
  let state = instances.get(parentElement);
  if (state && (state.canvas !== canvas || state.providerKey !== providerKey)) {
    dispose(state);instances.delete(parentElement);state = null;
  }
  if (!state) {
    state = {parentElement,canvas,statusElement,detailElement,provider:data.provider,providerKey,
      map:null,overlays:[],disposed:false,loading:false,failed:false,signature:null,selectionReady:false};
    instances.set(parentElement,state);
  }
  state.data = data;
  state.detailElement = detailElement;
  state.setStateValue = setStateValue;
  canvas.style.height = data.height + 'px';
  canvas.tabIndex = 0;
  if (state.map) {
    refresh(state);
    status(state,state.statusCode,state.statusText);
  } else if (!state.failed) initialize(state);
  return () => {
    dispose(state);
    if (instances.get(parentElement) === state) instances.delete(parentElement);
  };
}
