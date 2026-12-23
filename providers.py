"""各品牌公开活动列表查询（纯标准库，无需登录、无签名）。

支持品牌：
  - adidas (adiClub): consumer-hub.adidas.com.cn 公开访客接口
  - nike (跑百巷 RHL): min.djtjonline.cn 公开活动分页接口
  - on (昂跑): wechat-gateway.on-running.cn 公开 GraphQL 接口
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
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


# ---------- adidas (adiClub) ----------
ADIDAS_BASE = "https://consumer-hub.adidas.com.cn/v1/adiclub/public/visitor/exercise"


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
    result: list[Activity] = []
    for x in resp.get("data") or []:
        ex_status = x.get("exerciseStatus") or ""
        status_name = x.get("exerciseStatusName") or ex_status
        result.append(
            Activity(
                brand="adidas",
                id=str(x.get("campaignCode", "")),
                name=(x.get("campaignName") or "").strip(),
                status=status_name,
                active=ex_status != "ended",
                event_time=_fmt_range(x.get("campaignEffectiveTime") or "", x.get("campaignExpireTime") or ""),
                reg_begin=(x.get("signBeginTime") or "")[:16],
                reg_end=(x.get("signEndTime") or "")[:16],
                location=(x.get("detailAddress") or x.get("cityName") or "").strip(),
                extra=x.get("exerciseTagName") or "",
            )
        )
    return result


# ---------- NIKE (跑百巷 RHL) ----------
NIKE_URL = "https://min.djtjonline.cn/RHL/Mobile/ActivityInfo/Page"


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
    resp = _json_request(f"{NIKE_URL}?{qs}")
    items = (resp.get("data") or {}).get("data") or []
    now = datetime.now(TZ_CN)
    result: list[Activity] = []
    for x in items:
        raw_status = (x.get("Status") or "").strip()
        end_dt = _parse_dt(x.get("EndTime") or "")
        reg_begin_dt = _parse_dt(x.get("ReBeginTime") or "")
        reg_end_dt = _parse_dt(x.get("ReEndTime") or "")
        # 跑百巷列表接口把未开始报名的活动也标成「报名中」，需按北京时间对比报名窗口
        if "结束" in raw_status or (end_dt and now > end_dt):
            status, active = "已结束", False
        elif reg_begin_dt and now < reg_begin_dt:
            status, active = "报名未开始", True
        elif reg_end_dt and now > reg_end_dt:
            status, active = "报名截止", True
        else:
            status, active = raw_status or "报名中", True
        result.append(
            Activity(
                brand="NIKE",
                id=str(x.get("Id", "")),
                name=(x.get("Name") or "").strip(),
                status=status,
                active=active,
                event_time=_fmt_range(x.get("BeginTime") or "", x.get("EndTime") or ""),
                reg_begin=_fmt_dt(x.get("ReBeginTime") or ""),
                reg_end=_fmt_dt(x.get("ReEndTime") or ""),
                location=city_name,
                extra=x.get("Type") or "",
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
      id name location address startTime endTime registrationStartAt registrationEnd
      maxParticipantCount status registrationStatus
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
        extra = " ".join(p for p in (tname, quota) if p)
        result.append(
            Activity(
                brand="ON",
                id=str(x.get("id", "")),
                name=(x.get("name") or "").strip(),
                status=status,
                active=raw_status != "ENDED",
                event_time=_fmt_range(start_s, end_s),
                reg_begin=_fmt_epoch(x.get("registrationStartAt")),
                reg_end=_fmt_epoch(x.get("registrationEnd")),
                location=loc,
                extra=extra,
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
