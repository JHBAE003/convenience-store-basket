"""명시적으로 검색한 주소·장소를 좌표로 변환한다. 재고 조회와 독립적이다.

키가 없으면 소규모 시연용 Photon 공개 서버를 사용한다. 카카오 REST 키가
있으면 주소 검색 후 정상적인 결과 없음일 때만 장소 검색을 추가한다.
클라이언트는 사용자 세션별로 보관한다. 검색어/결과는 디스크·로그에 쓰지 않는다.
"""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
from math import isfinite
from threading import Lock, RLock
import time
import unicodedata

import requests


PHOTON_URL = 'https://photon.komoot.io/api/'
KAKAO_ADDRESS_URL = 'https://dapi.kakao.com/v2/local/search/address.json'
KAKAO_KEYWORD_URL = 'https://dapi.kakao.com/v2/local/search/keyword.json'
MAX_RESULTS = 8
MAX_BODY_BYTES = 512 * 1024
_photon_lock = Lock()
_photon_next = 0.0


class AddressSearchError(ValueError):
    """외부 본문·인증정보·검색어를 붙이지 않는 사용자용 오류."""


@dataclass(frozen=True)
class AddressResult:
    id: str
    label: str
    address: str
    lat: float
    lng: float
    source: str


def _throttle_photon():
    """프로세스 전체에서 공개 서버 요청을 최소 1.1초 간격으로 제한한다.

    공유하는 것은 다음 요청 시각뿐이다. 사용자 검색어나 결과는 공유하지 않는다.
    분산 배포의 전역 제한이 아니므로 공개 서버는 소규모 로컬 시연용이다.
    """
    global _photon_next
    with _photon_lock:
        delay = _photon_next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _photon_next = time.monotonic() + 1.1


def _query(value):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise AddressSearchError('검색할 주소나 장소명을 확인해 주세요.')
    value = ' '.join(unicodedata.normalize('NFC', value).split())
    if not 2 <= len(value) <= 120:
        raise AddressSearchError('주소나 장소명을 2~120자로 입력해 주세요.')
    return value


def _coordinate(lat, lng, *, strings=False):
    raw = (lat, lng)
    if any(isinstance(v, bool) or not isinstance(v, (int, float, str) if strings else (int, float)) for v in raw):
        raise ValueError('invalid coordinate type')
    values = tuple(float(v) for v in raw)
    if not all(isfinite(v) for v in values) or not -90 <= values[0] <= 90 or not -180 <= values[1] <= 180:
        raise ValueError('invalid coordinate range')
    return values


def _text(value):
    return ' '.join(value.split())[:300] if isinstance(value, str) else ''


def _unique(parts):
    return ' '.join(dict.fromkeys(part for part in parts if part))


def _result(label, address, lat, lng, source):
    label = _text(label) or _text(address)
    address = _text(address)
    if not label:
        raise ValueError('missing label')
    identity = f'{source}|{label}|{address}|{lat:.7f}|{lng:.7f}'
    return AddressResult('address:' + hashlib.sha256(identity.encode()).hexdigest()[:20],
                         label, address, lat, lng, source)


def _parse(payload, provider):
    field = 'features' if provider == 'photon' else 'documents'
    if not isinstance(payload, dict) or not isinstance(payload.get(field), list):
        raise AddressSearchError('주소 검색 응답을 해석하지 못했습니다. 잠시 후 다시 검색해 주세요.')
    rows = payload[field]
    result, seen, invalid = [], set(), 0
    for row in rows[:100]:
        try:
            if not isinstance(row, dict): raise ValueError('invalid row')
            if provider == 'photon':
                properties, geometry = row['properties'], row['geometry']
                if not isinstance(properties, dict) or not isinstance(geometry, dict):
                    raise ValueError('missing feature fields')
                country = _text(properties.get('countrycode')).upper()
                if country and country != 'KR':
                    continue
                xy = geometry['coordinates']
                if geometry.get('type') != 'Point' or not isinstance(xy, (list, tuple)) or len(xy) != 2:
                    raise ValueError('invalid point')
                lat, lng = _coordinate(xy[1], xy[0])
                address = _unique([_text(properties.get(k)) for k in
                                   ('state', 'city', 'county', 'district', 'street', 'housenumber')])
                label = _text(properties.get('name')) or address
                item = _result(label, address, lat, lng, 'Photon · OpenStreetMap')
            else:
                lat, lng = _coordinate(row['y'], row['x'], strings=True)
                if provider == 'kakao-address':
                    road = row.get('road_address') or {}
                    if not isinstance(road, dict): raise ValueError('invalid road address')
                    address = _text(road.get('address_name')) or _text(row.get('address_name'))
                    label = _text(road.get('building_name')) or address
                    item = _result(label, address, lat, lng, '카카오 주소')
                else:
                    address = _text(row.get('road_address_name')) or _text(row.get('address_name'))
                    item = _result(_text(row.get('place_name')), address, lat, lng, '카카오 장소')
            if item.id not in seen:
                result.append(item)
                seen.add(item.id)
            if len(result) == MAX_RESULTS: break
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            invalid += 1
    if not result and invalid:
        raise AddressSearchError('검색 결과의 위치를 확인하지 못했습니다. 다른 주소로 검색하거나 지도에서 선택해 주세요.')
    return tuple(result)


