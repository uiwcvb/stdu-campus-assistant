from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time as dt_time, timedelta
import re
from threading import RLock
import time
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

from ..core.crypto import encrypt_password

class STDUClient:
    """石家庄铁道大学教务/学工系统请求客户端"""

    _SESSION_CACHE: dict[str, tuple[requests.Session, float]] = {}
    _SESSION_LOCKS: dict[str, RLock] = {}
    _SCHEDULE_TERM_CONTEXT_CACHE: dict[str, tuple[list[dict], float]] = {}
    _SESSION_TTL_SECONDS = 900
    _SCHEDULE_TERM_CONTEXT_TTL_SECONDS = 6 * 60 * 60
    _BASE_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }

    LOGIN_URL = (
        "https://cas.stdu.edu.cn/cas/login?service=https%3A%2F%2Fwebproxy.stdu.edu.cn"
        "%2Fwengine-auth%2Flogin%3Fcas_login%3Dtrue"
    )
    PUB_KEY_URL = "https://cas.stdu.edu.cn/cas/v2/getPubKey"
    JW_SSO_URL = "https://jw.stdu.edu.cn/sso/zfiotlogin"
    HOME_PAGE_URL = "https://jw.stdu.edu.cn/xtgl/index_initMenu.html?jsdm=xs&echarts=1"
    HOME_AREA_FOUR_URL = "https://jw.stdu.edu.cn/xtgl/index_cxAreaFour.html?localeKey=zh_CN"
    GRADE_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxDgXscj.html"
    GRADE_PAGE_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxDgXscj.html?gnmkdm=N305005&layout=default"
    GRADE_QUERY_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxXsgrcj.html?doType=query"
    EXAM_PAGE_URL = "https://jw.stdu.edu.cn/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default"
    EXAM_QUERY_URL = "https://jw.stdu.edu.cn/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105&layout=default"
    EMPTY_CLASSROOM_PAGE_URL = "https://jw.stdu.edu.cn/cdjy/cdjy_cxKxcdlb.html?gnmkdm=N2155&layout=default"
    EMPTY_CLASSROOM_QUERY_URL = "https://jw.stdu.edu.cn/cdjy/cdjy_cxKxcdlb.html?gnmkdm=N2155&doType=query"
    EMPTY_CLASSROOM_TERM_CONTEXT_URL = "https://jw.stdu.edu.cn/cdjy/cdjy_cxQtlb.html"
    EMPTY_CLASSROOM_XQJC_URL = "https://jw.stdu.edu.cn/cdjy/cdjy_cxXqjc.html"
    SCHEDULE_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXskbcxIndex.html"
    SCHEDULE_PAGE_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151"
    SCHEDULE_QUERY_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXsgrkb.html"
    SCHEDULE_WEEK_PAGE_URL = "https://jw.stdu.edu.cn/kbcx/xskbcxZccx_cxXskbcxIndex.html?gnmkdm=N2151"
    SCHEDULE_WEEK_QUERY_URL = "https://jw.stdu.edu.cn/kbcx/xskbcxZccx_cxXsgrkb.html"

    def __init__(self, username: str, password: str):
        self.username = username
        self.password = password
        self.session = self._build_session()
        self.is_logged_in = False

    @classmethod
    def _build_session(cls) -> requests.Session:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        session.headers.update(cls._BASE_HEADERS)
        return session

    def login(self) -> bool:
        """执行完整的 CAS 登录并穿透 WebVPN"""
        try:
            res = self.session.get(self.LOGIN_URL, timeout=20)
            soup = BeautifulSoup(res.text, 'html.parser')

            execution_input = soup.find('input', {'name': 'execution'})
            if not execution_input:
                return False
            execution = execution_input['value']

            form = soup.find('form', {'id': 'fm1'})
            action = (form.get('action') if form else '') or ''
            if action.startswith('http://') or action.startswith('https://'):
                post_url = action
            elif action.startswith('/'):
                post_url = f"https://cas.stdu.edu.cn{action}"
            elif action:
                post_url = f"https://cas.stdu.edu.cn/cas/{action.lstrip('./')}"
            else:
                post_url = self.LOGIN_URL

            pub_res = self.session.get(self.PUB_KEY_URL, timeout=20).json()
            modulus = pub_res.get("modulus")
            exponent = pub_res.get("exponent")
            if not modulus or not exponent:
                return False

            encrypted_pwd = encrypt_password(self.password, modulus, exponent)

            login_data = {
                'username': self.username,
                'password': encrypted_pwd,
                'authcode': '',
                'execution': execution,
                '_eventId': 'submit',
                'cjgzsType': 'true'
            }

            post_res = self.session.post(
                post_url,
                data=login_data,
                allow_redirects=True,
                timeout=20,
            )

            soup2 = BeautifulSoup(post_res.text, "html.parser")
            err = soup2.find(id="errormsg")
            if err and err.get_text(" ", strip=True):
                return False

            if "认证成功" in post_res.text or "webproxy.stdu.edu.cn" in post_res.url:
                if self._bootstrap_jw_session():
                    self.is_logged_in = True
                    self._cache_session()
                    return True
            return False

        except Exception:
            return False

    def _bootstrap_jw_session(self) -> bool:
        """在 CAS/WebVPN 成功后，再走一次教务系统自己的 SSO 落地入口。"""
        try:
            response = self.session.get(self.JW_SSO_URL, timeout=20, allow_redirects=True)
            if "xtgl/index_initMenu.html" in response.url:
                return True
            if "教学管理信息服务平台" in response.text and "index_initMenu.html" in response.text:
                return True
            return False
        except Exception:
            return False

    def ensure_login(self) -> None:
        if self.is_logged_in:
            return
        if self._restore_cached_session():
            return
        if not self.login():
            raise RuntimeError("STDU login failed")

    def _cache_session(self) -> None:
        cache_key = self._session_cache_key()
        self.__class__._SESSION_CACHE[cache_key] = (self.session, time.time())

    def _restore_cached_session(self) -> bool:
        cache_key = self._session_cache_key()
        cached = self.__class__._SESSION_CACHE.get(cache_key)
        if not cached:
            return False
        session, cached_at = cached
        if time.time() - cached_at > self._SESSION_TTL_SECONDS:
            self.__class__._SESSION_CACHE.pop(cache_key, None)
            return False
        self.session = session
        self.is_logged_in = True
        return True

    def _session_cache_key(self) -> str:
        return f"{self.username}\0{self.password}"

    def get_all_grades(self) -> list[dict]:
        with self._session_lock():
            self.ensure_login()
            payload = self._build_grade_query_payload()
            response = self.session.post(self.GRADE_QUERY_URL, data=payload, timeout=20)
            response.raise_for_status()
            data = response.json()
            return self._parse_grade_items(data)

    def get_today_tomorrow_schedule(self, timezone: str = "Asia/Shanghai") -> list[dict]:
        with self._session_lock():
            self.ensure_login()
            now = datetime.now(ZoneInfo(timezone))
            today = now.date()
            tomorrow = today + timedelta(days=1)
            weekday_map = {
                today.weekday() + 1: "今天",
                tomorrow.weekday() + 1: "明天",
            }

            term_contexts = self._cached_schedule_term_contexts()
            term_contexts = self._prioritize_term_contexts(term_contexts, today)

            for term_context in term_contexts:
                target_items = self._fetch_week_schedule_items_for_dates(term_context, [today, tomorrow])
                today_items = target_items.get(today, [])
                tomorrow_items = target_items.get(tomorrow, [])
                merged = self._merge_daily_schedule_items(today_items, tomorrow_items, weekday_map)
                if merged:
                    return merged

            special_fallback = self._fetch_special_schedule_fallback()
            if special_fallback:
                return special_fallback[:10]
            return []

    def get_exam_schedule(self) -> list[dict]:
        with self._session_lock():
            self.ensure_login()
            response = self.session.get(self.EXAM_PAGE_URL, timeout=20)
            response.raise_for_status()
            items = self._fetch_exam_query_items(response.text)
            if items:
                return self._filter_preferred_exam_items(items)

            items = self._parse_exam_page(response.text)
            if items:
                return self._filter_preferred_exam_items(items)

            area_response = self.session.get(self.HOME_AREA_FOUR_URL, timeout=20)
            area_response.raise_for_status()
            items = self._parse_homepage_exam_summary(area_response.text)
            if items:
                return self._filter_preferred_exam_items(items)

            home_response = self.session.get(self.HOME_PAGE_URL, timeout=20)
            home_response.raise_for_status()
            return self._filter_preferred_exam_items(self._parse_homepage_exam_summary(home_response.text))

    def _fetch_exam_query_items(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        form = soup.find("form", {"id": "searchForm"})
        if not form:
            return []

        payload: dict[str, str] = {}
        for input_tag in form.find_all("input"):
            name = input_tag.get("name")
            if not name:
                continue
            payload[name] = input_tag.get("value", "")

        for select_name in ["cx_xnm", "cx_xqm", "cx_ksmcdmb_id", "kkbm_id"]:
            select = soup.find(id=select_name) or soup.find("select", {"name": select_name})
            if not select:
                continue
            option = select.find("option", selected=True) or select.find("option")
            payload[select_name] = option.get("value", "") if option else ""

        payload.setdefault("cx_ksrq", "")
        payload.setdefault("cx_kch", "")
        payload.setdefault("kc_cx", "")
        payload.setdefault("_search", "false")
        payload.setdefault("nd", str(int(time.time() * 1000)))
        payload.setdefault("queryModel.showCount", "500")
        payload.setdefault("queryModel.currentPage", "1")
        payload.setdefault("queryModel.sortName", "kssj")
        payload.setdefault("queryModel.sortOrder", "asc")
        payload.setdefault("time", "0")

        response = self.session.post(self.EXAM_QUERY_URL, data=payload, timeout=20)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError:
            return []
        return self._parse_exam_query_items(data)

    def _parse_exam_query_items(self, payload: dict) -> list[dict]:
        results: list[dict] = []
        for raw in payload.get("items") or []:
            course_name = str(raw.get("kcmc", "") or "").strip()
            exam_time = str(raw.get("kssj", "") or "").strip()
            location = str(raw.get("cdmc", "") or "").strip()
            seat_no = str(raw.get("zwh", "") or raw.get("zwh_id", "") or "").strip()
            campus = str(raw.get("cdxqmc", "") or raw.get("xqmc", "") or "").strip()
            exam_name = str(raw.get("ksmc", "") or "").strip()
            if not any([course_name, exam_time, location, seat_no, campus, exam_name]):
                continue
            results.append(
                {
                    "course_name": course_name,
                    "exam_time": exam_time,
                    "location": location,
                    "seat_no": seat_no,
                    "campus": campus,
                    "exam_name": exam_name,
                    "raw": raw,
                }
            )
        return results

    def _filter_preferred_exam_items(self, items: list[dict]) -> list[dict]:
        if not items:
            return []

        dated_items: list[tuple[date | None, dict]] = []
        for item in items:
            dated_items.append((self._extract_exam_date(item.get("exam_time", "")), item))

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        upcoming = [item for exam_date, item in dated_items if exam_date is not None and exam_date >= today]
        target_items = upcoming or items
        return sorted(target_items, key=lambda item: (self._extract_exam_date(item.get("exam_time", "")) or date.max, str(item.get("exam_time", "") or "")))

    @staticmethod
    def _extract_exam_date(value: str) -> date | None:
        text = str(value or "").strip()
        if len(text) < 10:
            return None
        candidate = text[:10]
        try:
            return date.fromisoformat(candidate)
        except ValueError:
            return None

    def get_credit_summary(self) -> dict[str, str | int]:
        grades = self.get_all_grades()
        total_courses = len(grades)
        scored_courses = 0
        total_credits = 0.0
        earned_credits = 0.0
        failed_courses = 0
        average_score = ""
        overall_grade_point = ""
        if grades:
            average_score = str(grades[0].get("average_score", "") or "").strip()
            overall_grade_point = str(grades[0].get("overall_grade_point", "") or "").strip()

        for item in grades:
            score = self._to_float(item.get("score", ""))
            credit = self._to_float(item.get("credit", "")) or 0.0
            total_credits += credit
            if score is not None:
                scored_courses += 1
                if score >= 60:
                    earned_credits += credit
                else:
                    failed_courses += 1

        return {
            "total_courses": total_courses,
            "scored_courses": scored_courses,
            "total_credits": f"{total_credits:.1f}",
            "earned_credits": f"{earned_credits:.1f}",
            "pending_credits": f"{max(total_credits - earned_credits, 0):.1f}",
            "failed_courses": failed_courses,
            "average_score": average_score,
            "overall_grade_point": overall_grade_point,
        }

    def get_empty_classroom_hint(
        self,
        campus: str = "",
        day_offset: int = 0,
        section_codes: list[int] | None = None,
        section_label: str = "",
    ) -> dict[str, str]:
        with self._session_lock():
            self.ensure_login()
            page_context = self._build_empty_classroom_page_context()
            target_date = datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=max(day_offset, 0))
            target_weekday_no = target_date.weekday() + 1
            week_no = int(page_context["dqzc"])
            current_weekday_no = int(page_context.get("dqxq") or target_weekday_no)
            if day_offset > 0 and target_weekday_no < current_weekday_no:
                week_no += 1

            campus_context = self._resolve_empty_classroom_campus(page_context, campus)
            jc_context = self._fetch_empty_classroom_jc_context(
                xqh_id=campus_context["xqh_id"],
                xnm=page_context["xnm"],
                xqm=page_context["xqm"],
            )

            if section_codes is None:
                resolved_section_codes = self._default_empty_classroom_section_codes(
                    target_date=target_date,
                    available_codes=jc_context["section_codes"],
                )
            elif section_codes:
                resolved_section_codes = section_codes
            else:
                resolved_section_codes = jc_context["section_codes"]
            if not resolved_section_codes:
                resolved_section_codes = jc_context["section_codes"]
            jcd = self._sum_bitmap_values(resolved_section_codes)
            zcd = self._sum_bitmap_values([week_no])
            payload = {
                "xqh_id": campus_context["xqh_id"],
                "xnm": page_context["xnm"],
                "xqm": page_context["xqm"],
                "cdlb_id": "01",
                "cdejlb_id": "",
                "qszws": "",
                "jszws": "",
                "cdmc": "",
                "cd_id": "",
                "lh": "",
                "jyfs": "0",
                "cdjylx": "",
                "zysx": "",
                "sflb": "",
                "hbsl": "",
                "bbsl": "",
                "sfyzz": "",
                "sfjtjs": "",
                "tjsl": "",
                "tymbsl": "",
                "yczb": "",
                "zws": "",
                "sfbhkc": "",
                "kszws1": "",
                "zcd": str(zcd),
                "xqj": str(target_weekday_no),
                "jcd": str(jcd),
                "yxbj": "0",
                "_search": "false",
                "nd": str(int(time.time() * 1000)),
                "rows": "15",
                "page": "1",
                "sidx": "cdbh",
                "sord": "asc",
            }
            response = self.session.post(self.EMPTY_CLASSROOM_QUERY_URL, data=payload, timeout=20)
            response.raise_for_status()
            data = response.json()
            items = self._parse_empty_classroom_items(data.get("items") or [])
            day_text = self._weekday_text(target_weekday_no)
            location_parts = []
            if campus_context.get("campus_name"):
                location_parts.append(str(campus_context["campus_name"]))
            if items:
                building = str(items[0].get("building", "") or "").strip()
                if building:
                    location_parts.append(building)
            return {
                "status": "ok" if items else "empty",
                "campus": str(campus_context.get("campus_name", "") or ""),
                "weekday": day_text,
                "week_no": str(week_no),
                "building": str(items[0].get("building", "") or "") if items else "",
                "section_text": section_label or self._empty_classroom_section_text(resolved_section_codes),
                "items": items,
                "message": "、".join(location_parts) if location_parts else "",
            }

    def _session_lock(self) -> RLock:
        cache_key = self._session_cache_key()
        lock = self.__class__._SESSION_LOCKS.get(cache_key)
        if lock is None:
            lock = RLock()
            self.__class__._SESSION_LOCKS[cache_key] = lock
        return lock

    def _build_empty_classroom_page_context(self) -> dict[str, str | int | list[dict[str, str]]]:
        response = self.session.get(self.EMPTY_CLASSROOM_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        dm_value = self._selected_option_value(soup, "dm_cx")
        xnm = self._extract_input_value(soup, "xnm")
        xqm = self._extract_input_value(soup, "xqm")
        if dm_value and (not xnm or not xqm) and "-" in dm_value:
            split = dm_value.split("-", 1)
            xnm = xnm or split[0]
            xqm = xqm or split[1]
        xqh_id = self._selected_option_value(soup, "xqh_id") or "1"
        campus_name = self._selected_option_label(soup, "xqh_id") or ""
        campus_options = self._select_options(soup, "xqh_id")
        if xqh_id != "1":
            preferred = next((item for item in campus_options if item["value"] == "1"), None)
            if preferred is not None:
                xqh_id = preferred["value"]
                campus_name = preferred["label"]
        html = response.text
        dqzc = self._extract_script_int(html, "dqzc") or 1
        dqxq = self._extract_script_int(html, "dqxq") or 1
        return {
            "xnm": xnm,
            "xqm": xqm,
            "xqh_id": xqh_id,
            "campus_name": campus_name,
            "campus_options": campus_options,
            "dqzc": dqzc,
            "dqxq": dqxq,
        }

    @staticmethod
    def _resolve_empty_classroom_campus(page_context: dict, campus: str) -> dict[str, str]:
        options = page_context.get("campus_options") or []
        normalized = str(campus or "").strip().lower()
        if not normalized:
            return {
                "xqh_id": str(page_context.get("xqh_id", "") or "1"),
                "campus_name": str(page_context.get("campus_name", "") or ""),
            }
        for option in options:
            label = str(option.get("label", "") or "")
            value = str(option.get("value", "") or "")
            compact_label = "".join(label.lower().split())
            if normalized in {value, compact_label}:
                return {"xqh_id": value, "campus_name": label}
            if normalized == "本部" and "本部" in label:
                return {"xqh_id": value, "campus_name": label}
            if normalized == "龙山" and "龙山" in label:
                return {"xqh_id": value, "campus_name": label}
        return {
            "xqh_id": str(page_context.get("xqh_id", "") or "1"),
            "campus_name": str(page_context.get("campus_name", "") or ""),
        }

    def _fetch_empty_classroom_jc_context(self, xqh_id: str, xnm: str, xqm: str) -> dict[str, list]:
        response = self.session.get(
            self.EMPTY_CLASSROOM_XQJC_URL,
            params={"gnmkdm": "N2155", "xqh_id": xqh_id, "xnm": xnm, "xqm": xqm},
            timeout=20,
        )
        response.raise_for_status()
        data = response.json()
        sections: list[str] = []
        section_codes: list[int] = []
        for row in data.get("jcList") or []:
            code = self._to_int(row.get("JCMC"))
            if code is None:
                continue
            section_codes.append(code)
            label = str(row.get("RSDJCMC") or row.get("JCMC") or code).strip()
            sections.append(label)
        return {"sections": sections, "section_codes": section_codes}

    def _default_empty_classroom_section_codes(self, target_date: date, available_codes: list[int]) -> list[int]:
        if not available_codes:
            return []
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        if target_date != today:
            return available_codes
        current_codes = self._current_or_next_section_codes(datetime.now(ZoneInfo("Asia/Shanghai")))
        if not current_codes:
            return available_codes
        filtered = [code for code in current_codes if code in available_codes]
        return filtered or available_codes

    @staticmethod
    def _current_or_next_section_codes(now: datetime) -> list[int]:
        minute = now.hour * 60 + now.minute
        blocks = [
            (dt_time(8, 0), dt_time(9, 35), [1, 2]),
            (dt_time(10, 0), dt_time(11, 35), [3, 4]),
            (dt_time(14, 0), dt_time(15, 35), [5, 6]),
            (dt_time(16, 0), dt_time(17, 35), [7, 8]),
            (dt_time(19, 0), dt_time(20, 35), [9, 10]),
            (dt_time(20, 45), dt_time(22, 20), [11, 12]),
        ]
        for start, end, codes in blocks:
            start_minute = start.hour * 60 + start.minute
            end_minute = end.hour * 60 + end.minute
            if minute <= end_minute:
                return codes
        return []

    def _parse_empty_classroom_items(self, items: list[dict]) -> list[dict]:
        results: list[dict] = []
        for raw in items[:10]:
            results.append(
                {
                    "room_name": str(raw.get("cdmc", "") or "").strip(),
                    "room_code": str(raw.get("cdbh", "") or "").strip(),
                    "building": str(raw.get("jxlmc", "") or "").strip(),
                    "floor": str(raw.get("lch", "") or "").strip(),
                    "seat_count": str(raw.get("zws", "") or "").strip(),
                    "exam_seat_count": str(raw.get("kszws1", "") or "").strip(),
                    "campus": str(raw.get("xqmc", "") or "").strip(),
                    "category": str(raw.get("cdlbmc", "") or "").strip(),
                    "raw": raw,
                }
            )
        return results

    @staticmethod
    def _select_options(soup: BeautifulSoup, element_id: str) -> list[dict[str, str]]:
        select = soup.find(id=element_id)
        if not select:
            return []
        options: list[dict[str, str]] = []
        for option in select.find_all("option"):
            value = str(option.get("value", "") or "").strip()
            label = option.get_text(" ", strip=True)
            if not value and not label:
                continue
            options.append({"value": value, "label": label})
        return options

    @staticmethod
    def _sum_bitmap_values(values: list[int]) -> int:
        total = 0
        for value in values:
            if value > 0:
                total += 2 ** (value - 1)
        return total

    @staticmethod
    def _extract_input_value(soup: BeautifulSoup, name: str) -> str:
        tag = soup.find("input", {"name": name}) or soup.find(id=name)
        if tag is None:
            return ""
        return str(tag.get("value", "") or "").strip()

    @staticmethod
    def _selected_option_label(soup: BeautifulSoup, element_id: str) -> str:
        select = soup.find(id=element_id)
        if not select:
            return ""
        selected = select.find("option", selected=True)
        if selected is None:
            selected = select.find("option")
        if selected is None:
            return ""
        return selected.get_text(" ", strip=True)

    @staticmethod
    def _extract_script_int(html: str, var_name: str) -> int | None:
        match = re.search(rf"var\s+{re.escape(var_name)}=.*?parseInt\(\"(\d+)\"\)", html, re.S)
        if not match:
            return None
        try:
            return int(match.group(1))
        except ValueError:
            return None

    @staticmethod
    def _to_int(value) -> int | None:
        text = str(value or "").strip()
        if not text.isdigit():
            return None
        return int(text)

    @staticmethod
    def _weekday_text(weekday_no: int) -> str:
        mapping = {
            1: "周一",
            2: "周二",
            3: "周三",
            4: "周四",
            5: "周五",
            6: "周六",
            7: "周日",
        }
        return mapping.get(weekday_no, "")

    @staticmethod
    def _empty_classroom_section_text(sections: list[int] | list[str]) -> str:
        if not sections:
            return "全天"
        numbers: list[int] = []
        for section in sections:
            value = str(section or "").strip()
            if value.isdigit():
                numbers.append(int(value))
        if not numbers:
            return "全天"
        numbers = sorted(set(numbers))
        if len(numbers) == 1:
            return f"第 {numbers[0]} 节"
        if numbers == list(range(numbers[0], numbers[-1] + 1)):
            return f"第 {numbers[0]}-{numbers[-1]} 节"
        return "第 " + ", ".join(str(number) for number in numbers) + " 节"

    def _parse_grade_page(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        for table in tables:
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            headers = [cell.get_text(" ", strip=True) for cell in rows[0].find_all(["th", "td"])]
            if not headers or not any("成绩" in h or "课程" in h for h in headers):
                continue
            items: list[dict] = []
            for row in rows[1:]:
                cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
                if not cells or all(not cell for cell in cells):
                    continue
                raw = {headers[idx] if idx < len(headers) else f"col_{idx}": value for idx, value in enumerate(cells)}
                item = {
                    "course_name": self._pick(raw, ["课程名称", "课程名"]),
                    "term": self._pick(raw, ["学年学期", "学期"]),
                    "score": self._pick(raw, ["成绩", "最终成绩", "总评成绩"]),
                    "credit": self._pick(raw, ["学分"]),
                    "grade_point": self._pick(raw, ["绩点"]),
                    "raw": raw,
                }
                if item["course_name"]:
                    items.append(item)
            if items:
                return items
        return []

    def _parse_exam_page(self, html: str) -> list[dict]:
        tables = self._extract_table_rows(html)
        for table in tables:
            headers = table[0]
            header_text = " ".join(headers)
            if "考试" not in header_text and "考场" not in header_text:
                continue
            items: list[dict] = []
            for row in table[1:]:
                raw = {headers[idx] if idx < len(headers) else f"col_{idx}": value for idx, value in enumerate(row)}
                course_name = self._pick(raw, ["课程名称", "课程", "考试科目"])
                exam_time = self._pick(raw, ["考试时间", "时间", "考试日期"])
                location = self._pick(raw, ["考场", "考场名称", "教室"])
                seat_no = self._pick(raw, ["座位号", "座号"])
                campus = self._pick(raw, ["校区", "楼区"])
                if not any([course_name, exam_time, location, seat_no]):
                    continue
                items.append(
                    {
                        "course_name": course_name,
                        "exam_time": exam_time,
                        "location": location,
                        "seat_no": seat_no,
                        "campus": campus,
                        "raw": raw,
                    }
                )
            if items:
                return items
        return []

    def _parse_homepage_exam_summary(self, html: str) -> list[dict]:
        text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
        marker = text.find("考试")
        if marker >= 0:
            text = text[marker:]
        pattern = re.compile(
            r"(?P<term>\d{4}-\d{4}-[^-\s]+)-"
            r"(?P<course>(?:(?!\d{4}-\d{4}-[^-\s]+-).)+?)-"
            r"(?P<date>\d{4}-\d{2}-\d{2})"
            r"\((?P<time>\d{2}:\d{2}-\d{2}:\d{2})\)-"
            r"(?P<location>.+?)(?=\d{4}-\d{4}-[^-\s]+-|$)"
        )
        items: list[dict] = []
        for match in pattern.finditer(text):
            term = match.group("term").strip()
            course_name = match.group("course").strip(" -")
            date_text = match.group("date").strip()
            time_text = match.group("time").strip()
            location = match.group("location").strip()
            if not course_name:
                continue
            items.append(
                {
                    "course_name": course_name,
                    "exam_time": f"{date_text} {time_text}",
                    "location": location,
                    "seat_no": "",
                    "campus": "",
                    "term": term,
                    "raw": {
                        "学年学期": term,
                        "课程名称": course_name,
                        "考试时间": f"{date_text}({time_text})",
                        "考场": location,
                    },
                }
            )
        return items

    def _extract_table_rows(self, html: str) -> list[list[list[str]]]:
        soup = BeautifulSoup(html, "html.parser")
        tables: list[list[list[str]]] = []
        for table in soup.find_all("table"):
            rows: list[list[str]] = []
            for row in table.find_all("tr"):
                cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
                if cells and any(cells):
                    rows.append(cells)
            if len(rows) >= 2:
                tables.append(rows)
        return tables

    def _build_grade_query_payload(self) -> dict[str, str]:
        response = self.session.get(self.GRADE_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        form = soup.find("form", {"id": "searchForm"})
        if not form:
            raise RuntimeError("grade search form not found")

        payload: dict[str, str] = {}
        for input_tag in form.find_all("input"):
            name = input_tag.get("name")
            if not name:
                continue
            payload[name] = input_tag.get("value", "")

        payload["xnm"] = self._selected_option_value(soup, "xnm")
        payload["xqm"] = self._selected_option_value(soup, "xqm")
        payload["kcbj"] = self._selected_option_value(soup, "kcbjdm_cx")
        return payload

    def _parse_grade_items(self, payload: dict) -> list[dict]:
        items = payload.get("items") or []
        summary = self._extract_grade_summary(payload, items)
        results: list[dict] = []
        for raw in items:
            item = {
                "course_name": raw.get("kcmc", "") or "",
                "term": self._compose_term(raw),
                "score": raw.get("cj", "") or raw.get("bfzcj", "") or "",
                "credit": str(raw.get("xf", "") or ""),
                "grade_point": str(raw.get("jd", "") or ""),
                "student_name": summary.get("student_name", ""),
                "average_score": summary.get("average_score", ""),
                "overall_grade_point": summary.get("overall_grade_point", ""),
                "raw": raw,
            }
            if item["course_name"]:
                results.append(item)
        return results

    def _extract_grade_summary(self, payload: dict, items: list[dict]) -> dict[str, str]:
        student_name = self._first_non_empty(
            self._search_nested_values(payload, {"xm", "xsxm", "studentname", "name"})
        )
        average_score = self._first_non_empty(
            self._search_nested_values(payload, {"pjf", "average", "avgscore", "zypjcj"})
        )
        overall_grade_point = self._first_non_empty(
            self._search_nested_values(payload, {"xfjd", "zjd", "gpa", "gradepoint", "avgjd", "pjjd"})
        )

        if not average_score:
            average_score = self._compute_average_score(items)
        if not overall_grade_point:
            overall_grade_point = self._compute_average_grade_point(items)

        return {
            "student_name": student_name,
            "average_score": average_score,
            "overall_grade_point": overall_grade_point,
        }

    def _compute_average_score(self, items: list[dict]) -> str:
        values: list[float] = []
        for item in items:
            score = self._to_float(item.get("cj") or item.get("bfzcj") or "")
            if score is not None:
                values.append(score)
        if not values:
            return ""
        return f"{sum(values) / len(values):.2f}"

    def _compute_average_grade_point(self, items: list[dict]) -> str:
        weighted_points = 0.0
        total_credits = 0.0
        plain_points: list[float] = []
        for item in items:
            point = self._to_float(item.get("jd") or "")
            credit = self._to_float(item.get("xf") or "")
            if point is None:
                continue
            plain_points.append(point)
            if credit is not None and credit > 0:
                weighted_points += point * credit
                total_credits += credit
        if total_credits > 0:
            return f"{weighted_points / total_credits:.2f}"
        if plain_points:
            return f"{sum(plain_points) / len(plain_points):.2f}"
        return ""

    def _search_nested_values(self, value, target_keys: set[str]) -> list[str]:
        matches: list[str] = []
        normalized_keys = {self._normalize_key(key) for key in target_keys}
        self._collect_nested_values(value, normalized_keys, matches)
        return matches

    def _collect_nested_values(self, value, target_keys: set[str], matches: list[str]) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if self._normalize_key(str(key)) in target_keys:
                    text = self._stringify_value(nested)
                    if text:
                        matches.append(text)
                self._collect_nested_values(nested, target_keys, matches)
            return
        if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
            for nested in value:
                self._collect_nested_values(nested, target_keys, matches)

    @staticmethod
    def _normalize_key(value: str) -> str:
        return re.sub(r"[^a-z0-9\u4e00-\u9fa5]", "", value.lower())

    @staticmethod
    def _stringify_value(value) -> str:
        if value is None:
            return ""
        if isinstance(value, (dict, list, tuple, set)):
            return ""
        return str(value).strip()

    @staticmethod
    def _first_non_empty(values: list[str]) -> str:
        for value in values:
            cleaned = str(value).strip()
            if cleaned:
                return cleaned
        return ""

    @staticmethod
    def _to_float(value) -> float | None:
        text = str(value or "").strip()
        if not text:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        try:
            return float(match.group(0))
        except ValueError:
            return None

    @staticmethod
    def _selected_option_value(soup: BeautifulSoup, element_id: str) -> str:
        select = soup.find(id=element_id)
        if not select:
            return ""
        selected = select.find("option", selected=True)
        if selected is not None:
            return selected.get("value", "")
        first = select.find("option")
        if first is not None:
            return first.get("value", "")
        return ""

    @staticmethod
    def _all_option_values(soup: BeautifulSoup, element_id: str) -> list[str]:
        select = soup.find(id=element_id)
        if not select:
            return []
        values: list[str] = []
        for option in select.find_all("option"):
            value = option.get("value", "")
            if value:
                values.append(value)
        return values

    @staticmethod
    def _compose_term(raw: dict) -> str:
        xn = raw.get("xnmmc") or raw.get("xnm") or ""
        xq = raw.get("xqmmc") or raw.get("xqm") or ""
        return f"{xn} {xq}".strip()

    def _parse_schedule_page(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text("\n", strip=True)
        weekday_map = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        items: list[dict] = []

        tables = soup.find_all("table")
        for table in tables:
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            header_cells = [cell.get_text(" ", strip=True) for cell in rows[0].find_all(["th", "td"])]
            if not header_cells or not any(day in "".join(header_cells) for day in weekday_map):
                continue

            for row in rows[1:]:
                cells = row.find_all(["th", "td"])
                if len(cells) < 2:
                    continue
                section = cells[0].get_text(" ", strip=True)
                for idx, cell in enumerate(cells[1:8], start=0):
                    cell_text = cell.get_text("\n", strip=True)
                    if not cell_text:
                        continue
                    parts = [part.strip() for part in cell_text.split("\n") if part.strip()]
                    items.append(
                        {
                            "course_name": parts[0],
                            "weekday": weekday_map[idx],
                            "day_label": "",
                            "section": section,
                            "teacher": parts[1] if len(parts) > 1 else "",
                            "location": parts[2] if len(parts) > 2 else "",
                            "weeks": parts[3] if len(parts) > 3 else "",
                            "raw": {"parts": parts},
                        }
                    )
            if items:
                return items

        pattern = re.compile(
            r"(?P<course>[\u4e00-\u9fa5A-Za-z0-9《》()（）\-\s]{2,})\s+"
            r"(?P<weekday>周[一二三四五六日])\s*"
            r"(?P<section>第?\d+(?:-\d+)?节)",
        )
        for match in pattern.finditer(text):
            items.append(
                {
                    "course_name": re.sub(r"\s+", " ", match.group("course")).strip(),
                    "weekday": match.group("weekday"),
                    "day_label": "",
                    "section": match.group("section"),
                    "teacher": "",
                    "location": "",
                    "weeks": "",
                    "raw": {},
                }
            )
        return items

    def _build_schedule_query_payload(self) -> dict[str, str]:
        return self._build_schedule_query_payloads()[0]

    def _build_schedule_query_payloads(self) -> list[dict[str, str]]:
        response = self.session.get(self.SCHEDULE_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        xnm = self._selected_option_value(soup, "xnm")
        selected_xqm = self._selected_option_value(soup, "xqm")
        xqm_values = self._all_option_values(soup, "xqm")
        ordered_xqm_values: list[str] = []
        for value in [selected_xqm, *xqm_values]:
            if value and value not in ordered_xqm_values:
                ordered_xqm_values.append(value)

        payloads: list[dict[str, str]] = []
        for xqm in ordered_xqm_values:
            payloads.append(
                {
                    "xnm": xnm,
                    "xqm": xqm,
                    "kzlx": "ck",
                    "xsdm": "",
                    "kclbdm": "",
                    "kclxdm": "",
                }
            )
        return payloads

    def _build_schedule_term_contexts(self) -> list[dict[str, str | dict[str, tuple[date, date]] | date | None]]:
        response = self.session.get(self.SCHEDULE_WEEK_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        xnm = self._selected_option_value(soup, "xnm")
        selected_xqm = self._selected_option_value(soup, "xqm")
        xqm_values = self._all_option_values(soup, "xqm")
        ordered_xqm_values: list[str] = []
        for value in [selected_xqm, *xqm_values]:
            if value and value not in ordered_xqm_values:
                ordered_xqm_values.append(value)

        selected_week_ranges = self._extract_week_ranges(soup)
        next_term_start = min((start for start, _ in selected_week_ranges.values()), default=None)

        contexts: list[dict[str, str | dict[str, tuple[date, date]] | date | None]] = []
        for xqm in ordered_xqm_values:
            term_page = self.session.post(
                self.SCHEDULE_WEEK_PAGE_URL,
                data={"xnm": xnm, "xqm": xqm},
                timeout=20,
            )
            term_page.raise_for_status()
            term_soup = BeautifulSoup(term_page.text, "html.parser")
            week_ranges = self._extract_week_ranges(term_soup)
            contexts.append(
                {
                    "xnm": xnm,
                    "xqm": xqm,
                    "week_ranges": week_ranges,
                    "next_term_start": next_term_start,
                }
            )
        return contexts

    def _cached_schedule_term_contexts(self) -> list[dict[str, str | dict[str, tuple[date, date]] | date | None]]:
        cache_key = self.username
        cached = self.__class__._SCHEDULE_TERM_CONTEXT_CACHE.get(cache_key)
        if cached:
            contexts, cached_at = cached
            if time.time() - cached_at <= self._SCHEDULE_TERM_CONTEXT_TTL_SECONDS:
                return contexts
            self.__class__._SCHEDULE_TERM_CONTEXT_CACHE.pop(cache_key, None)

        contexts = self._build_schedule_term_contexts()
        self.__class__._SCHEDULE_TERM_CONTEXT_CACHE[cache_key] = (contexts, time.time())
        return contexts

    def _parse_schedule_items(self, items: list[dict]) -> list[dict]:
        weekday_map = {
            "1": "周一",
            "2": "周二",
            "3": "周三",
            "4": "周四",
            "5": "周五",
            "6": "周六",
            "7": "周日",
            1: "周一",
            2: "周二",
            3: "周三",
            4: "周四",
            5: "周五",
            6: "周六",
            7: "周日",
        }
        results: list[dict] = []
        for raw in items:
            weekday = weekday_map.get(raw.get("xqj"), str(raw.get("xqj") or ""))
            item = {
                "course_name": raw.get("kcmc", "") or "",
                "weekday": weekday,
                "day_label": "",
                "class_date": self._extract_class_date(raw),
                "section": self._format_section(raw),
                "teacher": raw.get("xm", "") or raw.get("jsxm", "") or "",
                "location": raw.get("cdmc", "") or raw.get("cd", "") or "",
                "weeks": raw.get("zcd", "") or raw.get("jxbzc", "") or "",
                "raw": raw,
            }
            if item["course_name"] and item["weekday"]:
                results.append(item)
        return results

    def _fetch_week_schedule_items(
        self,
        term_context: dict[str, str | dict[str, tuple[date, date]]],
        target_date: date,
    ) -> list[dict]:
        week_ranges = term_context.get("week_ranges") or {}
        next_term_start = term_context.get("next_term_start")
        week_no = self._find_week_number(target_date, week_ranges, next_term_start)
        if week_no is None:
            return []
        payload = {
            "xnm": str(term_context["xnm"]),
            "xqm": str(term_context["xqm"]),
            "zs": str(week_no),
            "kzlx": "ck",
            "xsdm": "",
            "kclbdm": "",
            "kclxdm": "",
        }
        response = self.session.post(self.SCHEDULE_WEEK_QUERY_URL, data=payload, timeout=20)
        response.raise_for_status()
        data = response.json()
        items = self._parse_schedule_items(data.get("kbList") or [])
        weekday_number = target_date.weekday() + 1
        return [item for item in items if str(item.get("raw", {}).get("xqj") or "") == str(weekday_number)]

    def _fetch_week_schedule_items_for_dates(
        self,
        term_context: dict[str, str | dict[str, tuple[date, date]]],
        target_dates: list[date],
    ) -> dict[date, list[dict]]:
        week_ranges = term_context.get("week_ranges") or {}
        next_term_start = term_context.get("next_term_start")
        dates_by_week: dict[str, list[date]] = {}
        for target_date in target_dates:
            week_no = self._find_week_number(target_date, week_ranges, next_term_start)
            if week_no is not None:
                dates_by_week.setdefault(str(week_no), []).append(target_date)

        results = {target_date: [] for target_date in target_dates}
        for week_no, dates in dates_by_week.items():
            payload = {
                "xnm": str(term_context["xnm"]),
                "xqm": str(term_context["xqm"]),
                "zs": week_no,
                "kzlx": "ck",
                "xsdm": "",
                "kclbdm": "",
                "kclxdm": "",
            }
            response = self.session.post(self.SCHEDULE_WEEK_QUERY_URL, data=payload, timeout=20)
            response.raise_for_status()
            data = response.json()
            items = self._parse_schedule_items(data.get("kbList") or [])
            weekdays = {target_date: str(target_date.weekday() + 1) for target_date in dates}
            for item in items:
                item_weekday = str(item.get("raw", {}).get("xqj") or "")
                for target_date, weekday in weekdays.items():
                    if item_weekday == weekday:
                        results[target_date].append(item)
        return results

    def _fetch_special_schedule_fallback(self) -> list[dict]:
        payloads = self._build_schedule_query_payloads()
        best_special: list[dict] = []
        for payload in payloads:
            response = self.session.post(self.SCHEDULE_QUERY_URL, data=payload, timeout=20)
            response.raise_for_status()
            data = response.json()
            special_items = self._parse_special_schedule_items(data)
            if special_items and not best_special:
                best_special = special_items
        return best_special

    @staticmethod
    def _merge_daily_schedule_items(
        today_items: list[dict],
        tomorrow_items: list[dict],
        weekday_map: dict[int, str],
    ) -> list[dict]:
        grouped: dict[tuple[str, str, str], dict] = {}
        for items in (today_items, tomorrow_items):
            for item in items:
                weekday_number = int(str(item.get("raw", {}).get("xqj") or 0) or 0)
                item["day_label"] = weekday_map.get(weekday_number, "")
                key = (
                    item.get("day_label", ""),
                    item.get("section", ""),
                    item.get("course_name", ""),
                )
                existing = grouped.get(key)
                if existing is None:
                    grouped[key] = {**item}
                    grouped[key]["locations"] = []
                    if item.get("location", "").strip():
                        grouped[key]["locations"].append(item["location"].strip())
                    continue

                location = item.get("location", "").strip()
                if location and location not in existing["locations"]:
                    existing["locations"].append(location)

                teacher = item.get("teacher", "").strip()
                if teacher and not existing.get("teacher", "").strip():
                    existing["teacher"] = teacher

                weeks = item.get("weeks", "").strip()
                if weeks and not existing.get("weeks", "").strip():
                    existing["weeks"] = weeks

        merged = list(grouped.values())
        for item in merged:
            locations = item.pop("locations", [])
            if locations:
                item["location"] = " / ".join(locations)
        return sorted(
            merged,
            key=lambda item: (
                item.get("day_label", ""),
                item.get("section", ""),
                item.get("course_name", ""),
            ),
        )

    def _parse_special_schedule_items(self, payload: dict) -> list[dict]:
        results: list[dict] = []
        for raw in (payload.get("sjkList") or []):
            name = raw.get("kcmc", "") or raw.get("sjkcgs", "") or raw.get("qtkcgs", "") or ""
            weeks = raw.get("qsjsz", "") or ""
            teacher = raw.get("jsxm", "") or ""
            location = raw.get("xqmc", "") or ""
            results.append(
                {
                    "course_name": name,
                    "weekday": "特殊安排",
                    "day_label": "",
                    "class_date": self._extract_class_date(raw),
                    "section": weeks or "实践课",
                    "teacher": teacher,
                    "location": location,
                    "weeks": weeks,
                    "raw": {**raw, "special_schedule": True},
                }
            )
        for raw in (payload.get("jxhjkcList") or []):
            name = raw.get("kcmc", "") or raw.get("jxhjkcgs", "") or ""
            if not name:
                continue
            results.append(
                {
                    "course_name": name,
                    "weekday": "特殊安排",
                    "day_label": "",
                    "class_date": self._extract_class_date(raw),
                    "section": raw.get("qsjsz", "") or "教学环节",
                    "teacher": raw.get("jsxm", "") or "",
                    "location": raw.get("xqmc", "") or "",
                    "weeks": raw.get("qsjsz", "") or "",
                    "raw": {**raw, "special_schedule": True},
                }
            )
        return results

    @staticmethod
    def _format_section(raw: dict) -> str:
        jcs = raw.get("jcs") or raw.get("jc") or ""
        if not jcs:
            return ""
        return f"第{jcs}节"

    @staticmethod
    def _extract_class_date(raw: dict) -> str:
        value = str(raw.get("dateDigitSeparator") or "").strip()
        if not value:
            return ""
        parts = [part.strip() for part in value.split("-")]
        if len(parts) != 3 or not all(parts):
            return value
        try:
            year, month, day = (int(part) for part in parts)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return value

    @staticmethod
    def _filter_schedule_by_dates(items: list[dict], target_dates: set[str]) -> list[dict]:
        filtered = [item for item in items if item.get("class_date") in target_dates]
        return sorted(
            filtered,
            key=lambda item: (
                item.get("class_date", ""),
                item.get("section", ""),
                item.get("course_name", ""),
            ),
        )

    @staticmethod
    def _extract_week_ranges(soup: BeautifulSoup) -> dict[str, tuple[date, date]]:
        select = soup.find(id="zs")
        if not select:
            return {}
        ranges: dict[str, tuple[date, date]] = {}
        pattern = re.compile(r"(\d{4}-\d{2}-\d{2})至(\d{4}-\d{2}-\d{2})")
        for option in select.find_all("option"):
            value = option.get("value", "").strip()
            text = option.get_text(" ", strip=True)
            match = pattern.search(text)
            if not value or not match:
                continue
            start = date.fromisoformat(match.group(1))
            end = date.fromisoformat(match.group(2))
            ranges[value] = (start, end)
        return ranges

    @staticmethod
    def _find_week_number(
        target_date: date,
        week_ranges: dict[str, tuple[date, date]],
        next_term_start: date | None = None,
    ) -> str | None:
        for week_no, (start, end) in week_ranges.items():
            if start <= target_date <= end:
                return week_no
        if next_term_start is not None and target_date < next_term_start:
            weeks_before = (next_term_start - target_date).days // 7
            estimated_week = 16 - weeks_before
            if estimated_week < 1:
                return None
            return str(estimated_week)
        return None

    @staticmethod
    def _prioritize_term_contexts(
        term_contexts: list[dict[str, str | dict[str, tuple[date, date]] | date | None]],
        today: date,
    ) -> list[dict[str, str | dict[str, tuple[date, date]] | date | None]]:
        future_summer_start = None
        for context in term_contexts:
            if str(context.get("xqm")) == "16":
                future_summer_start = context.get("next_term_start")
                break

        if future_summer_start is None or not isinstance(future_summer_start, date) or today >= future_summer_start:
            return term_contexts

        priority = {"12": 0, "3": 1, "16": 2}
        return sorted(term_contexts, key=lambda context: priority.get(str(context.get("xqm")), 9))

    @staticmethod
    def _pick(payload: dict, keys: list[str]) -> str:
        for key in keys:
            if payload.get(key):
                return payload[key]
        return ""

    @staticmethod
    def _weekday_label(weekday: int) -> str:
        return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][weekday]

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2:
        client = STDUClient(sys.argv[1], sys.argv[2])
        print(client.login())
    else:
        print("Usage: python stdu_client.py <username> <password>")
