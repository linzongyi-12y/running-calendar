"""各品牌公开活动列表与详情查询（纯标准库，无需登录、无签名）。

支持品牌：
  - adidas (adiClub): consumer-hub.adidas.com.cn 公开访客列表 + 详情接口
  - nike (跑百巷 RHL): min.djtjonline.cn 公开活动分页 + 详情接口
  - on (昂跑): wechat-gateway.on-running.cn 公开 GraphQL 接口
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

TZ_CN = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
TIMEOUT = 15


@dataclass(frozen=True)
class Activity:
    brand: str
    id: str
    name: str
    status: str
    active: bool
    event_time: str
    reg_begin: str
    reg_end: str
    location: str
    extra: str = ""
    distance: str = ""
    distance_km: float | None = None
    quota: str = ""
    cover: str = ""
    description: str = ""
    images: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.brand}:{self.id}"


def _json_request(url: str, body: dict | None = None, headers: dict[str, str] | None = None) -> dict:
    hdrs = {"User-Agent": UA, "Accept": "application/json, */*"}
    if headers:
        hdrs.update(headers)
    data = None
    method = "GET"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json;charset=UTF-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def _city_match(candidate: str, target: str) -> bool:
    c = candidate.strip().removesuffix("市")
    t = target.strip().removesuffix("市")
    return c == t or t in c


def _fmt_epoch(ts: int | float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=TZ_CN).strftime("%Y-%m-%d %H:%M")


def _parse_dt(raw: str) -> datetime | None:
    s = raw.replace("/", "-").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ_CN)
        except ValueError:
            pass
    return None


def _fmt_dt(raw: str) -> str:
    dt = _parse_dt(raw)
    return dt.strftime("%Y-%m-%d %H:%M") if dt else raw.replace("/", "-").strip()[:16]


def _fmt_range(start: str, end: str) -> str:
    s = _fmt_dt(start)
    e = _fmt_dt(end)
    if s and e and s[:10] == e[:10]:
        return f"{s} ~ {e[11:16]}"
    if s and e:
        return f"{s} ~ {e}"
    return s or e


_DIST_NUM_RE = re.compile(r"(?<![A-Za-z0-9.])(\d{1,2}(?:\.\d)?)\s*(?:km|KM|Km|k|K|公里|千米)(?![A-Za-z])")


def _fmt_km(val: float) -> str:
    return f"{int(val)} km" if val == int(val) else f"{val:g} km"


def _extract_distance(mileage: object, name: str, description: str) -> tuple[str, float | None]:
    # 1. 优先使用接口结构化里程字段（如 NIKE Mileage）
    if mileage not in (None, "", 0, "0"):
        try:
            v = float(mileage)
            if 0 < v <= 200:
                return _fmt_km(v), round(v, 1)
        except (TypeError, ValueError):
            pass
    # 2. 其次从标题与活动介绍提取明确公里数
    for text in (name, description):
        m = _DIST_NUM_RE.search(text or "")
        if m:
            v = float(m.group(1))
            if 1 <= v <= 100:
                return _fmt_km(v), round(v, 1)
    # 3. 兜底半马 / 全马关键词
    joined = f"{name} {description}"
    if "半马" in joined or "半程马拉松" in joined:
        return "21.1 km", 21.1
    if "全马" in joined or "全程马拉松" in joined:
        return "42.2 km", 42.2
    return "", None


# ---------- adidas (adiClub) ----------
ADIDAS_BASE = "https://consumer-hub.adidas.com.cn/v1/adiclub/public/visitor/exercise"


def _parse_adidas_desc(raw: str) -> tuple[str, list[str]]:
    if not raw:
        return "", []
    try:
        parsed = json.loads(raw)
    except Exception:
        return raw.strip(), []
    texts: list[str] = []
    imgs: list[str] = []
    for block in parsed.get("detailList") or []:
        t = (block.get("type") or "").lower()
        val = (block.get("Value") or block.get("value") or "").strip()
        if not val:
            continue
        if t == "image" or val.startswith("http"):
            imgs.append(val)
        else:
            texts.append(val)
    return "\n\n".join(texts), imgs


def _fetch_adidas_detail(code: str) -> dict:
    try:
        qs = urllib.parse.urlencode({"campaignCode": code, "channel": "MemberHub", "subChannel": "AdiClub"})
        return _json_request(f"{ADIDAS_BASE}/common/detail?{qs}", headers={"xweb_xhr": "1"}).get("data") or {}
    except Exception:
        return {}


def fetch_adidas(city: str) -> list[Activity]:
    cond = _json_request(
        f"{ADIDAS_BASE}/filter-conditions/query?channel=MemberHub&subChannel=AdiClub",
        headers={"xweb_xhr": "1"},
    )
    city_code = "310100"
    for item in (cond.get("data") or {}).get("cityList") or []:
        if _city_match(item.get("cityName", ""), city):
            city_code = item["cityCode"]
            break

    resp = _json_request(
        f"{ADIDAS_BASE}/customized-list",
        body={
            "category": "RUNNING",
            "subCategoryList": ["AR"],
            "cityCode": city_code,
            "inviteOnlyFlag": 1,
            "exerciseTag": "",
            "channel": "MemberHub",
            "subChannel": "AdiClub",
        },
        headers={"xweb_xhr": "1"},
    )
    raw_items = resp.get("data") or []
    active_codes = [str(x.get("campaignCode", "")) for x in raw_items if x.get("exerciseStatus") != "ended"]
    details: dict[str, dict] = {}
    if active_codes:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for code, det in zip(active_codes, pool.map(_fetch_adidas_detail, active_codes)):
                details[code] = det

    result: list[Activity] = []
    for x in raw_items:
        code = str(x.get("campaignCode", ""))
        ex_status = x.get("exerciseStatus") or ""
        status_name = x.get("exerciseStatusName") or ex_status
        # adidas 在报名截止后、开跑前返回「活动未开始」，统一展示为「报名截止」避免与「报名未开始」混淆
        if status_name == "活动未开始":
            status_name = "报名截止"
        det = details.get(code) or {}
        desc, imgs = _parse_adidas_desc(det.get("campaignDetailDescriptions") or "")
        quota = ""
        if det.get("signLimitNums"):
            quota = f"{det.get('signNums', 0)}/{det['signLimitNums']}"
        name = (x.get("campaignName") or "").strip()
        dist_label, dist_km = _extract_distance(None, name, desc)
        result.append(
            Activity(
                brand="adidas",
                id=code,
                name=name,
                status=status_name,
                active=ex_status != "ended",
                event_time=_fmt_range(x.get("campaignEffectiveTime") or "", x.get("campaignExpireTime") or ""),
                reg_begin=(x.get("signBeginTime") or "")[:16],
                reg_end=(x.get("signEndTime") or "")[:16],
                location=(det.get("detailAddress") or x.get("detailAddress") or x.get("cityName") or "").strip(),
                extra=x.get("exerciseTagName") or "",
                distance=dist_label,
                distance_km=dist_km,
                quota=quota,
                cover=(x.get("campaignHeadPhotoUrl") or det.get("campaignHeadPhotoUrl") or "").strip(),
                description=desc,
                images=imgs,
            )
        )
    return result


# ---------- NIKE (跑百巷 RHL) ----------
NIKE_LIST_URL = "https://min.djtjonline.cn/RHL/Mobile/ActivityInfo/Page"
NIKE_DETAIL_URL = "https://min.djtjonline.cn/RHL/Mobile/ActivityInfo/Detail"


def _fetch_nike_detail(act_id: str) -> dict:
    try:
        qs = urllib.parse.urlencode({"id": act_id})
        return _json_request(f"{NIKE_DETAIL_URL}?{qs}").get("data") or {}
    except Exception:
        return {}


def fetch_nike(city: str) -> list[Activity]:
    city_name = city.strip()
    if not city_name.endswith("市"):
        city_name += "市"
    qs = urllib.parse.urlencode(
        {
            "city": city_name,
            "pTypeId": "",
            "typeId": "",
            "MaxMin": "",
            "date": "全部时间",
            "pageIndex": 1,
            "pageSize": 30,
        }
    )
    resp = _json_request(f"{NIKE_LIST_URL}?{qs}")
    items = (resp.get("data") or {}).get("data") or []
    now = datetime.now(TZ_CN)

    ids = [str(x.get("Id", "")) for x in items]
    details: dict[str, dict] = {}
    if ids:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for act_id, det in zip(ids, pool.map(_fetch_nike_detail, ids)):
                details[act_id] = det

    result: list[Activity] = []
    for x in items:
        act_id = str(x.get("Id", ""))
        det = details.get(act_id) or {}
        raw_status = (x.get("Status") or "").strip()
        end_dt = _parse_dt(x.get("EndTime") or "")
        reg_begin_dt = _parse_dt(x.get("ReBeginTime") or "")
        reg_end_dt = _parse_dt(x.get("ReEndTime") or "")

        limit_n = det.get("LimitNum")
        reg_n = det.get("RegisterNum")
        surplus_n = det.get("SurplusNum")
        quota = f"{reg_n}/{limit_n}" if limit_n else ""

        # 跑百巷列表接口把未开始报名的活动也标成「报名中」，需按北京时间对比报名窗口与剩余名额
        if "结束" in raw_status or (end_dt and now > end_dt):
            status, active = "已结束", False
        elif reg_begin_dt and now < reg_begin_dt:
            status, active = "报名未开始", True
        elif reg_end_dt and now > reg_end_dt:
            status, active = "报名截止", True
        elif limit_n and surplus_n is not None and int(surplus_n) <= 0:
            status, active = "名额已满", True
        else:
            status, active = raw_status or "报名中", True

        addr_parts = [p for p in ((det.get("Region") or "").strip(), (det.get("Addr") or "").strip()) if p]
        location = " ".join(addr_parts) if addr_parts else city_name

        desc_parts = []
        if (det.get("Describe") or "").strip():
            desc_parts.append(det["Describe"].strip())
        if (det.get("Notice") or "").strip():
            desc_parts.append("【活动须知】\n" + det["Notice"].strip())

        imgs: list[str] = []
        for field_name in ("ImgUrlList1", "ImgUrlList2"):
            for entry in det.get(field_name) or []:
                url = entry if isinstance(entry, str) else (entry.get("Url") or entry.get("url") or "")
                if url and url.startswith("http") and url not in imgs:
                    imgs.append(url)

        name = (x.get("Name") or "").strip()
        desc_text = "\n\n".join(desc_parts)
        dist_label, dist_km = _extract_distance(det.get("Mileage"), name, desc_text)
        result.append(
            Activity(
                brand="NIKE",
                id=act_id,
                name=name,
                status=status,
                active=active,
                event_time=_fmt_range(x.get("BeginTime") or "", x.get("EndTime") or ""),
                reg_begin=_fmt_dt(x.get("ReBeginTime") or ""),
                reg_end=_fmt_dt(x.get("ReEndTime") or ""),
                location=location,
                extra=(x.get("Type") or "").strip(),
                distance=dist_label,
                distance_km=dist_km,
                quota=quota,
                cover=(x.get("CoverImgUrl") or det.get("CoverImgUrl") or "").strip(),
                description="\n\n".join(desc_parts),
                images=imgs,
            )
        )
    return result


# ---------- ON (昂跑) ----------
ON_GQL_URL = "https://wechat-gateway.on-running.cn/graphql"
ON_CITIES_QUERY = """query Cities($pageNumber: Int!, $pageSize: Int!, $scenario: ListCitiesScenario) {
  cities(pageNumber: $pageNumber, pageSize: $pageSize, keyword: "", scenario: $scenario) {
    data { id province name }
  }
}"""
ON_ACTIVITIES_QUERY = """query CommunityActivities($pageNumber: Int!, $pageSize: Int!, $cityId: Float) {
  communityActivities(pageNumber: $pageNumber, pageSize: $pageSize, cityId: $cityId) {
    count
    data {
      id name slogan description location address startTime endTime registrationStartAt registrationEnd
      maxParticipantCount status registrationStatus listImage posterImages
      city { id name }
      type { id name }
    }
  }
}"""
ON_STATUS_MAP = {
    "ENDED": "已结束",
    "REGISTRATION_STOP": "报名截止",
    "REGISTRATION_OPEN": "报名中",
    "REGISTERING": "报名中",
    "NOT_STARTED": "报名未开始",
    "UPCOMING": "即将开始",
    "IN_PROGRESS": "进行中",
    "FULL": "名额已满",
}


def fetch_on(city: str) -> list[Activity]:
    headers = {"channel": "WXMP"}
    cities_resp = _json_request(
        ON_GQL_URL,
        body={"query": ON_CITIES_QUERY, "variables": {"pageNumber": 1, "pageSize": 200, "scenario": "Activity"}},
        headers=headers,
    )
    city_id = 1
    for c in ((cities_resp.get("data") or {}).get("cities") or {}).get("data") or []:
        if _city_match(c.get("name", ""), city):
            city_id = c["id"]
            break

    resp = _json_request(
        ON_GQL_URL,
        body={"query": ON_ACTIVITIES_QUERY, "variables": {"pageNumber": 1, "pageSize": 20, "cityId": city_id}},
        headers=headers,
    )
    items = ((resp.get("data") or {}).get("communityActivities") or {}).get("data") or []
    result: list[Activity] = []
    for x in items:
        raw_status = (x.get("status") or "").strip()
        reg_status = (x.get("registrationStatus") or "").strip()
        status = ON_STATUS_MAP.get(raw_status) or ON_STATUS_MAP.get(reg_status) or raw_status or "未知"
        start_s = _fmt_epoch(x.get("startTime"))
        end_s = _fmt_epoch(x.get("endTime"))
        loc = " / ".join(p for p in ((x.get("location") or "").strip(), (x.get("address") or "").strip()) if p)
        tname = (x.get("type") or {}).get("name") or ""
        quota = f"限{x['maxParticipantCount']}人" if x.get("maxParticipantCount") else ""
        name = (x.get("name") or "").strip()
        desc_parts = [p for p in ((x.get("slogan") or "").strip(), (x.get("description") or "").strip()) if p]
        desc_text = "\n\n".join(desc_parts)
        dist_label, dist_km = _extract_distance(None, name, desc_text)
        posters = [u for u in (x.get("posterImages") or []) if isinstance(u, str) and u.startswith("http")]
        result.append(
            Activity(
                brand="ON",
                id=str(x.get("id", "")),
                name=name,
                status=status,
                active=raw_status != "ENDED",
                event_time=_fmt_range(start_s, end_s),
                reg_begin=_fmt_epoch(x.get("registrationStartAt")),
                reg_end=_fmt_epoch(x.get("registrationEnd")),
                location=loc,
                extra=tname,
                distance=dist_label,
                distance_km=dist_km,
                quota=quota,
                cover=(x.get("listImage") or "").strip(),
                description="\n\n".join(desc_parts),
                images=posters,
            )
        )
    return result


PROVIDERS = {
    "adidas": fetch_adidas,
    "nike": fetch_nike,
    "on": fetch_on,
}


def fetch_all(brands: list[str], city: str) -> tuple[list[Activity], dict[str, str]]:
    activities: list[Activity] = []
    errors: dict[str, str] = {}
    for b in brands:
        key = b.strip().lower()
        fn = PROVIDERS.get(key)
        if fn is None:
            errors[b] = f"不支持的品牌：{b}"
            continue
        try:
            activities.extend(fn(city))
        except Exception as exc:
            errors[b] = str(exc)
    return activities, errors