class AddressSearchClient:
    """세션별 검색과 짧은 메모리 재사용. 동일 진행 요청도 한 번만 실행한다.

    정상 결과/없음은 300초, 같은 조건의 오류는 10초 재사용한다. TTL은 재사용
    기한이며 다음 검색에서 만료 항목을 정리한다. 최대 32개 조건만 보관한다.
    자동 재시도·자동완성·다른 공급자로의 조용한 대체는 하지 않는다.
    """
    def __init__(self, rest_key='', session=None, *, clock=None):
        if not isinstance(rest_key, str) or len(rest_key) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in rest_key):
            raise AddressSearchError('주소 검색용 지도 키 설정을 확인해 주세요.')
        self._key = rest_key.strip()
        self.source = '카카오 주소·장소' if self._key else 'Photon · OpenStreetMap'
        self._session = session if session is not None else requests.Session()
        self._clock = clock if clock is not None else time.monotonic
        self._cache = OrderedDict()
        self._lock = RLock()

    def __repr__(self):
        return f'AddressSearchClient(source={self.source!r})'

    def clear_cache(self):
        with self._lock:
            self._cache.clear()

    def _fetch(self, url, params):
        headers = {'Accept': 'application/json', 'Accept-Language': 'ko',
                   'User-Agent': 'ConvenienceBasketStudent/4.1.0 (local explicit address search)'}
        if self._key:
            headers['Authorization'] = 'KakaoAK ' + self._key
        else:
            _throttle_photon()
        response = None
        try:
            response = self._session.get(url, params=params, headers=headers,
                                         timeout=(3.05, 8), allow_redirects=False, stream=True)
            status = response.status_code
            if status in (401, 403):
                if self._key:
                    raise AddressSearchError('주소 검색을 사용할 권한을 확인하지 못했습니다. 지도 키 설정을 확인해 주세요.')
                raise AddressSearchError('무료 주소 검색 서비스의 접근이 제한되었습니다. 잠시 후 다시 검색하거나 지도에서 선택해 주세요.')
            if status == 429:
                raise AddressSearchError('주소 검색 요청이 많습니다. 잠시 후 다시 검색해 주세요.')
            if status != 200:
                raise AddressSearchError('주소 검색 서비스에 연결하지 못했습니다. 잠시 후 다시 검색해 주세요.')
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                body.extend(chunk)
                if len(body) > MAX_BODY_BYTES:
                    raise AddressSearchError('주소 검색 응답이 처리 범위를 넘었습니다. 더 구체적인 주소로 검색해 주세요.')
            return json.loads(body.decode('utf-8'))
        except requests.RequestException:
            raise AddressSearchError('주소 검색 연결이 지연되거나 끊겼습니다. 다시 검색하거나 지도에서 선택해 주세요.') from None
        except (ValueError, UnicodeError) as error:
            if isinstance(error, AddressSearchError): raise
            raise AddressSearchError('주소 검색 응답을 해석하지 못했습니다. 잠시 후 다시 검색해 주세요.') from None
        finally:
            if response is not None: response.close()

    def search(self, query, *, proximity=None):
        query = _query(query)
        try:
            if proximity is not None:
                if not isinstance(proximity, (tuple, list)) or len(proximity) != 2:
                    raise ValueError('invalid proximity')
                proximity = _coordinate(*proximity)
        except (ValueError, TypeError, OverflowError):
            raise AddressSearchError('주소 검색의 기준 위치를 확인해 주세요.') from None
        identity = query, proximity
        # 요청 중에도 같은 클라이언트의 캐시를 보호하므로 동시 동일 검색은 공유한다.
        with self._lock:
            now = self._clock()
            for key in tuple(self._cache):
                if self._cache[key][0] <= now: self._cache.pop(key)
            cached = self._cache.get(identity)
            if cached is not None:
                self._cache.move_to_end(identity)
                if cached[2]: raise AddressSearchError(cached[1])
                return cached[1]
            try:
                if self._key:
                    result = _parse(self._fetch(KAKAO_ADDRESS_URL, {'query': query, 'size': MAX_RESULTS}), 'kakao-address')
                    if not result:
                        params = {'query': query, 'size': MAX_RESULTS}
                        if proximity is not None: params.update(y=proximity[0], x=proximity[1])
                        result = _parse(self._fetch(KAKAO_KEYWORD_URL, params), 'kakao-keyword')
                else:
                    params = {'q': query, 'limit': MAX_RESULTS, 'countrycode': 'KR'}
                    if proximity is not None: params.update(lat=proximity[0], lon=proximity[1])
                    result = _parse(self._fetch(PHOTON_URL, params), 'photon')
            except AddressSearchError as error:
                self._cache[identity] = self._clock() + 10, str(error), True
                self._trim()
                raise
            self._cache[identity] = self._clock() + 300, result, False
            self._trim()
            return result

    def _trim(self):
        while len(self._cache) > 32:
            self._cache.popitem(last=False)
